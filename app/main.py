"""Coding Relay backend — FastAPI application factory.

Implements the final PRD backend scope: station API, organiser API,
DB-backed job queue + worker, Piston/fake runner interface, scoring.
The station frontend (Vercel) and admin dashboard UI are separate
frontends talking to these APIs; the runner PC deployment lives in
``runner/``.
"""

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.core.database import SessionLocal, init_db
from app.routers import admin, station
from app.worker import run_worker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("coding-relay")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.runner_mode == "piston" and (
        not settings.piston_base_url or not settings.piston_secret
    ):
        raise RuntimeError(
            "RUNNER_MODE=piston requires PISTON_BASE_URL and PISTON_SECRET"
        )
    if not settings.admin_password:
        logger.warning("ADMIN_PASSWORD is not set — admin login will fail")
    if settings.auth_secret == "dev-only-change-me-in-production":
        logger.warning("AUTH_SECRET is the dev default — set a long random value in production")
    await init_db()
    worker_task: asyncio.Task | None = None
    stop_event = asyncio.Event()
    app.state.worker_stop = stop_event
    if settings.worker_enabled:
        worker_task = asyncio.create_task(run_worker(SessionLocal, stop_event))
        logger.info("job worker started (N=%d)", settings.worker_concurrency)
    try:
        yield
    finally:
        stop_event.set()
        if worker_task is not None:
            await worker_task


def create_app() -> FastAPI:
    app = FastAPI(title="Coding Relay backend", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/healthz")
    async def healthz():
        return {"status": "ok", "runner_mode": settings.runner_mode}

    app.include_router(station.router)
    app.include_router(admin.router)
    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=settings.port)
