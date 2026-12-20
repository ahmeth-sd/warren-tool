"""Stored current/historical FX rates (never used to rewrite trade-time rates)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import ScaledDecimal
from app.portfolio_constants import FX_SCALE, SUPPORTED_CURRENCIES


class FxRate(Base):
    """Quote currency per 1 unit of base currency for one observation date."""

    __tablename__ = "fx_rates"
    __table_args__ = (
        UniqueConstraint(
            "base_currency",
            "quote_currency",
            "as_of_date",
            name="uq_fx_rates_pair_date",
        ),
        CheckConstraint(
            "base_currency IN (" + ", ".join(f"'{value}'" for value in SUPPORTED_CURRENCIES) + ")",
            name="base_currency",
        ),
        CheckConstraint(
            "quote_currency IN (" + ", ".join(f"'{value}'" for value in SUPPORTED_CURRENCIES) + ")",
            name="quote_currency",
        ),
        CheckConstraint("base_currency != quote_currency", name="distinct_currencies"),
        CheckConstraint("rate > 0", name="rate_positive"),
        Index("ix_fx_rates_pair_date", "base_currency", "quote_currency", "as_of_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    base_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    quote_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    rate: Mapped[Decimal] = mapped_column(ScaledDecimal(FX_SCALE), nullable=False)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
