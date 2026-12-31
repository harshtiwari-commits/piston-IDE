"""Organiser-side business logic: setup entities, round state machine,
batch changeover (PRD §3, §6)."""

import uuid

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core import security
from app.models.base import utcnow
from app.models.event import BATCH_ACTIVE, BATCH_CLOSED, BATCH_SCHEDULED, Batch, Event
from app.models.problem import (
    COMPARE_MODES,
    LANGUAGES,
    PROBLEM_DEBUGGING,
    PROBLEM_PROGRAMMING,
    Problem,
    StarterCode,
    TestCase,
)
from app.models.team import (
    ROUND_CLOSED,
    ROUND_OPEN,
    ROUND_PAUSED,
    ROUND_SCHEDULED,
    Station,
    Team,
)
from app.models.work import JOB_QUEUED, JOB_RUNNING, Job


def _not_found(what: str) -> HTTPException:
    return HTTPException(status_code=404, detail=f"{what} not found")


async def get_event(session: AsyncSession, event_id: uuid.UUID) -> Event:
    event = await session.get(Event, event_id)
    if event is None:
        raise _not_found("event")
    return event


async def get_batch(session: AsyncSession, batch_id: uuid.UUID) -> Batch:
    batch = await session.get(Batch, batch_id)
    if batch is None:
        raise _not_found("batch")
    return batch


async def get_team(session: AsyncSession, team_id: uuid.UUID) -> Team:
    team = await session.get(Team, team_id)
    if team is None:
        raise _not_found("team")
    return team


async def get_station(session: AsyncSession, station_id: uuid.UUID) -> Station:
    station = await session.get(Station, station_id)
    if station is None:
        raise _not_found("station")
    return station


async def get_problem(session: AsyncSession, problem_id: uuid.UUID) -> Problem:
    problem = await session.get(Problem, problem_id)
    if problem is None:
        raise _not_found("problem")
    return problem


# --------------------------------------------------------------------------
# setup
# --------------------------------------------------------------------------
async def create_event(session: AsyncSession, name: str) -> Event:
    event = Event(name=name.strip())
    if not event.name:
        raise HTTPException(status_code=422, detail="event name is required")
    session.add(event)
    await session.commit()
    await session.refresh(event)
    return event


async def create_batch(session: AsyncSession, event_id: uuid.UUID, number: int, label: str) -> Batch:
    await get_event(session, event_id)
    dup = await session.scalar(
        select(Batch.id).where(Batch.event_id == event_id, Batch.number == number)
    )
    if dup is not None:
        raise HTTPException(status_code=409, detail="batch number already exists in this event")
    batch = Batch(event_id=event_id, number=number, label=label)
    session.add(batch)
    await session.commit()
    await session.refresh(batch)
    return batch


async def create_team(
    session: AsyncSession, reg: dict
) -> Team:
    event_id = reg["event_id"]
    await get_event(session, event_id)
    team_code = reg["team_code"].strip()
    if not team_code:
        raise HTTPException(status_code=422, detail="team_code is required")
    dup = await session.scalar(
        select(Team.id).where(Team.event_id == event_id, Team.team_code == team_code)
    )
    if dup is not None:
        raise HTTPException(status_code=409, detail="team code already exists in this event")
    batch_id = reg.get("batch_id")
    if batch_id is not None:
        batch = await get_batch(session, batch_id)
        if batch.event_id != event_id:
            raise HTTPException(status_code=422, detail="batch belongs to a different event")
    team = Team(
        event_id=event_id,
        batch_id=batch_id,
        team_code=team_code,
        name=reg.get("name", ""),
    )
    session.add(team)
    await session.commit()
    await session.refresh(team)
    return team


async def create_station(
    session: AsyncSession, team_id: uuid.UUID, number: int, problem_id: uuid.UUID
) -> tuple[Station, str]:
    """Returns (station, plaintext_station_code) — code shown once."""
    team = await get_team(session, team_id)
    await get_problem(session, problem_id)
    if number not in (1, 2, 3):
        raise HTTPException(status_code=422, detail="station number must be 1, 2 or 3")
    dup = await session.scalar(
        select(Station.id).where(Station.team_id == team_id, Station.number == number)
    )
    if dup is not None:
        raise HTTPException(status_code=409, detail="station number already exists for this team")
    # Warn-level only: a team is exactly 3 stations in the relay format.
    code = security.generate_station_code()
    station = Station(
        team_id=team.id,
        number=number,
        problem_id=problem_id,
        code_hash=security.hash_station_code(code),
        code_lookup=security.station_code_lookup(code),
    )
    session.add(station)
    await session.commit()
    await session.refresh(station)
    return station, code


async def reset_station_code(
    session: AsyncSession, station_id: uuid.UUID
) -> tuple[Station, str]:
    """Issue a new code and revoke outstanding tokens for the station."""
    station = await get_station(session, station_id)
    code = security.generate_station_code()
    station.code_hash = security.hash_station_code(code)
    station.code_lookup = security.station_code_lookup(code)
    station.session_epoch += 1
    await session.commit()
    await session.refresh(station)
    return station, code


# --------------------------------------------------------------------------
# problems & tests
# --------------------------------------------------------------------------
def _validate_problem_fields(
    *,
    type_: str | None = None,
    languages: list[str] | None = None,
    points: int | None = None,
    time_limit_ms: int | None = None,
    memory_limit_bytes: int | None = None,
) -> None:
    if type_ is not None and type_ not in (PROBLEM_PROGRAMMING, PROBLEM_DEBUGGING):
        raise HTTPException(status_code=422, detail="type must be programming or debugging")
    if languages is not None:
        if not languages or any(lang not in LANGUAGES for lang in languages):
            raise HTTPException(
                status_code=422,
                detail=f"languages must be a non-empty subset of {list(LANGUAGES)}",
            )
    if points is not None and points < 0:
        raise HTTPException(status_code=422, detail="points cannot be negative")
    if time_limit_ms is not None and time_limit_ms <= 0:
        raise HTTPException(status_code=422, detail="time_limit_ms must be positive")
    if memory_limit_bytes is not None and memory_limit_bytes <= 0:
        raise HTTPException(status_code=422, detail="memory_limit_bytes must be positive")


def _validate_test_fields(comparison_mode: str | None, *, input_: str | None = None,
                          expected: str | None = None, source: str = "test") -> None:
    if comparison_mode is not None and comparison_mode not in COMPARE_MODES:
        raise HTTPException(
            status_code=422, detail=f"comparison_mode must be one of {list(COMPARE_MODES)}"
        )


async def create_problem(session: AsyncSession, data: dict) -> Problem:
    _validate_problem_fields(
        type_=data.get("type", PROBLEM_PROGRAMMING),
        languages=data.get("languages") or list(LANGUAGES),
        points=data.get("points", 100),
        time_limit_ms=data.get("time_limit_ms", 2000),
        memory_limit_bytes=data.get("memory_limit_bytes", 256 * 1024 * 1024),
    )
    if not (data.get("statement") or "").strip():
        raise HTTPException(status_code=422, detail="statement is required")
    problem = Problem(
        title=data.get("title", ""),
        statement=data["statement"],
        type=data.get("type", PROBLEM_PROGRAMMING),
        points=data.get("points", 100),
        languages=data.get("languages") or list(LANGUAGES),
        time_limit_ms=data.get("time_limit_ms", 2000),
        memory_limit_bytes=data.get("memory_limit_bytes", 256 * 1024 * 1024),
    )
    session.add(problem)
    await session.flush()
    for sc in data.get("starter_code", []):
        if sc["language"] not in LANGUAGES:
            raise HTTPException(status_code=422, detail=f"unknown language: {sc['language']}")
        session.add(
            StarterCode(
                problem_id=problem.id, language=sc["language"], source=sc.get("source", "")
            )
        )
    for i, tc in enumerate(data.get("test_cases", [])):
        _validate_test_fields(tc.get("comparison_mode", "exact"))
        session.add(
            TestCase(
                problem_id=problem.id,
                position=i,
                input=tc.get("input", ""),
                expected_output=tc.get("expected_output", ""),
                is_public=bool(tc.get("is_public", False)),
                comparison_mode=tc.get("comparison_mode", "exact"),
                float_tolerance=tc.get("float_tolerance"),
            )
        )
    await session.commit()
    await session.refresh(problem)
    return problem


async def update_problem(session: AsyncSession, problem_id: uuid.UUID, fields: dict) -> Problem:
    problem = await get_problem(session, problem_id)
    _validate_problem_fields(
        type_=fields.get("type"),
        languages=fields.get("languages"),
        points=fields.get("points"),
        time_limit_ms=fields.get("time_limit_ms"),
        memory_limit_bytes=fields.get("memory_limit_bytes"),
    )
    for key, value in fields.items():
        if value is not None:
            setattr(problem, key, value)
    await session.commit()
    await session.refresh(problem)
    return problem


async def delete_problem(session: AsyncSession, problem_id: uuid.UUID) -> None:
    await get_problem(session, problem_id)
    in_use = await session.scalar(
        select(func.count()).select_from(Station).where(Station.problem_id == problem_id)
    )
    if in_use:
        raise HTTPException(
            status_code=409, detail="problem is assigned to stations and cannot be deleted"
        )
    problem = await get_problem(session, problem_id)
    await session.delete(problem)
    await session.commit()


async def create_test_case(session: AsyncSession, problem_id: uuid.UUID, data: dict) -> TestCase:
    problem = await get_problem(session, problem_id)
    _validate_test_fields(data.get("comparison_mode", "exact"))
    position = await session.scalar(
        select(func.count()).select_from(TestCase).where(TestCase.problem_id == problem_id)
    )
    if position >= 20:
        raise HTTPException(
            status_code=422, detail="a problem may have at most 20 tests (PRD §4.3)"
        )
    tc = TestCase(
        problem_id=problem.id,
        position=int(position),
        input=data.get("input", ""),
        expected_output=data.get("expected_output", ""),
        is_public=bool(data.get("is_public", False)),
        comparison_mode=data.get("comparison_mode", "exact"),
        float_tolerance=data.get("float_tolerance"),
    )
    session.add(tc)
    await session.commit()
    await session.refresh(tc)
    return tc


async def update_test_case(session: AsyncSession, test_id: uuid.UUID, fields: dict) -> TestCase:
    tc = await session.get(TestCase, test_id)
    if tc is None:
        raise _not_found("test case")
    _validate_test_fields(fields.get("comparison_mode"))
    for key, value in fields.items():
        if value is not None:
            setattr(tc, key, value)
    await session.commit()
    await session.refresh(tc)
    return tc


async def delete_test_case(session: AsyncSession, test_id: uuid.UUID) -> None:
    tc = await session.get(TestCase, test_id)
    if tc is None:
        raise _not_found("test case")
    await session.delete(tc)
    await session.commit()


async def load_problem(session: AsyncSession, problem_id: uuid.UUID) -> Problem:
    res = await session.execute(
        select(Problem)
        .where(Problem.id == problem_id)
        .options(selectinload(Problem.test_cases), selectinload(Problem.starter_code))
    )
    problem = res.scalar_one_or_none()
    if problem is None:
        raise _not_found("problem")
    return problem


async def list_problems(session: AsyncSession) -> list[Problem]:
    res = await session.execute(
        select(Problem)
        .options(selectinload(Problem.test_cases), selectinload(Problem.starter_code))
        .order_by(Problem.created_at)
    )
    return list(res.scalars().all())


# --------------------------------------------------------------------------
# round state machine (PRD §3.4)
# --------------------------------------------------------------------------
def _open_team(team: Team) -> None:
    if team.round_status == ROUND_CLOSED:
        raise HTTPException(status_code=409, detail="round is closed")
    if team.round_status == ROUND_SCHEDULED:
        team.round_opened_at = utcnow()
    team.round_status = ROUND_OPEN


def _pause_team(team: Team) -> None:
    if team.round_status != ROUND_OPEN:
        raise HTTPException(status_code=409, detail="only an open round can be paused")
    team.round_status = ROUND_PAUSED


def _close_team(team: Team) -> None:
    if team.round_status == ROUND_CLOSED:
        return
    team.round_status = ROUND_CLOSED
    team.round_closed_at = utcnow()


async def transition_team_round(session: AsyncSession, team_id: uuid.UUID, action: str) -> Team:
    team = await get_team(session, team_id)
    if action == "open":
        _open_team(team)
    elif action == "pause":
        _pause_team(team)
    elif action == "close":
        _close_team(team)
    else:
        raise HTTPException(status_code=422, detail="action must be open, pause or close")
    await session.commit()
    await session.refresh(team)
    return team


async def _batch_teams(session: AsyncSession, batch_id: uuid.UUID) -> list[Team]:
    res = await session.execute(select(Team).where(Team.batch_id == batch_id))
    return list(res.scalars().all())


async def transition_batch_round(session: AsyncSession, batch_id: uuid.UUID, action: str) -> Batch:
    batch = await get_batch(session, batch_id)
    teams = await _batch_teams(session, batch_id)
    for team in teams:
        if action == "open":
            _open_team(team)
        elif action == "pause":
            _pause_team(team)
        elif action == "close":
            _close_team(team)
        else:
            raise HTTPException(status_code=422, detail="action must be open, pause or close")
    if action == "open":
        batch.status = BATCH_ACTIVE
    elif action == "close":
        batch.status = BATCH_CLOSED
    await session.commit()
    await session.refresh(batch)
    return batch


# --------------------------------------------------------------------------
# changeover (PRD §3.3)
# --------------------------------------------------------------------------
async def active_job_counts(session: AsyncSession, event_id: uuid.UUID | None = None) -> dict:
    conditions = [Job.status.in_([JOB_QUEUED, JOB_RUNNING])]
    query = select(Job.status, func.count()).join(
        Station, Job.station_id == Station.id
    ).join(Team, Station.team_id == Team.id)
    if event_id is not None:
        query = query.where(Team.event_id == event_id)
    query = query.where(*conditions).group_by(Job.status)
    counts = {JOB_QUEUED: 0, JOB_RUNNING: 0}
    for status, count in (await session.execute(query)).all():
        counts[status] = int(count)
    return {"queued": counts[JOB_QUEUED], "running": counts[JOB_RUNNING]}


async def end_batch_sign_out(session: AsyncSession, batch_id: uuid.UUID) -> dict:
    """Close the batch's rounds and revoke its stations' tokens."""
    batch = await get_batch(session, batch_id)
    teams = await _batch_teams(session, batch_id)
    for team in teams:
        _close_team(team)
    revoke_count = 0
    for team in teams:
        res = await session.execute(select(Station).where(Station.team_id == team.id))
        for station in res.scalars().all():
            station.session_epoch += 1
            revoke_count += 1
    batch.status = BATCH_CLOSED
    await session.commit()
    return {"batch_id": str(batch.id), "stations_signed_out": revoke_count}


async def changeover_status(session: AsyncSession, batch_id: uuid.UUID) -> dict:
    batch = await get_batch(session, batch_id)
    counts = await active_job_counts(session, event_id=batch.event_id)
    queue_empty = counts["queued"] == 0 and counts["running"] == 0
    return {
        "batch_id": str(batch.id),
        "batch_status": batch.status,
        "queue": counts,
        "queue_empty": queue_empty,
        "can_seat_next": queue_empty and batch.status == BATCH_CLOSED,
    }


async def seat_next_batch(session: AsyncSession, batch_id: uuid.UUID) -> Batch:
    """Activate a batch. Blocked while any job is queued/running in the
    event or another batch is already active (PRD §3.3 step 4)."""
    batch = await get_batch(session, batch_id)
    counts = await active_job_counts(session, event_id=batch.event_id)
    if counts["queued"] or counts["running"]:
        raise HTTPException(
            status_code=409, detail="job queue is not empty; changeover cannot seat the next batch"
        )
    other_active = await session.scalar(
        select(Batch.id).where(
            Batch.event_id == batch.event_id,
            Batch.status == BATCH_ACTIVE,
            Batch.id != batch.id,
        )
    )
    if other_active is not None:
        raise HTTPException(status_code=409, detail="another batch is already active")
    batch.status = BATCH_ACTIVE
    await session.commit()
    await session.refresh(batch)
    return batch
