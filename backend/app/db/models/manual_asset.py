"""Manually valued assets (gold, PPF, other non-provider holdings)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import ScaledDecimal
from app.portfolio_constants import DECIMAL_SCALE, MANUAL_ASSET_TYPES, SUPPORTED_CURRENCIES

if TYPE_CHECKING:
    pass


class ManualAsset(Base):
    """A user-defined asset valued from manual price history, never by a provider."""

    __tablename__ = "manual_assets"
    __table_args__ = (
        UniqueConstraint("symbol", name="uq_manual_assets_symbol"),
        CheckConstraint(
            "asset_type IN (" + ", ".join(f"'{value}'" for value in MANUAL_ASSET_TYPES) + ")",
            name="asset_type",
        ),
        CheckConstraint(
            "currency IN (" + ", ".join(f"'{value}'" for value in SUPPORTED_CURRENCIES) + ")",
            name="currency",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    asset_type: Mapped[str] = mapped_column(String(20), nullable=False, default="other")
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    unit: Mapped[str] = mapped_column(
        String(32), nullable=False, default="adet", server_default="adet"
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    valuations: Mapped[list[ManualAssetValuation]] = relationship(
        back_populates="manual_asset",
        passive_deletes=True,
        order_by="ManualAssetValuation.valuation_date.desc()",
    )


class ManualAssetValuation(Base):
    """Append-only manual unit-price observation (never overwritten)."""

    __tablename__ = "manual_asset_valuations"
    __table_args__ = (
        UniqueConstraint(
            "manual_asset_id",
            "valuation_date",
            name="uq_manual_asset_valuations_asset_date",
        ),
        CheckConstraint("unit_price > 0", name="unit_price_positive"),
        CheckConstraint("source = 'manual'", name="source_manual_only"),
        Index("ix_manual_asset_valuations_asset_date", "manual_asset_id", "valuation_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    manual_asset_id: Mapped[int] = mapped_column(
        ForeignKey("manual_assets.id", ondelete="RESTRICT"), nullable=False
    )
    valuation_date: Mapped[date] = mapped_column(Date, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(ScaledDecimal(DECIMAL_SCALE), nullable=False)
    source: Mapped[str] = mapped_column(
        String(32), nullable=False, default="manual", server_default="manual"
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )

    manual_asset: Mapped[ManualAsset] = relationship(back_populates="valuations")
