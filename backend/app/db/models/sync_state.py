"""Per-instrument and timeframe synchronization state."""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.timeframes import TIMEFRAME_CHECK_SQL

if TYPE_CHECKING:
    from app.db.models.instrument import Instrument


class SyncState(Base):
    """Track the latest synchronization outcome for an instrument timeframe."""

    __tablename__ = "sync_states"
    __table_args__ = (
        CheckConstraint(TIMEFRAME_CHECK_SQL, name="timeframe"),
        CheckConstraint(
            "last_status IN ('success', 'failed', 'pending')",
            name="last_status",
        ),
    )

    instrument_id: Mapped[int] = mapped_column(
        ForeignKey("instruments.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    timeframe: Mapped[str] = mapped_column(String(10), primary_key=True)
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_bar_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_bar_timestamp: Mapped[str | None] = mapped_column(String(40), nullable=True)
    data_delay_note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="pending",
        server_default=text("'pending'"),
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    instrument: Mapped[Instrument] = relationship(back_populates="sync_states")
