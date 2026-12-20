"""Portfolio accounts and the transaction ledger."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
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
from app.portfolio_constants import (
    ACCOUNT_TYPES,
    DECIMAL_SCALE,
    FX_SCALE,
    SUPPORTED_CURRENCIES,
    TRANSACTION_TYPES,
)

if TYPE_CHECKING:
    from app.db.models.instrument import Instrument
    from app.db.models.manual_asset import ManualAsset


def _sql_in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


class PortfolioAccount(Base):
    """A cash/brokerage account whose currency defines its cash balance."""

    __tablename__ = "portfolio_accounts"
    __table_args__ = (
        UniqueConstraint("name", name="uq_portfolio_accounts_name"),
        CheckConstraint(_sql_in("currency", SUPPORTED_CURRENCIES), name="currency"),
        CheckConstraint(_sql_in("account_type", ACCOUNT_TYPES), name="account_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    broker: Mapped[str | None] = mapped_column(String(120), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    account_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="manual", server_default="manual"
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


class PortfolioTransaction(Base):
    """One immutable-rate ledger entry; positions are always recomputed from it."""

    __tablename__ = "portfolio_transactions"
    __table_args__ = (
        CheckConstraint(_sql_in("transaction_type", TRANSACTION_TYPES), name="transaction_type"),
        CheckConstraint(_sql_in("currency", SUPPORTED_CURRENCIES), name="currency"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price > 0", name="unit_price_positive"),
        CheckConstraint("fee >= 0", name="fee_non_negative"),
        CheckConstraint("fx_rate > 0", name="fx_rate_positive"),
        CheckConstraint(
            "NOT (instrument_id IS NOT NULL AND manual_asset_id IS NOT NULL)",
            name="single_asset_reference",
        ),
        CheckConstraint(
            "transaction_type NOT IN ('BUY', 'SELL') "
            "OR instrument_id IS NOT NULL OR manual_asset_id IS NOT NULL",
            name="asset_required_for_trade",
        ),
        CheckConstraint(
            "transaction_type IN ('BUY', 'SELL', 'DIVIDEND') "
            "OR (instrument_id IS NULL AND manual_asset_id IS NULL)",
            name="asset_only_for_asset_types",
        ),
        CheckConstraint(
            "fee = 0 OR transaction_type IN ('BUY', 'SELL', 'DIVIDEND')",
            name="fee_only_for_asset_types",
        ),
        CheckConstraint(
            "(transaction_type = 'TRANSFER' AND transfer_account_id IS NOT NULL) "
            "OR (transaction_type != 'TRANSFER' AND transfer_account_id IS NULL)",
            name="transfer_account_consistency",
        ),
        CheckConstraint(
            "transfer_account_id IS NULL OR transfer_account_id != account_id",
            name="transfer_distinct_accounts",
        ),
        Index("ix_portfolio_transactions_fingerprint", "fingerprint"),
        Index("ix_portfolio_transactions_account_executed", "account_id", "executed_at"),
        Index("ix_portfolio_transactions_executed_id", "executed_at", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("portfolio_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    transaction_type: Mapped[str] = mapped_column(String(20), nullable=False)
    executed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    quantity: Mapped[Decimal] = mapped_column(ScaledDecimal(DECIMAL_SCALE), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(ScaledDecimal(DECIMAL_SCALE), nullable=False)
    fee: Mapped[Decimal] = mapped_column(
        ScaledDecimal(DECIMAL_SCALE), nullable=False, default=Decimal("0"), server_default="0"
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    fx_rate: Mapped[Decimal] = mapped_column(
        ScaledDecimal(FX_SCALE), nullable=False, default=Decimal("1"), server_default="1"
    )
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id", ondelete="RESTRICT"), nullable=True
    )
    manual_asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("manual_assets.id", ondelete="RESTRICT"), nullable=True
    )
    transfer_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("portfolio_accounts.id", ondelete="RESTRICT"), nullable=True
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    account: Mapped[PortfolioAccount] = relationship(
        foreign_keys=[account_id],
    )
    transfer_account: Mapped[PortfolioAccount | None] = relationship(
        foreign_keys=[transfer_account_id],
    )
    instrument: Mapped[Instrument | None] = relationship()
    manual_asset: Mapped[ManualAsset | None] = relationship()
