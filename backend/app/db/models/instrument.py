"""Canonical instrument model."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    String,
    UniqueConstraint,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.db.models.ai_report import AIReport
    from app.db.models.ohlcv_bar import OHLCVBar
    from app.db.models.provider_mapping import InstrumentProviderMapping
    from app.db.models.sync_state import SyncState
    from app.db.models.watchlist import WatchlistItem


class Instrument(Base):
    """Canonical, exchange-specific instrument identity."""

    __tablename__ = "instruments"
    __table_args__ = (
        UniqueConstraint("symbol", "exchange", "currency"),
        CheckConstraint("asset_type IN ('equity', 'etf', 'crypto')", name="asset_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    exchange: Mapped[str] = mapped_column(String(32), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    asset_type: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )

    provider_mappings: Mapped[list[InstrumentProviderMapping]] = relationship(
        back_populates="instrument",
        passive_deletes=True,
    )
    watchlist_item: Mapped[WatchlistItem | None] = relationship(
        back_populates="instrument",
        uselist=False,
        passive_deletes=True,
    )
    ohlcv_bars: Mapped[list[OHLCVBar]] = relationship(
        back_populates="instrument",
        passive_deletes=True,
    )
    sync_states: Mapped[list[SyncState]] = relationship(
        back_populates="instrument",
        passive_deletes=True,
    )
    ai_reports: Mapped[list[AIReport]] = relationship(
        back_populates="instrument",
        passive_deletes=True,
    )
