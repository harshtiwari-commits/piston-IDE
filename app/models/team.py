"""Teams and stations (PRD §12).

A team has exactly 3 stations; each station has one fixed problem and its
own sign-in code. The station — not the participant — owns the code.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, utcnow

ROUND_SCHEDULED = "scheduled"
ROUND_OPEN = "open"
ROUND_PAUSED = "paused"
ROUND_CLOSED = "closed"


class Team(Base):
    __tablename__ = "teams"
    __table_args__ = (
        UniqueConstraint("event_id", "team_code", name="uq_team_code_per_event"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True
    )
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("batches.id", ondelete="CASCADE"), nullable=True, index=True
    )
    team_code: Mapped[str] = mapped_column(String(64), nullable=False)  # TEAM-01
    name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    round_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=ROUND_SCHEDULED
    )
    round_opened_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    round_closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    batch: Mapped["Batch | None"] = relationship(back_populates="teams", lazy="selectin")
    stations: Mapped[list["Station"]] = relationship(
        back_populates="team", cascade="all, delete-orphan", order_by="Station.number", lazy="selectin"
    )


class Station(Base):
    __tablename__ = "stations"
    __table_args__ = (
        UniqueConstraint("team_id", "number", name="uq_station_number_per_team"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    team_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True
    )
    number: Mapped[int] = mapped_column(Integer, nullable=False)  # 1..3
    problem_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("problems.id"), nullable=False, index=True
    )
    # Only hashes are stored; the plaintext code is shown once.
    # code_hash: salted PBKDF2 for verification.
    # code_lookup: fast SHA-256 for indexed lookup at login.
    code_hash: Mapped[str] = mapped_column(Text, nullable=False)
    code_lookup: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", index=True
    )
    # Bumping this revokes outstanding tokens (changeover sign-out, PRD §3.3).
    session_epoch: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    team: Mapped["Team"] = relationship(back_populates="stations", lazy="selectin")
    problem: Mapped["Problem"] = relationship(lazy="selectin")
