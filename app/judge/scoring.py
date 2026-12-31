"""Scoring and ranking (PRD §7). Pure helpers + scoreboard computation."""

from datetime import datetime

from app.models.base import as_utc
from app.models.work import Submission


def submission_score(points_snapshot: int, hidden_passed: int, hidden_total: int) -> float:
    if hidden_total <= 0:
        return 0.0
    return points_snapshot * hidden_passed / hidden_total


def best_submission(submissions: list[Submission]) -> Submission | None:
    """Highest-scoring finished submission; earliest achieved wins ties."""
    finished = [s for s in submissions if s.verdict is not None]
    if not finished:
        return None
    return max(
        finished,
        key=lambda s: (s.score, -as_utc(s.created_at).timestamp()),
    )




def team_scoreboard_entry(team, stations_best: dict) -> dict:
    """Compute one team's scoreboard row.

    ``stations_best`` maps station_id -> (best Submission | None).
    Tie-break elapsed = (latest best-achieved time across stations)
    minus the team's own round-open time (PRD §7.3).
    """
    from app.models.base import as_utc

    score = 0.0
    achieved_times: list[datetime] = []
    opened_at = as_utc(team.round_opened_at)
    for best in stations_best.values():
        if best is None:
            continue
        score += best.score
        achieved = as_utc(best.finished_at) or as_utc(best.created_at)
        if achieved is not None:
            achieved_times.append(achieved)
    elapsed_seconds: float | None = None
    if opened_at is not None and achieved_times:
        elapsed_seconds = (max(achieved_times) - opened_at).total_seconds()
    elif opened_at is not None:
        elapsed_seconds = 0.0
    return {
        "team_id": str(team.id),
        "team_code": team.team_code,
        "name": team.name,
        "batch_id": str(team.batch_id) if team.batch_id else None,
        "round_status": team.round_status,
        "score": score,
        "elapsed_seconds": elapsed_seconds,
        "round_closed_at": as_utc(team.round_closed_at).isoformat()
        if as_utc(team.round_closed_at)
        else None,
    }


def scoreboard_sort_key(row: dict):
    """Higher score first; then smaller elapsed; then earlier close."""
    elapsed = row["elapsed_seconds"]
    closed = row["round_closed_at"] or "9999"
    return (-row["score"], elapsed if elapsed is not None else float("inf"), closed, row["team_code"])
