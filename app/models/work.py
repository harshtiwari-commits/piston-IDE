"""Drafts, jobs, submissions, and per-test results (PRD §12).

Jobs are the durable queue: a job row is written BEFORE any execution so a
backend restart can resume it (PRD §11.2). Submissions are the scored
snapshots; test_results are the per-test audit trail.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, utcnow

JOB_QUEUED = "queued"
JOB_RUNNING = "running"
JOB_DONE = "done"
JOB_FAILED_INFRA = "failed_infra"

KIND_RUN = "run"
KIND_SUBMIT = "submit"

VERDICT_ACCEPTED = "Accepted"
VERDICT_WRONG = "Wrong Answer"
VERDICT_COMPILE = "Compile Error"
VERDICT_RUNTIME = "Runtime Error"
VERDICT_TLE = "Time Limit Exceeded"
VERDICT_RESOURCE = "Resource Limit Exceeded"
VERDICT_SKIPPED = "Skipped"


class Draft(Base):
    __tablename__ = "drafts"
    __table_args__ = (
        UniqueConstraint("station_id", "language", name="uq_draft_per_language"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    station_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("stations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    language: Mapped[str] = mapped_column(String(32), nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint(
            "station_id", "request_key", name="uq_job_request_key_per_station"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    station_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("stations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # run / submit
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=JOB_QUEUED)
    request_key: Mapped[str] = mapped_column(String(128), nullable=False)
    language: Mapped[str] = mapped_column(String(32), nullable=False)
    # Run jobs: source + custom input live here (runs have no submission row).
    source_snapshot: Mapped[str] = mapped_column(Text, nullable=False, default="")
    custom_input: Mapped[str] = mapped_column(Text, nullable=False, default="")
    submission_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("submissions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    claimed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Submission(Base):
    __tablename__ = "submissions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    station_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("stations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    language: Mapped[str] = mapped_column(String(32), nullable=False)
    source_snapshot: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=JOB_QUEUED
    )  # mirrors its job: queued / running / done / failed_infra
    verdict: Mapped[str | None] = mapped_column(String(64), nullable=True)
    hidden_passed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    hidden_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    public_passed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    public_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Score snapshot at judging time (points/hidden denominators frozen).
    points_snapshot: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    test_results: Mapped[list["TestResult"]] = relationship(
        back_populates="submission",
        cascade="all, delete-orphan", lazy="selectin",
        order_by="TestResult.position",
    )


class TestResult(Base):
    __tablename__ = "test_results"
    __table_args__ = (
        UniqueConstraint("submission_id", "test_case_id", name="uq_result_per_test"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    submission_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("submissions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    test_case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("test_cases.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    verdict: Mapped[str] = mapped_column(String(64), nullable=False)
    time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    memory_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actual_output: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)

    submission: Mapped["Submission"] = relationship(back_populates="test_results", lazy="selectin")
