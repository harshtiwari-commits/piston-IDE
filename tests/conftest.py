"""Test fixtures: in-memory SQLite, dependency-overridden session,
worker disabled (jobs are processed explicitly via process_job)."""

import os

os.environ.setdefault("ADMIN_PASSWORD", "test-password-123")
os.environ.setdefault("AUTH_SECRET", "test-secret-for-unit-tests-only")
os.environ.setdefault("RUNNER_MODE", "fake")
os.environ.setdefault("WORKER_ENABLED", "false")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

import uuid
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.database import get_session
from app.main import app
from app.models import Base


@pytest.fixture(autouse=True)
def _reset_login_limiter():
    from app.core import security

    security.login_limiter._hits.clear()
    yield
    security.login_limiter._hits.clear()


@pytest.fixture
async def session_factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    yield factory
    await engine.dispose()


@pytest.fixture
async def client(session_factory):
    async def override_get_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest.fixture
async def admin_headers(client):
    resp = await client.post("/api/admin/login", json={"password": "test-password-123"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


async def station_headers(world, index: int = 0):
    code = world.station_codes[index]
    # login needs a client; caller passes via world.client
    resp = await world.client.post("/api/session", json={"station_code": code})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


@pytest.fixture
async def world(client, admin_headers):
    """Event with 1 batch, 1 team, 3 stations, 1 python problem
    (1 public + 2 hidden tests, 100 points)."""
    event = (await client.post("/api/admin/events", json={"name": "Test Event"}, headers=admin_headers)).json()
    batch = (await client.post(f"/api/admin/events/{event['id']}/batches",
                               json={"number": 1, "label": "Batch 1"}, headers=admin_headers)).json()
    problem = (await client.post("/api/admin/problems", headers=admin_headers, json={
        "title": "Add",
        "statement": "Read two ints, print their sum.",
        "type": "programming",
        "points": 100,
        "languages": ["python"],
        "time_limit_ms": 2000,
        "starter_code": [{"language": "python", "source": "# solution here\n"}],
        "test_cases": [
            {"input": "1 2", "expected_output": "3", "is_public": True},
            {"input": "2 3", "expected_output": "5", "is_public": False},
            {"input": "10 20", "expected_output": "30", "is_public": False},
        ],
    })).json()
    team = (await client.post(f"/api/admin/batches/{batch['id']}/teams",
                              json={"team_code": "TEAM-01", "name": "Alpha"}, headers=admin_headers)).json()
    station_codes = []
    station_ids = []
    for n in (1, 2, 3):
        st = (await client.post(f"/api/admin/teams/{team['id']}/stations",
                                json={"number": n, "problem_id": problem["id"]},
                                headers=admin_headers)).json()
        station_codes.append(st["station_code"])
        station_ids.append(st["id"])
    return SimpleNamespace(
        client=client,
        admin_headers=admin_headers,
        event_id=event["id"],
        batch_id=batch["id"],
        team_id=team["id"],
        problem_id=problem["id"],
        problem=problem,
        station_ids=station_ids,
        station_codes=station_codes,
        uuid=str(uuid.uuid4()),
    )


@pytest.fixture
async def open_world(world):
    resp = await world.client.post(
        f"/api/admin/batches/{world.batch_id}/round/open", headers=world.admin_headers
    )
    assert resp.status_code == 200, resp.text
    return world
