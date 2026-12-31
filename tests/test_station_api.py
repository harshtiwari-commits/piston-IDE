import uuid

import pytest

from tests.conftest import station_headers


async def test_station_login_and_payload(world):
    # wrong code
    resp = await world.client.post("/api/session", json={"station_code": "nope"})
    assert resp.status_code == 401

    headers = await station_headers(world, 0)
    resp = await world.client.get("/api/station", headers=headers)
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["station_label"] == "TEAM-01 / STATION-01"
    assert payload["round_status"] == "scheduled"
    assert payload["problem"]["languages"] == ["python"]
    # only the public test is exposed; hidden input/output must not appear
    assert len(payload["public_tests"]) == 1
    blob = resp.text
    assert "2 3" not in blob and "\"5\"" not in blob.split("public_tests")[1]


async def test_draft_save_and_stale_conflict(world):
    headers = await station_headers(world, 0)
    resp = await world.client.put("/api/drafts/python", headers=headers,
                                  json={"source": "print(1)", "revision": 0})
    assert resp.status_code == 200, resp.text
    assert resp.json()["revision"] == 1

    resp = await world.client.put("/api/drafts/python", headers=headers,
                                  json={"source": "print(2)", "revision": 1})
    assert resp.status_code == 200 and resp.json()["revision"] == 2

    # stale tab (still on revision 1) must be rejected, not overwrite
    resp = await world.client.put("/api/drafts/python", headers=headers,
                                  json={"source": "print(3)", "revision": 1})
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["server_revision"] == 2
    assert detail["server_source"] == "print(2)"


async def test_submit_blocked_until_round_open(open_world):
    headers = await station_headers(open_world, 0)
    key = str(uuid.uuid4())
    resp = await open_world.client.post("/api/submit", headers=headers, json={
        "language": "python", "source": "print(3)", "request_key": key})
    assert resp.status_code == 201, resp.text
    job = resp.json()
    assert job["status"] == "queued" and job["kind"] == "submit"

    # one active job per station
    resp = await open_world.client.post("/api/submit", headers=headers, json={
        "language": "python", "source": "print(4)", "request_key": str(uuid.uuid4())})
    assert resp.status_code == 409

    # idempotent replay of the same request_key returns the same job
    resp = await open_world.client.post("/api/submit", headers=headers, json={
        "language": "python", "source": "print(3)", "request_key": key})
    assert resp.status_code == 200 and resp.json()["id"] == job["id"]

    # polling isolation: another station gets 404
    other = await station_headers(open_world, 1)
    resp = await open_world.client.get(f"/api/jobs/{job['id']}", headers=other)
    assert resp.status_code == 404

    # history shows the submission
    resp = await open_world.client.get("/api/submissions", headers=headers)
    assert resp.status_code == 200 and len(resp.json()) == 1


async def test_submit_requires_open_round(world):
    headers = await station_headers(world, 0)
    resp = await world.client.post("/api/submit", headers=headers, json={
        "language": "python", "source": "x", "request_key": str(uuid.uuid4())})
    assert resp.status_code == 403  # round still scheduled

    resp = await world.client.post("/api/run", headers=headers, json={
        "language": "python", "source": "x", "stdin": "1", "request_key": str(uuid.uuid4())})
    assert resp.status_code == 403


async def test_run_and_pause_gating(open_world):
    headers = await station_headers(open_world, 0)
    resp = await open_world.client.post("/api/run", headers=headers, json={
        "language": "python", "source": "print(1)", "stdin": "hi",
        "request_key": str(uuid.uuid4())})
    assert resp.status_code == 201 and resp.json()["kind"] == "run"

    # pause the team round: drafts still save, run/submit blocked
    resp = await open_world.client.post(
        f"/api/admin/teams/{open_world.team_id}/round/pause", headers=open_world.admin_headers)
    assert resp.status_code == 200
    resp = await open_world.client.put("/api/drafts/python", headers=headers,
                                       json={"source": "y", "revision": 0})
    assert resp.status_code == 200
    resp = await open_world.client.post("/api/run", headers=headers, json={
        "language": "python", "source": "y", "stdin": "", "request_key": str(uuid.uuid4())})
    assert resp.status_code == 403
