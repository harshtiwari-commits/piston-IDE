"""Job enqueueing and processing: the judging pipeline (PRD §11).

Flow: authenticate/validate -> snapshot -> job row (queued) in PostgreSQL
-> worker claims -> one runner call per test -> backend compares outputs
-> verdicts + score stored. Infrastructure failures requeue the job and
are never recorded as code failures.
"""

import math
import uuid
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, settings as default_settings
from app.judge.runner import (
    LANGUAGE_META,
    BaseRunner,
    RunnerRequest,
    RunnerUnavailable,
)
from app.judge.scoring import submission_score
from app.judge.verdicts import map_test_verdict, overall_verdict
from app.models.base import as_utc, utcnow
from app.models.problem import Problem, TestCase
from app.models.team import ROUND_OPEN, Station
from app.models.work import (
    JOB_DONE,
    JOB_FAILED_INFRA,
    JOB_QUEUED,
    JOB_RUNNING,
    KIND_RUN,
    KIND_SUBMIT,
    VERDICT_COMPILE,
    VERDICT_SKIPPED,
    Draft,
    Job,
    Submission,
    TestResult,
)
from app.services.station import effective_source, load_station_problem

COMPILE_TIMEOUT_MS = {"c": 10000, "cpp": 10000, "java": 15000}
COMPILED_LANGUAGES = {"c", "cpp", "java"}


# --------------------------------------------------------------------------
# enqueue
# --------------------------------------------------------------------------
async def _existing_job(
    session: AsyncSession, station_id: uuid.UUID, request_key: str
) -> Job | None:
    return await session.scalar(
        select(Job).where(Job.station_id == station_id, Job.request_key == request_key)
    )


async def _active_job(session: AsyncSession, station_id: uuid.UUID) -> Job | None:
    return await session.scalar(
        select(Job).where(
            Job.station_id == station_id, Job.status.in_([JOB_QUEUED, JOB_RUNNING])
        )
    )


def _check_round_open(station: Station) -> None:
    if station.team.round_status != ROUND_OPEN:
        raise HTTPException(
            status_code=403,
            detail=f"round is {station.team.round_status}; Run/Submit require an open round",
        )


def _check_language(problem: Problem, language: str) -> None:
    if language not in (problem.languages or []):
        raise HTTPException(status_code=422, detail="language not enabled for this problem")


def _check_sizes(source: str, stdin: str = "") -> None:
    if len(source.encode()) > default_settings.max_source_bytes:
        raise HTTPException(status_code=422, detail="source exceeds maximum size")
    if len(stdin.encode()) > default_settings.max_input_bytes:
        raise HTTPException(status_code=422, detail="input exceeds maximum size")


async def enqueue_run(
    session: AsyncSession,
    station: Station,
    *,
    language: str,
    source: str | None,
    stdin: str,
    request_key: str,
) -> tuple[Job, bool]:
    """Returns (job, created). Existing request_key returns the old job."""
    existing = await _existing_job(session, station.id, request_key)
    if existing is not None:
        return existing, False
    _check_round_open(station)
    problem = await load_station_problem(station, session)
    _check_language(problem, language)
    effective = await effective_source(session, station, language, source)
    _check_sizes(effective, stdin)
    if await _active_job(session, station.id) is not None:
        raise HTTPException(status_code=409, detail="a job is already running for this station")
    job = Job(
        station_id=station.id,
        kind=KIND_RUN,
        status=JOB_QUEUED,
        request_key=request_key,
        language=language,
        source_snapshot=effective,
        custom_input=stdin,
    )
    session.add(job)
    await session.commit()
    await session.refresh(job)
    return job, True


async def enqueue_submit(
    session: AsyncSession,
    station: Station,
    *,
    language: str,
    source: str | None,
    request_key: str,
) -> tuple[Job, bool]:
    existing = await _existing_job(session, station.id, request_key)
    if existing is not None:
        return existing, False
    _check_round_open(station)
    problem = await load_station_problem(station, session)
    _check_language(problem, language)
    effective = await effective_source(session, station, language, source)
    _check_sizes(effective)
    if await _active_job(session, station.id) is not None:
        raise HTTPException(status_code=409, detail="a job is already running for this station")
    # 15-second cooldown since the station's previous submission (PRD §7.5).
    last = await session.scalar(
        select(Job.created_at)
        .where(Job.station_id == station.id, Job.kind == KIND_SUBMIT)
        .order_by(Job.created_at.desc())
    )
    if last is not None:
        elapsed = (utcnow() - as_utc(last)).total_seconds()
        remaining = default_settings.submit_cooldown_seconds - elapsed
        if remaining > 0:
            raise HTTPException(
                status_code=429,
                detail={
                    "message": "submission cooldown",
                    "retry_after_seconds": math.ceil(remaining),
                },
            )
    tests = problem.test_cases
    hidden_total = sum(1 for tc in tests if not tc.is_public)
    if hidden_total <= 0:
        raise HTTPException(
            status_code=422, detail="problem has no hidden tests; cannot be scored"
        )
    submission = Submission(
        station_id=station.id,
        language=language,
        source_snapshot=effective,
        status=JOB_QUEUED,
        hidden_total=hidden_total,
        public_total=sum(1 for tc in tests if tc.is_public),
        points_snapshot=problem.points,
    )
    session.add(submission)
    await session.flush()
    job = Job(
        station_id=station.id,
        kind=KIND_SUBMIT,
        status=JOB_QUEUED,
        request_key=request_key,
        language=language,
        source_snapshot=effective,
        submission_id=submission.id,
    )
    session.add(job)
    await session.commit()
    await session.refresh(job)
    await session.refresh(submission)
    return job, True


# --------------------------------------------------------------------------
#.serializers (station-safe: hidden inputs/outputs/actuals never included)
# --------------------------------------------------------------------------
def serialize_submission(submission: Submission, test_results: list[TestResult] | None = None) -> dict:
    data = {
        "id": str(submission.id),
        "language": submission.language,
        "status": submission.status,
        "verdict": submission.verdict,
        "hidden_passed": submission.hidden_passed,
        "hidden_total": submission.hidden_total,
        "public_passed": submission.public_passed,
        "public_total": submission.public_total,
        "points": submission.points_snapshot,
        "score": submission.score,
        "created_at": as_utc(submission.created_at).isoformat() if submission.created_at else None,
        "finished_at": as_utc(submission.finished_at).isoformat() if submission.finished_at else None,
    }
    if test_results is not None:
        data["test_results"] = [
            {
                "test_id": str(r.test_case_id),
                "position": r.position,
                "verdict": r.verdict,
                "time_ms": r.time_ms,
                "memory_bytes": r.memory_bytes,
            }
            for r in test_results
        ]
    return data


def serialize_job(job: Job, submission: Submission | None = None,
                  test_results: list[TestResult] | None = None) -> dict:
    data: dict = {
        "id": str(job.id),
        "kind": job.kind,
        "status": job.status,
        "language": job.language,
        "attempts": job.attempts,
        "created_at": as_utc(job.created_at).isoformat() if job.created_at else None,
        "finished_at": as_utc(job.finished_at).isoformat() if job.finished_at else None,
    }
    if submission is not None:
        data["submission"] = serialize_submission(submission, test_results)
    if job.kind == KIND_RUN:
        data["result"] = job.result
    if job.status == JOB_FAILED_INFRA:
        data["error"] = job.error or "judging unavailable; your code is saved — please resubmit later"
    return data


# --------------------------------------------------------------------------
# worker: claim + process
# --------------------------------------------------------------------------
async def claim_next_job(session_factory, lease_seconds: int) -> uuid.UUID | None:
    """Claim the oldest due job. Portable across Postgres/SQLite: fetch a
    small window and pick in Python (event scale is tiny)."""
    now = utcnow()
    async with session_factory() as session:
        res = await session.execute(
            select(Job)
            .where(Job.status.in_([JOB_QUEUED, JOB_RUNNING]))
            .order_by(Job.created_at)
            .limit(100)
        )
        for job in res.scalars().all():
            if job.status == JOB_QUEUED:
                if job.next_attempt_at is not None and as_utc(job.next_attempt_at) > now:
                    continue
            else:  # running: only reclaim if the lease expired (worker died)
                if job.claimed_at is None or (now - as_utc(job.claimed_at)).total_seconds() < lease_seconds:
                    continue
            job.status = JOB_RUNNING
            job.attempts += 1
            job.claimed_at = now
            job.next_attempt_at = None
            await session.commit()
            return job.id
    return None


def _runner_request(
    cfg: Settings, problem: Problem, language: str, source: str, stdin: str
) -> RunnerRequest:
    _, filename = LANGUAGE_META.get(language, (language, "main.txt"))
    compile_timeout = COMPILE_TIMEOUT_MS.get(language, 10000)
    return RunnerRequest(
        language=language,
        version=cfg.piston_version(language),
        filename=filename,
        source=source,
        stdin=stdin,
        run_timeout_ms=problem.time_limit_ms,
        run_cpu_time_ms=problem.time_limit_ms,
        compile_timeout_ms=compile_timeout,
        compile_cpu_time_ms=compile_timeout,
        run_memory_limit=problem.memory_limit_bytes,
        compile_memory_limit=(1024 * 1024 * 1024) if language in COMPILED_LANGUAGES else None,
    )


async def _heartbeat(session_factory, job_id: uuid.UUID) -> None:
    async with session_factory() as session:
        job = await session.get(Job, job_id)
        if job is not None:
            job.claimed_at = utcnow()
            await session.commit()


async def _mark_infra(session_factory, job_id: uuid.UUID, submission_id, error: str, cfg: Settings) -> None:
    now = utcnow()
    async with session_factory() as session:
        job = await session.get(Job, job_id)
        if job is None:
            return
        job.error = error[:500]
        if job.attempts >= cfg.job_max_attempts:
            job.status = JOB_FAILED_INFRA
            job.finished_at = now
            if submission_id is not None:
                sub = await session.get(Submission, submission_id)
                if sub is not None:
                    sub.status = JOB_FAILED_INFRA
        else:
            backoff = min(30, 2 ** max(1, job.attempts))
            job.status = JOB_QUEUED
            job.claimed_at = None
            job.next_attempt_at = now + timedelta(seconds=backoff)
            if submission_id is not None:
                sub = await session.get(Submission, submission_id)
                if sub is not None:
                    sub.status = JOB_QUEUED
        await session.commit()


async def process_job(session_factory, runner: BaseRunner, job_id: uuid.UUID,
                      cfg: Settings = default_settings) -> None:
    """Execute one claimed (or directly-queued) job end to end."""
    # ---- Phase A: load inputs, transition to running, reset results ----
    async with session_factory() as session:
        job = await session.get(Job, job_id)
        if job is None or job.status in (JOB_DONE, JOB_FAILED_INFRA):
            return
        was_queued = job.status == JOB_QUEUED
        if was_queued:
            job.status = JOB_RUNNING
            job.attempts += 1
        job.claimed_at = utcnow()
        job.next_attempt_at = None
        station = await session.get(Station, job.station_id)
        problem = await session.get(Problem, station.problem_id)
        kind, language = job.kind, job.language
        source, custom_input = job.source_snapshot, job.custom_input
        submission_id = job.submission_id
        tests_data = []
        if kind == KIND_SUBMIT:
            sub = await session.get(Submission, submission_id)
            sub.status = JOB_RUNNING
            # Re-judging from scratch each attempt keeps retries idempotent.
            await session.execute(
                delete(TestResult).where(TestResult.submission_id == submission_id)
            )
            res = await session.execute(
                select(TestCase).where(TestCase.problem_id == problem.id).order_by(TestCase.position)
            )
            tests_data = [
                {
                    "id": tc.id,
                    "position": tc.position,
                    "input": tc.input,
                    "expected_output": tc.expected_output,
                    "is_public": tc.is_public,
                    "comparison_mode": tc.comparison_mode,
                    "float_tolerance": tc.float_tolerance,
                }
                for tc in res.scalars().all()
            ]
        problem_snapshot = {
            "time_limit_ms": problem.time_limit_ms,
            "memory_limit_bytes": problem.memory_limit_bytes,
            "points": problem.points,
        }
        await session.commit()
    problem_like = Problem(
        time_limit_ms=problem_snapshot["time_limit_ms"],
        memory_limit_bytes=problem_snapshot["memory_limit_bytes"],
        points=problem_snapshot["points"],
    )

    # ---- Phase B: run (no DB session held) ----
    if kind == KIND_RUN:
        request = _runner_request(cfg, problem_like, language, source, custom_input)
        try:
            result = await runner.execute(request)
        except RunnerUnavailable as exc:
            await _mark_infra(session_factory, job_id, None, str(exc), cfg)
            return
        run = result.run
        payload = {
            "stdout": run.stdout,
            "stderr": run.stderr,
            "code": run.code,
            "signal": run.signal,
            "time_ms": run.time_ms,
            "memory_bytes": run.memory_bytes,
            "timed_out": result.timed_out,
            "memory_limited": result.memory_limited,
            "output_limited": result.output_limited,
            "compile": (
                {"code": result.compile.code, "stderr": result.compile.stderr}
                if result.compile is not None
                else None
            ),
        }
        async with session_factory() as session:
            job = await session.get(Job, job_id)
            job.status = JOB_DONE
            job.result = payload
            job.finished_at = utcnow()
            job.error = None
            await session.commit()
        return

    # submit
    results: list[dict] = []
    infra_error: str | None = None
    compile_failed = False
    for tc in tests_data:
        if compile_failed:
            results.append({**tc, "verdict": VERDICT_SKIPPED, "time_ms": None,
                            "memory_bytes": None, "actual_output": None, "detail": "skipped: compile error"})
            continue
        await _heartbeat(session_factory, job_id)
        request = _runner_request(cfg, problem_like, language, source, tc["input"])
        try:
            runner_result = await runner.execute(request)
        except RunnerUnavailable as exc:
            infra_error = str(exc)
            break
        verdict, actual, detail = map_test_verdict(
            runner_result,
            tc["expected_output"],
            tc["comparison_mode"],
            tc["float_tolerance"],
            request,
        )
        results.append({
            **tc,
            "verdict": verdict,
            "time_ms": runner_result.run.time_ms,
            "memory_bytes": runner_result.run.memory_bytes,
            "actual_output": actual,
            "detail": detail,
        })
        if verdict == VERDICT_COMPILE:
            compile_failed = True
    if infra_error is not None:
        await _mark_infra(session_factory, job_id, submission_id, infra_error, cfg)
        return

    # ---- Phase C: persist results + score ----
    async with session_factory() as session:
        sub = await session.get(Submission, submission_id)
        await session.execute(
            delete(TestResult).where(TestResult.submission_id == submission_id)
        )
        hidden_passed = public_passed = 0
        for r in results:
            session.add(TestResult(
                submission_id=submission_id,
                test_case_id=r["id"],
                position=r["position"],
                verdict=r["verdict"],
                time_ms=r["time_ms"],
                memory_bytes=r["memory_bytes"],
                # Never persist hidden-test actuals for display; keep audit
                # only for public tests (hidden actuals could leak inputs).
                actual_output=r["actual_output"] if r["is_public"] else None,
                detail=(r["detail"] or None) if (r["is_public"] or r["verdict"] == VERDICT_COMPILE) else None,
            ))
            if r["verdict"] == "Accepted":
                if r["is_public"]:
                    public_passed += 1
                else:
                    hidden_passed += 1
        sub.hidden_passed = hidden_passed
        sub.public_passed = public_passed
        sub.score = submission_score(sub.points_snapshot, hidden_passed, sub.hidden_total)
        sub.verdict = overall_verdict([r["verdict"] for r in results])
        sub.status = JOB_DONE
        sub.finished_at = utcnow()
        job = await session.get(Job, job_id)
        job.status = JOB_DONE
        job.finished_at = utcnow()
        job.error = None
        job.result = {"verdict": sub.verdict, "score": sub.score}
        await session.commit()
