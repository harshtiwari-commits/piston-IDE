"""Background job worker: claims queued jobs and processes them with at
most N concurrent runner executions (PRD §11.3)."""

import asyncio
import logging

from app.core.config import settings
from app.judge.runner import get_runner
from app.services.jobs import claim_next_job, process_job

logger = logging.getLogger("coding-relay.worker")


async def run_worker(session_factory, stop_event: asyncio.Event | None = None) -> None:
    runner = get_runner(settings)
    semaphore = asyncio.Semaphore(settings.worker_concurrency)
    tasks: set[asyncio.Task] = set()
    logger.info(
        "worker started (mode=%s, concurrency N=%d)",
        settings.runner_mode,
        settings.worker_concurrency,
    )

    async def _run(job_id):
        async with semaphore:
            try:
                await process_job(session_factory, runner, job_id)
            except Exception:  # never let one job kill the worker loop
                logger.exception("job %s failed unexpectedly", job_id)

    while stop_event is None or not stop_event.is_set():
        tasks = {t for t in tasks if not t.done()}
        if len(tasks) >= settings.worker_concurrency:
            await asyncio.sleep(settings.worker_poll_interval_seconds)
            continue
        try:
            job_id = await claim_next_job(session_factory, settings.job_lease_seconds)
        except Exception:
            logger.exception("claim failed; retrying")
            await asyncio.sleep(1.0)
            continue
        if job_id is None:
            await asyncio.sleep(settings.worker_poll_interval_seconds)
            continue
        tasks.add(asyncio.create_task(_run(job_id)))
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    logger.info("worker stopped")
