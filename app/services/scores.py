"""Scoreboard computation and CSV exports (PRD §6, §7)."""

import csv
import io
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.judge.scoring import best_submission, scoreboard_sort_key, team_scoreboard_entry
from app.models.base import as_utc
from app.models.event import Batch
from app.models.team import Station, Team
from app.models.work import Submission


async def compute_scoreboard(
    session: AsyncSession, event_id: uuid.UUID, batch_id: uuid.UUID | None = None
) -> list[dict]:
    query = select(Team).where(Team.event_id == event_id)
    if batch_id is not None:
        query = query.where(Team.batch_id == batch_id)
    teams = list((await session.execute(query)).scalars().all())
    rows: list[dict] = []
    for team in teams:
        stations = list(
            (await session.execute(select(Station).where(Station.team_id == team.id)))
            .scalars()
            .all()
        )
        stations_best: dict[uuid.UUID, Submission | None] = {}
        for station in stations:
            subs = list(
                (
                    await session.execute(
                        select(Submission).where(Submission.station_id == station.id)
                    )
                )
                .scalars()
                .all()
            )
            stations_best[station.id] = best_submission(subs)
        row = team_scoreboard_entry(team, stations_best)
        # Display extras (not part of ranking).
        row["stations"] = {
            str(sid): {
                "score": best.score if best else 0.0,
                "verdict": best.verdict if best else None,
            }
            for sid, best in stations_best.items()
        }
        rows.append(row)
    rows.sort(key=scoreboard_sort_key)
    for i, row in enumerate(rows, start=1):
        row["rank"] = i
    return rows


def scoreboard_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["rank", "team_code", "name", "batch_id", "score", "elapsed_seconds", "round_status"])
    for r in rows:
        writer.writerow([
            r["rank"], r["team_code"], r["name"], r["batch_id"] or "",
            f"{r['score']:.2f}",
            "" if r["elapsed_seconds"] is None else f"{r['elapsed_seconds']:.0f}",
            r["round_status"],
        ])
    return buf.getvalue()


async def submissions_csv(session: AsyncSession, event_id: uuid.UUID) -> str:
    query = (
        select(Submission, Station, Team)
        .join(Station, Submission.station_id == Station.id)
        .join(Team, Station.team_id == Team.id)
        .where(Team.event_id == event_id)
        .order_by(Submission.created_at)
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "submission_id", "created_at", "team_code", "station_number",
        "language", "status", "verdict", "hidden_passed", "hidden_total", "score",
    ])
    for sub, station, team in (await session.execute(query)).all():
        writer.writerow([
            str(sub.id),
            as_utc(sub.created_at).isoformat() if sub.created_at else "",
            team.team_code,
            station.number,
            sub.language,
            sub.status,
            sub.verdict or "",
            sub.hidden_passed,
            sub.hidden_total,
            f"{sub.score:.2f}",
        ])
    return buf.getvalue()


async def batch_label(session: AsyncSession, batch_id: uuid.UUID | None) -> str:
    if batch_id is None:
        return ""
    batch = await session.get(Batch, batch_id)
    return batch.label if batch else ""
