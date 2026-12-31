import uuid
from datetime import timedelta

from sqlalchemy import select

from app.models.base import utcnow
from app.models.team import Team
from app.models.work import Submission
from app.services.scores import compute_scoreboard
from tests.conftest import station_headers
from tests.test_judge_pipeline import StubRunner
from app.services.jobs import process_job


async def test_admin_auth_required(client):
    resp = await client.post("/api/admin/login", json={"password": "wrong"})
    assert resp.status_code == 401
    resp = await client.post("/api/admin/events", json={"name": "X"})
    assert resp.status_code == 401


async def test_round_state_machine(world):
    # pause before open -> 409
    resp = await world.client.post(f"/api/admin/teams/{world.team_id}/round/pause",
                                   headers=world.admin_headers)
    assert resp.status_code == 409
    resp = await world.client.post(f"/api/admin/teams/{world.team_id}/round/open",
                                   headers=world.admin_headers)
    assert resp.status_code == 200 and resp.json()["round_status"] == "open"
    assert resp.json()["round_opened_at"] is not None
    # reopening an open round is a no-op success
    resp = await world.client.post(f"/api/admin/teams/{world.team_id}/round/open",
                                   headers=world.admin_headers)
    assert resp.status_code == 200


async def test_changeover_gating_and_signout(open_world, session_factory):
    headers = await station_headers(open_world, 0)
    resp = await open_world.client.post("/api/submit", headers=headers, json={
        "language": "python", "source": "print(1)", "request_key": str(uuid.uuid4())})
    assert resp.status_code == 201
    job_id = resp.json()["id"]

    # second batch in the same event for the seat-next check
    batch2 = (await open_world.client.post(
        f"/api/admin/events/{open_world.event_id}/batches",
        json={"number": 2, "label": "Batch 2"}, headers=open_world.admin_headers)).json()

    # end batch 1: rounds closed, station tokens revoked
    resp = await open_world.client.post(
        f"/api/admin/batches/{open_world.batch_id}/end-batch", headers=open_world.admin_headers)
    assert resp.status_code == 200 and resp.json()["stations_signed_out"] == 3
    resp = await open_world.client.get("/api/station", headers=headers)
    assert resp.status_code == 401  # old token revoked

    # queue not empty -> changeover blocks seating
    resp = await open_world.client.get(
        f"/api/admin/batches/{open_world.batch_id}/changeover", headers=open_world.admin_headers)
    assert resp.json()["queue_empty"] is False
    assert resp.json()["can_seat_next"] is False
    resp = await open_world.client.post(
        f"/api/admin/batches/{batch2['id']}/seat-next", headers=open_world.admin_headers)
    assert resp.status_code == 409

    # drain the queue, then seating works
    await process_job(session_factory, StubRunner(
        {"1 2": "3", "2 3": "5", "10 20": "30"}), uuid.UUID(job_id))
    resp = await open_world.client.get(
        f"/api/admin/batches/{open_world.batch_id}/changeover", headers=open_world.admin_headers)
    assert resp.json()["can_seat_next"] is True
    resp = await open_world.client.post(
        f"/api/admin/batches/{batch2['id']}/seat-next", headers=open_world.admin_headers)
    assert resp.status_code == 200 and resp.json()["status"] == "active"


async def test_scoreboard_tiebreak_elapsed(world, session_factory):
    """Equal scores: team that reached its final score sooner from its own
    round start ranks first (PRD §7.3)."""
    now = utcnow()
    # second team in same batch
    team2 = (await world.client.post(
        f"/api/admin/batches/{world.batch_id}/teams",
        json={"team_code": "TEAM-02", "name": "Beta"}, headers=world.admin_headers)).json()
    async with session_factory() as session:
        t1 = await session.get(Team, uuid.UUID(world.team_id))
        t2 = await session.get(Team, uuid.UUID(team2["id"]))
        t1.round_opened_at = now - timedelta(hours=2)   # started earlier
        t2.round_opened_at = now - timedelta(hours=1)   # started later
        from app.models.team import Station
        s1 = (await session.execute(select(Station).where(Station.team_id == t1.id))).scalars().first()
        s2 = (await session.execute(select(Station).where(Station.team_id == t2.id))).scalars().first()
        # both reach score 100 at now-30m; elapsed: t1=90m, t2=30m -> t2 first
        for station in (s1,):
            session.add(Submission(station_id=station.id, language="python",
                                   source_snapshot="x", status="done", verdict="Accepted",
                                   hidden_passed=2, hidden_total=2, points_snapshot=100,
                                   score=100.0, finished_at=now - timedelta(minutes=30)))
        # t2 needs a station: create via service shape (direct ORM)
        from app.core import security
        s2 = Station(team_id=t2.id, number=1, problem_id=uuid.UUID(world.problem_id),
                     code_hash=security.hash_station_code("CR-testcode123"),
                     code_lookup=security.station_code_lookup("CR-testcode123"))
        session.add(s2)
        await session.flush()
        session.add(Submission(station_id=s2.id, language="python",
                               source_snapshot="x", status="done", verdict="Accepted",
                               hidden_passed=2, hidden_total=2, points_snapshot=100,
                               score=100.0, finished_at=now - timedelta(minutes=30)))
        await session.commit()

    async with session_factory() as session:
        rows = await compute_scoreboard(session, uuid.UUID(world.event_id))
    assert rows[0]["team_code"] == "TEAM-02"
    assert rows[0]["score"] == rows[1]["score"] == 100.0
    assert rows[0]["elapsed_seconds"] < rows[1]["elapsed_seconds"]
