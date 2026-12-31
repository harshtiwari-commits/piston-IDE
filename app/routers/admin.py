"""Organiser dashboard API (PRD §6). All routes require an admin token
except POST /api/admin/login."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core import security
from app.core.config import settings
from app.core.database import get_session
from app.deps import require_admin
from app.judge.runner import get_runner
from app.models.base import as_utc
from app.models.event import Batch, Event
from app.models.team import Station, Team
from app.models.work import Submission
from app.schemas import (
    AdminLoginRequest,
    BatchCreate,
    EventCreate,
    ProblemCreate,
    ProblemUpdate,
    StationCreate,
    TeamCreate,
    TestCaseIn,
    TestCaseUpdate,
)
from app.services import admin as svc
from app.services import scores as score_svc

router = APIRouter(prefix="/api/admin", tags=["admin"])


# --------------------------------------------------------------------------
# serializers
# --------------------------------------------------------------------------
def event_out(e: Event) -> dict:
    return {"id": str(e.id), "name": e.name, "status": e.status}


def batch_out(b: Batch) -> dict:
    return {
        "id": str(b.id),
        "event_id": str(b.event_id),
        "number": b.number,
        "label": b.label,
        "status": b.status,
    }


def team_out(t: Team) -> dict:
    return {
        "id": str(t.id),
        "event_id": str(t.event_id),
        "batch_id": str(t.batch_id) if t.batch_id else None,
        "team_code": t.team_code,
        "name": t.name,
        "round_status": t.round_status,
        "round_opened_at": as_utc(t.round_opened_at).isoformat() if t.round_opened_at else None,
        "round_closed_at": as_utc(t.round_closed_at).isoformat() if t.round_closed_at else None,
    }


def station_out(s: Station, code: str | None = None) -> dict:
    out = {
        "id": str(s.id),
        "team_id": str(s.team_id),
        "number": s.number,
        "problem_id": str(s.problem_id),
        "last_seen_at": as_utc(s.last_seen_at).isoformat() if s.last_seen_at else None,
    }
    if code is not None:
        out["station_code"] = code  # shown once, at issue/reset only
    return out


def problem_out(p) -> dict:
    return {
        "id": str(p.id),
        "title": p.title,
        "statement": p.statement,
        "type": p.type,
        "points": p.points,
        "languages": p.languages,
        "time_limit_ms": p.time_limit_ms,
        "memory_limit_bytes": p.memory_limit_bytes,
        "starter_code": [
            {"language": sc.language, "source": sc.source} for sc in p.starter_code
        ],
        "test_cases": [
            {
                "id": str(tc.id),
                "input": tc.input,
                "expected_output": tc.expected_output,
                "is_public": tc.is_public,
                "comparison_mode": tc.comparison_mode,
                "float_tolerance": tc.float_tolerance,
            }
            for tc in p.test_cases
        ],
    }


# --------------------------------------------------------------------------
# login
# --------------------------------------------------------------------------
@router.post("/login")
async def admin_login(body: AdminLoginRequest, request: Request):
    key = f"admin:{request.client.host if request.client else '?'}"
    if security.login_limiter.blocked(key):
        raise HTTPException(status_code=429, detail="Too many login attempts")
    if not security.check_admin_password(body.password):
        security.login_limiter.record_failure(key)
        raise HTTPException(status_code=401, detail="Incorrect password")
    return {"token": security.make_admin_token()}


# --------------------------------------------------------------------------
# events / batches / teams / stations
# --------------------------------------------------------------------------
@router.post("/events", dependencies=[Depends(require_admin)])
async def create_event(body: EventCreate, session: AsyncSession = Depends(get_session)):
    event = await svc.create_event(session, body.name)
    return event_out(event)


@router.get("/events", dependencies=[Depends(require_admin)])
async def list_events(session: AsyncSession = Depends(get_session)):
    events = list((await session.execute(select(Event).order_by(Event.created_at))).scalars().all())
    return [event_out(e) for e in events]


@router.post("/events/{event_id}/batches", dependencies=[Depends(require_admin)])
async def create_batch(event_id: uuid.UUID, body: BatchCreate,
                       session: AsyncSession = Depends(get_session)):
    batch = await svc.create_batch(session, event_id, body.number, body.label)
    return batch_out(batch)


@router.get("/batches/{batch_id}", dependencies=[Depends(require_admin)])
async def get_batch(batch_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    batch = await svc.get_batch(session, batch_id)
    res = await session.execute(
        select(Team).where(Team.batch_id == batch_id).order_by(Team.team_code)
    )
    return {**batch_out(batch), "teams": [team_out(t) for t in res.scalars().all()]}


@router.post("/batches/{batch_id}/teams", dependencies=[Depends(require_admin)])
async def create_team_in_batch(batch_id: uuid.UUID, body: TeamCreate,
                               session: AsyncSession = Depends(get_session)):
    batch = await svc.get_batch(session, batch_id)
    team = await svc.create_team(
        session,
        {
            "event_id": batch.event_id,
            "team_code": body.team_code,
            "name": body.name,
            "batch_id": batch_id,
        },
    )
    return team_out(team)


@router.post("/events/{event_id}/teams", dependencies=[Depends(require_admin)])
async def create_team_in_event(event_id: uuid.UUID, body: TeamCreate,
                               session: AsyncSession = Depends(get_session)):
    team = await svc.create_team(
        session,
        {
            "event_id": event_id,
            "team_code": body.team_code,
            "name": body.name,
            "batch_id": uuid.UUID(body.batch_id) if body.batch_id else None,
        },
    )
    return team_out(team)


@router.get("/teams/{team_id}", dependencies=[Depends(require_admin)])
async def get_team(team_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    team = await svc.get_team(session, team_id)
    res = await session.execute(
        select(Station).where(Station.team_id == team_id).order_by(Station.number)
    )
    return {**team_out(team), "stations": [station_out(s) for s in res.scalars().all()]}


@router.post("/teams/{team_id}/stations", dependencies=[Depends(require_admin)])
async def create_station(team_id: uuid.UUID, body: StationCreate,
                         session: AsyncSession = Depends(get_session)):
    station, code = await svc.create_station(
        session, team_id, body.number, uuid.UUID(body.problem_id)
    )
    return station_out(station, code=code)


@router.post("/stations/{station_id}/reset-code", dependencies=[Depends(require_admin)])
async def reset_station_code(station_id: uuid.UUID,
                             session: AsyncSession = Depends(get_session)):
    station, code = await svc.reset_station_code(session, station_id)
    return station_out(station, code=code)


# --------------------------------------------------------------------------
# problems & tests
# --------------------------------------------------------------------------
@router.post("/problems", dependencies=[Depends(require_admin)])
async def create_problem(body: ProblemCreate, session: AsyncSession = Depends(get_session)):
    problem = await svc.create_problem(session, body.model_dump())
    problem = await svc.load_problem(session, problem.id)
    return problem_out(problem)


@router.get("/problems", dependencies=[Depends(require_admin)])
async def list_problems(session: AsyncSession = Depends(get_session)):
    return [problem_out(p) for p in await svc.list_problems(session)]


@router.get("/problems/{problem_id}", dependencies=[Depends(require_admin)])
async def get_problem(problem_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    return problem_out(await svc.load_problem(session, problem_id))


@router.patch("/problems/{problem_id}", dependencies=[Depends(require_admin)])
async def update_problem(problem_id: uuid.UUID, body: ProblemUpdate,
                         session: AsyncSession = Depends(get_session)):
    fields = body.model_dump(exclude_unset=True)
    problem = await svc.update_problem(session, problem_id, fields)
    problem = await svc.load_problem(session, problem.id)
    return problem_out(problem)


@router.delete("/problems/{problem_id}", dependencies=[Depends(require_admin)])
async def delete_problem(problem_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    await svc.delete_problem(session, problem_id)
    return {"deleted": str(problem_id)}


@router.post("/problems/{problem_id}/test-cases", dependencies=[Depends(require_admin)])
async def create_test_case(problem_id: uuid.UUID, body: TestCaseIn,
                           session: AsyncSession = Depends(get_session)):
    tc = await svc.create_test_case(session, problem_id, body.model_dump())
    return {
        "id": str(tc.id),
        "input": tc.input,
        "expected_output": tc.expected_output,
        "is_public": tc.is_public,
        "comparison_mode": tc.comparison_mode,
        "float_tolerance": tc.float_tolerance,
    }


@router.patch("/test-cases/{test_id}", dependencies=[Depends(require_admin)])
async def update_test_case(test_id: uuid.UUID, body: TestCaseUpdate,
                           session: AsyncSession = Depends(get_session)):
    tc = await svc.update_test_case(session, test_id, body.model_dump(exclude_unset=True))
    return {
        "id": str(tc.id),
        "input": tc.input,
        "expected_output": tc.expected_output,
        "is_public": tc.is_public,
        "comparison_mode": tc.comparison_mode,
        "float_tolerance": tc.float_tolerance,
    }


@router.delete("/test-cases/{test_id}", dependencies=[Depends(require_admin)])
async def delete_test_case(test_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    await svc.delete_test_case(session, test_id)
    return {"deleted": str(test_id)}


# --------------------------------------------------------------------------
# rounds & changeover
# --------------------------------------------------------------------------
@router.post("/teams/{team_id}/round/{action}", dependencies=[Depends(require_admin)])
async def team_round(team_id: uuid.UUID, action: str,
                     session: AsyncSession = Depends(get_session)):
    return team_out(await svc.transition_team_round(session, team_id, action))


@router.post("/batches/{batch_id}/round/{action}", dependencies=[Depends(require_admin)])
async def batch_round(batch_id: uuid.UUID, action: str,
                      session: AsyncSession = Depends(get_session)):
    return batch_out(await svc.transition_batch_round(session, batch_id, action))


@router.post("/batches/{batch_id}/end-batch", dependencies=[Depends(require_admin)])
async def end_batch(batch_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    """Close rounds + sign out stations (tokens revoked)."""
    return await svc.end_batch_sign_out(session, batch_id)


@router.get("/batches/{batch_id}/changeover", dependencies=[Depends(require_admin)])
async def changeover(batch_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    return await svc.changeover_status(session, batch_id)


@router.post("/batches/{batch_id}/seat-next", dependencies=[Depends(require_admin)])
async def seat_next(batch_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    return batch_out(await svc.seat_next_batch(session, batch_id))


# --------------------------------------------------------------------------
# scores / exports / health / overview
# --------------------------------------------------------------------------
@router.get("/events/{event_id}/scoreboard", dependencies=[Depends(require_admin)])
async def scoreboard(event_id: uuid.UUID, batch_id: uuid.UUID | None = Query(default=None),
                     session: AsyncSession = Depends(get_session)):
    await svc.get_event(session, event_id)
    return await score_svc.compute_scoreboard(session, event_id, batch_id)


@router.get("/events/{event_id}/scoreboard.csv", dependencies=[Depends(require_admin)])
async def scoreboard_csv(event_id: uuid.UUID, batch_id: uuid.UUID | None = Query(default=None),
                         session: AsyncSession = Depends(get_session)):
    await svc.get_event(session, event_id)
    rows = await score_svc.compute_scoreboard(session, event_id, batch_id)
    return PlainTextResponse(
        score_svc.scoreboard_csv(rows),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=scoreboard.csv"},
    )


@router.get("/events/{event_id}/submissions.csv", dependencies=[Depends(require_admin)])
async def submissions_csv(event_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    await svc.get_event(session, event_id)
    return PlainTextResponse(
        await score_svc.submissions_csv(session, event_id),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=submissions.csv"},
    )


@router.get("/runner-health", dependencies=[Depends(require_admin)])
async def runner_health():
    runner = get_runner(settings)
    health = await runner.health()
    return {"runner_mode": settings.runner_mode, **health}


@router.get("/overview", dependencies=[Depends(require_admin)])
async def overview(event_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    await svc.get_event(session, event_id)
    batches = list(
        (
            await session.execute(
                select(Batch).where(Batch.event_id == event_id).order_by(Batch.number)
            )
        )
        .scalars()
        .all()
    )
    batch_views = []
    for batch in batches:
        teams_res = await session.execute(
            select(Team)
            .where(Team.batch_id == batch.id)
            .order_by(Team.team_code)
            .options(selectinload(Team.stations))
        )
        teams = []
        for team in teams_res.scalars().all():
            teams.append({
                **team_out(team),
                "stations": [
                    {
                        **station_out(s),
                        "label": f"{team.team_code} / STATION-{s.number:02d}",
                    }
                    for s in team.stations
                ],
            })
        batch_views.append({**batch_out(batch), "teams": teams})
    queue = await svc.active_job_counts(session, event_id=event_id)
    recent = list(
        (
            await session.execute(
                select(Submission)
                .join(Station, Submission.station_id == Station.id)
                .join(Team, Station.team_id == Team.id)
                .where(Team.event_id == event_id)
                .order_by(Submission.created_at.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )
    return {
        "event_id": str(event_id),
        "batches": batch_views,
        "queue": queue,
        "recent_submissions": [
            {
                "id": str(s.id),
                "station_id": str(s.station_id),
                "language": s.language,
                "status": s.status,
                "verdict": s.verdict,
                "score": s.score,
                "created_at": as_utc(s.created_at).isoformat() if s.created_at else None,
            }
            for s in recent
        ],
    }
