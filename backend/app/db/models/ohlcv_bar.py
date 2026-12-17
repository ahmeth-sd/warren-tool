"""Normalized provider-native OHLCV bars (daily, weekly, and intraday)."""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.timeframes import TIMEFRAME_CHECK_SQL

if TYPE_CHECKING:
    from app.db.models.instrument import Instrument


class OHLCVBar(Base):
    """A normalized OHLCV bar keyed by instrument, timeframe, and bar timestamp.

    ``bar_timestamp`` is the storage identity: ``YYYY-MM-DD`` for calendar bars
    (preserving existing 1d/1wk keys) or the provider-local timezone-aware ISO
    timestamp for intraday bars.  ``bar_date`` is always the local date part.
    """

    __tablename__ = "ohlcv_bars"
    __table_args__ = (
        CheckConstraint(TIMEFRAME_CHECK_SQL, name="timeframe"),
        CheckConstraint(
            "open > 0 AND high > 0 AND low > 0 AND close > 0",
            name="prices_positive",
        ),
        CheckConstraint("volume >= 0", name="volume_non_negative"),
        CheckConstraint("high >= open AND high >= close", name="high_bounds"),
        CheckConstraint("low <= open AND low <= close", name="low_bounds"),
        CheckConstraint("high >= low", name="high_low_order"),
    )

    instrument_id: Mapped[int] = mapped_column(
        ForeignKey("instruments.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    timeframe: Mapped[str] = mapped_column(String(10), primary_key=True)
    bar_timestamp: Mapped[str] = mapped_column(String(40), primary_key=True)
    bar_date: Mapped[date] = mapped_column(Date, nullable=False)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    adj_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_provider: Mapped[str] = mapped_column(String(50), nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    instrument: Mapped[Instrument] = relationship(back_populates="ohlcv_bars")
