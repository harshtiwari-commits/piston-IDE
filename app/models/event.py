"""Events and batches (PRD §12). Teams play in batches of 2 (6 stations);
batches run back-to-back with per-batch question sets."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, utcnow

BATCH_SCHEDULED = "scheduled"
BATCH_ACTIVE = "active"
BATCH_CLOSED = "closed"


class Event(Base):
    __tablename__ = "events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="setup")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    batches: Mapped[list["Batch"]] = relationship(
        back_populates="event", cascade="all, delete-orphan", order_by="Batch.number"
    )


class Batch(Base):
    __tablename__ = "batches"
    __table_args__ = (UniqueConstraint("event_id", "number", name="uq_batch_number"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True
    )
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    label: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=BATCH_SCHEDULED
    )  # scheduled / active / closed
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    event: Mapped["Event"] = relationship(back_populates="batches")
    teams: Mapped[list["Team"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan"
    )
