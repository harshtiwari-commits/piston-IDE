import uuid

from sqlalchemy import select

from app.judge.runner import BaseRunner, RunnerRequest, RunnerResult, RunnerUnavailable, StageResult
from app.models.work import Job, Submission
from app.models.work import TestResult as TR
from app.services.jobs import process_job
from tests.conftest import station_headers


class StubRunner(BaseRunner):
    """Outputs keyed by stdin; marker sources select special behaviours."""

    def __init__(self, outputs: dict[str, str], infra: bool = False):
        self.outputs = outputs
        self.infra = infra

    async def execute(self, request: RunnerRequest) -> RunnerResult:
        if self.infra:
            raise RunnerUnavailable("runner down (stub)")
        if "__COMPILE_ERROR__" in request.source:
            return RunnerResult(compile=StageResult(code=1, stderr="gcc: error"),
                                run=StageResult())
        return RunnerResult(run=StageResult(code=0, stdout=self.outputs.get(request.stdin, ""), time_ms=5))


async def _submit(world, source: str) -> str:
    headers = await station_headers(world, 0)
    resp = await world.client.post("/api/submit", headers=headers, json={
        "language": "python", "source": source, "request_key": str(uuid.uuid4())})
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def test_partial_credit_scoring(open_world, session_factory):
    job_id = await _submit(open_world, "print('ok')")
    # public "1 2"->3 ok, hidden "2 3"->5 ok, hidden "10 20"->30 wrong (31)
    runner = StubRunner({"1 2": "3\n", "2 3": "5\n", "10 20": "31\n"})
    await process_job(session_factory, runner, uuid.UUID(job_id))

    async with session_factory() as session:
        sub = await session.scalar(select(Submission))
        assert sub.verdict == "Wrong Answer"
        assert sub.hidden_passed == 1 and sub.hidden_total == 2
        assert sub.public_passed == 1
        assert sub.score == 50.0  # 100 points * 1/2 hidden
        results = list((await session.execute(select(TR))).scalars().all())
        assert len(results) == 3


async def test_compile_error_stops_remaining(open_world, session_factory):
    job_id = await _submit(open_world, "__COMPILE_ERROR__")
    await process_job(session_factory, StubRunner({}), uuid.UUID(job_id))
    async with session_factory() as session:
        sub = await session.scalar(select(Submission))
        assert sub.verdict == "Compile Error" and sub.score == 0.0
        results = list((await session.execute(
            select(TR).order_by(TR.position))).scalars().all())
        assert results[0].verdict == "Compile Error"
        assert all(r.verdict == "Skipped" for r in results[1:])


async def test_infra_failure_requeues_never_scores(open_world, session_factory):
    job_id = await _submit(open_world, "print(1)")
    await process_job(session_factory, StubRunner({}, infra=True), uuid.UUID(job_id))
    async with session_factory() as session:
        job = await session.get(Job, uuid.UUID(job_id))
        assert job.status == "queued" and job.attempts >= 1  # retry later
        sub = await session.scalar(select(Submission))
        assert sub.verdict is None and sub.score == 0.0
        results = list((await session.execute(select(TR))).scalars().all())
        assert results == []  # nothing scored from a failed attempt


async def test_run_job_result(open_world, session_factory):
    headers = await station_headers(open_world, 0)
    resp = await open_world.client.post("/api/run", headers=headers, json={
        "language": "python", "source": "print(9)", "stdin": "hello",
        "request_key": str(uuid.uuid4())})
    assert resp.status_code == 201, resp.text
    job_id = resp.json()["id"]
    await process_job(session_factory, StubRunner({"hello": "echoed\n"}), uuid.UUID(job_id))
    async with session_factory() as session:
        job = await session.get(Job, uuid.UUID(job_id))
        assert job.status == "done"
        assert job.result["stdout"] == "echoed\n"


async def test_cooldown_after_finished_submit(open_world, session_factory):
    job_id = await _submit(open_world, "print(1)")
    await process_job(session_factory, StubRunner(
        {"1 2": "3", "2 3": "5", "10 20": "30"}), uuid.UUID(job_id))
    headers = await station_headers(open_world, 0)
    resp = await open_world.client.post("/api/submit", headers=headers, json={
        "language": "python", "source": "print(2)", "request_key": str(uuid.uuid4())})
    assert resp.status_code == 429  # 15s cooldown (default settings)
