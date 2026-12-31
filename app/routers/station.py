"""Station API (PRD §5): sign-in, payload, drafts, run/submit, polling,
history. The station identity always comes from the token."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.database import get_session
from app.deps import require_station
from app.models.team import Station
from app.models.work import Job, Submission, TestResult
from app.schemas import DraftPutRequest, RunRequest, StationLoginRequest, SubmitRequest
from app.services import jobs as job_svc
from app.services import station as station_svc

router = APIRouter(prefix="/api", tags=["station"])


@router.post("/session")
async def station_login(body: StationLoginRequest, request: Request,
                        session: AsyncSession = Depends(get_session)):
    key = f"station:{request.client.host if request.client else '?'}"
    if security.login_limiter.blocked(key):
        raise HTTPException(status_code=429, detail="Too many login attempts")
    station = await station_svc.authenticate_station(session, body.station_code.strip())
    if station is None:
        security.login_limiter.record_failure(key)
        raise HTTPException(status_code=401, detail="Invalid station code")
    token = security.make_station_token(station.id, station.session_epoch)
    team = station.team
    return {
        "token": token,
        "station_id": str(station.id),
        "station_label": f"{team.team_code} / STATION-{station.number:02d}",
        "team_code": team.team_code,
        "round_status": team.round_status,
    }


@router.get("/station")
async def get_station_payload(station: Station = Depends(require_station),
                              session: AsyncSession = Depends(get_session)):
    return await station_svc.station_payload(session, station)


@router.put("/drafts/{language}")
async def put_draft(language: str, body: DraftPutRequest,
                    station: Station = Depends(require_station),
                    session: AsyncSession = Depends(get_session)):
    draft = await station_svc.save_draft(
        session, station, language, body.source, body.revision
    )
    return {
        "language": draft.language,
        "revision": draft.revision,
        "updated_at": draft.updated_at.isoformat() if draft.updated_at else None,
    }


@router.post("/run")
async def run_code(body: RunRequest, station: Station = Depends(require_station),
                   session: AsyncSession = Depends(get_session)):
    job, created = await job_svc.enqueue_run(
        session, station,
        language=body.language, source=body.source,
        stdin=body.stdin, request_key=body.request_key,
    )
    payload = job_svc.serialize_job(job)
    return JSONResponse(status_code=201 if created else 200, content=payload)


@router.post("/submit")
async def submit_code(body: SubmitRequest, station: Station = Depends(require_station),
                      session: AsyncSession = Depends(get_session)):
    job, created = await job_svc.enqueue_submit(
        session, station,
        language=body.language, source=body.source,
        request_key=body.request_key,
    )
    submission = await session.get(Submission, job.submission_id)
    test_results = []
    if submission is not None and submission.status == "done":
        res = await session.execute(
            select(TestResult)
            .where(TestResult.submission_id == submission.id)
            .order_by(TestResult.position)
        )
        test_results = list(res.scalars().all())
    payload = job_svc.serialize_job(job, submission, test_results)
    return JSONResponse(status_code=201 if created else 200, content=payload)


@router.get("/jobs/{job_id}")
async def poll_job(job_id: uuid.UUID, station: Station = Depends(require_station),
                   session: AsyncSession = Depends(get_session)):
    job = await session.get(Job, job_id)
    if job is None or job.station_id != station.id:
        raise HTTPException(status_code=404, detail="job not found")
    submission = None
    test_results = []
    if job.submission_id is not None:
        submission = await session.get(Submission, job.submission_id)
        if submission is not None:
            res = await session.execute(
                select(TestResult)
                .where(TestResult.submission_id == submission.id)
                .order_by(TestResult.position)
            )
            test_results = list(res.scalars().all())
    return job_svc.serialize_job(job, submission, test_results)


@router.get("/submissions")
async def submission_history(station: Station = Depends(require_station),
                             session: AsyncSession = Depends(get_session)):
    res = await session.execute(
        select(Submission)
        .where(Submission.station_id == station.id)
        .order_by(Submission.created_at.desc())
    )
    return [job_svc.serialize_submission(s) for s in res.scalars().all()]
