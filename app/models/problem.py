"""Problems, starter code, and test cases (PRD §4, §12)."""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, utcnow

LANGUAGES = ("c", "cpp", "python", "java", "javascript")
PROBLEM_PROGRAMMING = "programming"
PROBLEM_DEBUGGING = "debugging"

COMPARE_EXACT = "exact"
COMPARE_IGNORE_WS = "ignore_extra_whitespace"
COMPARE_FLOAT = "float_tolerance"
COMPARE_MODES = (COMPARE_EXACT, COMPARE_IGNORE_WS, COMPARE_FLOAT)

DEFAULT_FLOAT_TOLERANCE = 1e-6


class Problem(Base):
    __tablename__ = "problems"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    type: Mapped[str] = mapped_column(
        String(32), nullable=False, default=PROBLEM_PROGRAMMING
    )
    points: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    # Subset of LANGUAGES the participant may use on this problem.
    languages: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    time_limit_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=2000)
    memory_limit_bytes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=256 * 1024 * 1024
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    starter_code: Mapped[list["StarterCode"]] = relationship(
        back_populates="problem", cascade="all, delete-orphan", lazy="selectin"
    )
    test_cases: Mapped[list["TestCase"]] = relationship(
        back_populates="problem",
        cascade="all, delete-orphan", lazy="selectin",
        order_by="TestCase.position",
    )


class StarterCode(Base):
    __tablename__ = "starter_code"
    __table_args__ = (
        UniqueConstraint("problem_id", "language", name="uq_starter_per_language"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    problem_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("problems.id", ondelete="CASCADE"), nullable=False, index=True
    )
    language: Mapped[str] = mapped_column(String(32), nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="")

    problem: Mapped["Problem"] = relationship(back_populates="starter_code", lazy="selectin")


class TestCase(Base):
    __tablename__ = "test_cases"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    problem_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("problems.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input: Mapped[str] = mapped_column(Text, nullable=False, default="")
    expected_output: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    comparison_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default=COMPARE_EXACT
    )
    float_tolerance: Mapped[float | None] = mapped_column(Float, nullable=True)

    problem: Mapped["Problem"] = relationship(back_populates="test_cases", lazy="selectin")
