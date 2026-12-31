"""Station-side logic: payload assembly and draft saving (PRD §5)."""

import uuid

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.models.base import as_utc
from app.models.problem import Problem
from app.models.team import Station
from app.models.work import Draft


async def load_station_problem(station: Station, session: AsyncSession) -> Problem:
    res = await session.execute(
        select(Problem)
        .where(Problem.id == station.problem_id)
        .options(selectinload(Problem.test_cases), selectinload(Problem.starter_code))
    )
    problem = res.scalar_one()
    return problem


async def station_payload(session: AsyncSession, station: Station) -> dict:
    problem = await load_station_problem(station, session)
    team = station.team
    drafts_res = await session.execute(
        select(Draft).where(Draft.station_id == station.id)
    )
    drafts = {
        d.language: {
            "source": d.source,
            "revision": d.revision,
            "updated_at": as_utc(d.updated_at).isoformat() if d.updated_at else None,
        }
        for d in drafts_res.scalars().all()
    }
    starters = {sc.language: sc.source for sc in problem.starter_code}
    # Only PUBLIC tests (with outputs) ever reach a station (PRD §14.1).
    public_tests = [
        {
            "id": str(tc.id),
            "input": tc.input,
            "expected_output": tc.expected_output,
            "comparison_mode": tc.comparison_mode,
        }
        for tc in problem.test_cases
        if tc.is_public
    ]
    return {
        "station_id": str(station.id),
        "station_label": f"{team.team_code} / STATION-{station.number:02d}",
        "team": {"id": str(team.id), "team_code": team.team_code, "name": team.name},
        "batch_id": str(team.batch_id) if team.batch_id else None,
        "round_status": team.round_status,
        "problem": {
            "id": str(problem.id),
            "title": problem.title,
            "statement": problem.statement,
            "type": problem.type,
            "points": problem.points,
            "languages": problem.languages,
            "time_limit_ms": problem.time_limit_ms,
            "memory_limit_bytes": problem.memory_limit_bytes,
        },
        "public_tests": public_tests,
        "starter_code": starters,
        "drafts": drafts,
    }


async def save_draft(
    session: AsyncSession,
    station: Station,
    language: str,
    source: str,
    revision: int,
) -> Draft:
    """Save with optimistic revision check (PRD §5.5).

    First save for a language: the client sends revision 0 (or the revision
    from GET /station). A mismatched revision means another tab saved
    meanwhile — reject with 409 and the server copy so the UI can show the
    conflict instead of overwriting.
    """
    problem = await load_station_problem(station, session)
    if language not in (problem.languages or []):
        raise HTTPException(status_code=422, detail="language not enabled for this problem")
    if len(source.encode()) > settings.max_source_bytes:
        raise HTTPException(status_code=422, detail="source exceeds maximum size")
    draft = await session.scalar(
        select(Draft).where(Draft.station_id == station.id, Draft.language == language)
    )
    if draft is None:
        if revision != 0:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "draft conflict",
                    "server_revision": 0,
                    "server_source": "",
                },
            )
        draft = Draft(station_id=station.id, language=language, source=source, revision=1)
        session.add(draft)
    else:
        if revision != draft.revision:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "draft conflict: saved by another tab",
                    "server_revision": draft.revision,
                    "server_source": draft.source,
                },
            )
        draft.source = source
        draft.revision += 1
    await session.commit()
    await session.refresh(draft)
    return draft


async def effective_source(
    session: AsyncSession, station: Station, language: str, provided: str | None
) -> str:
    """Source precedence for Run/Submit: explicit > draft > starter > ''."""
    if provided is not None:
        return provided
    draft = await session.scalar(
        select(Draft).where(Draft.station_id == station.id, Draft.language == language)
    )
    if draft is not None:
        return draft.source
    problem = await load_station_problem(station, session)
    for sc in problem.starter_code:
        if sc.language == language:
            return sc.source
    return ""


async def touch_station(session: AsyncSession, station_id: uuid.UUID) -> None:
    station = await session.get(Station, station_id)
    if station is not None:
        from app.models.base import utcnow

        station.last_seen_at = utcnow()
        await session.commit()


async def authenticate_station(session: AsyncSession, code: str) -> Station | None:
    """Find a station by code lookup hash and verify the salted hash."""
    from app.core import security

    station = await session.scalar(
        select(Station).where(Station.code_lookup == security.station_code_lookup(code))
    )
    if station is None:
        return None
    if not security.verify_station_code(code, station.code_hash):
        return None
    return station
