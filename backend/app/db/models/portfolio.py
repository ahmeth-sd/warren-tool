"""Portfolio accounts and the transaction ledger."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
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
    REWARD_VALUATION_METHODS,
    SMALL_ASSET_VALUATION_METHODS,
    SUPPORTED_CURRENCIES,
    TRANSACTION_TYPES,
)

if TYPE_CHECKING:
    from app.db.models.instrument import Instrument
    from app.db.models.manual_asset import ManualAsset


def _sql_in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


_TRANSACTION_TYPE_SQL = _sql_in("transaction_type", TRANSACTION_TYPES)
_ACCOUNT_ASSET_TYPES_SQL = (
    "('BUY', 'SELL', 'DIVIDEND', 'OPENING_BALANCE', 'SWAP', 'SMALL_ASSET_EXCHANGE', 'REWARD', "
    "'ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT', "
    "'EXTERNAL_TRANSFER_IN', 'EXTERNAL_TRANSFER_OUT', "
    "'TOKEN_MIGRATION_IN', 'TOKEN_MIGRATION_OUT')"
)
_ASSET_REQUIRED_TYPES_SQL = (
    "('BUY', 'SELL', 'OPENING_BALANCE', 'SWAP', 'SMALL_ASSET_EXCHANGE', 'REWARD', "
    "'ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT', "
    "'EXTERNAL_TRANSFER_IN', 'EXTERNAL_TRANSFER_OUT', "
    "'TOKEN_MIGRATION_IN', 'TOKEN_MIGRATION_OUT')"
)
_REWARD_METHODS_SQL = "(" + ", ".join(f"'{value}'" for value in REWARD_VALUATION_METHODS) + ")"
_SMALL_ASSET_METHODS_SQL = (
    "(" + ", ".join(f"'{value}'" for value in SMALL_ASSET_VALUATION_METHODS) + ")"
)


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
        CheckConstraint(_TRANSACTION_TYPE_SQL, name="transaction_type"),
        CheckConstraint(_sql_in("currency", SUPPORTED_CURRENCIES), name="currency"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint(
            "unit_price > 0 OR transaction_type IN ('OPENING_BALANCE', 'REWARD')",
            name="unit_price_positive",
        ),
        CheckConstraint("fee >= 0", name="fee_non_negative"),
        CheckConstraint("fx_rate > 0", name="fx_rate_positive"),
        CheckConstraint(
            "NOT (instrument_id IS NOT NULL AND manual_asset_id IS NOT NULL)",
            name="single_asset_reference",
        ),
        CheckConstraint(
            f"transaction_type NOT IN {_ASSET_REQUIRED_TYPES_SQL} "
            "OR instrument_id IS NOT NULL OR manual_asset_id IS NOT NULL",
            name="asset_required_for_trade",
        ),
        CheckConstraint(
            f"transaction_type IN {_ACCOUNT_ASSET_TYPES_SQL} "
            "OR (instrument_id IS NULL AND manual_asset_id IS NULL)",
            name="asset_only_for_asset_types",
        ),
        CheckConstraint(
            "fee = 0 OR transaction_type IN ('BUY', 'SELL', 'SWAP', 'DIVIDEND')",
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
        CheckConstraint(
            "NOT (secondary_instrument_id IS NOT NULL AND secondary_manual_asset_id IS NOT NULL)",
            name="secondary_single_reference",
        ),
        CheckConstraint(
            "((secondary_instrument_id IS NOT NULL OR secondary_manual_asset_id IS NOT NULL) "
            "AND secondary_quantity IS NOT NULL AND secondary_quantity > 0) "
            "OR ((secondary_instrument_id IS NULL AND secondary_manual_asset_id IS NULL) "
            "AND secondary_quantity IS NULL)",
            name="secondary_asset_consistency",
        ),
        CheckConstraint(
            "transaction_type IN ('BUY', 'SELL', 'SWAP', 'SMALL_ASSET_EXCHANGE') "
            "OR (secondary_instrument_id IS NULL AND secondary_manual_asset_id IS NULL "
            "AND secondary_quantity IS NULL)",
            name="secondary_only_for_dual_asset_types",
        ),
        CheckConstraint(
            "transaction_type != 'SWAP' "
            "OR secondary_instrument_id IS NOT NULL OR secondary_manual_asset_id IS NOT NULL",
            name="swap_requires_secondary_asset",
        ),
        CheckConstraint(
            "transaction_type != 'SMALL_ASSET_EXCHANGE' "
            "OR secondary_instrument_id IS NOT NULL OR secondary_manual_asset_id IS NOT NULL",
            name="small_asset_exchange_requires_secondary_asset",
        ),
        CheckConstraint(
            "transaction_type != 'SMALL_ASSET_EXCHANGE' OR unit_price = 100000000",
            name="small_asset_exchange_unit_price_one",
        ),
        CheckConstraint(
            "NOT (secondary_instrument_id IS NOT NULL "
            "AND secondary_instrument_id = instrument_id) "
            "AND NOT (secondary_manual_asset_id IS NOT NULL "
            "AND secondary_manual_asset_id = manual_asset_id)",
            name="secondary_distinct_from_primary",
        ),
        CheckConstraint(
            "NOT (fee_instrument_id IS NOT NULL AND fee_manual_asset_id IS NOT NULL)",
            name="fee_asset_single_reference",
        ),
        CheckConstraint(
            "((fee_instrument_id IS NOT NULL OR fee_manual_asset_id IS NOT NULL) "
            "AND fee_quantity IS NOT NULL AND fee_quantity > 0 AND fee = 0) "
            "OR ((fee_instrument_id IS NULL AND fee_manual_asset_id IS NULL) "
            "AND fee_quantity IS NULL)",
            name="fee_asset_consistency",
        ),
        CheckConstraint(
            "transaction_type IN ('BUY', 'SELL', 'SWAP') OR (fee_instrument_id IS NULL "
            "AND fee_manual_asset_id IS NULL AND fee_quantity IS NULL)",
            name="fee_asset_only_for_trade_types",
        ),
        CheckConstraint(
            "NOT (fee_instrument_id IS NOT NULL AND (fee_instrument_id = instrument_id "
            "OR fee_instrument_id = secondary_instrument_id)) "
            "AND NOT (fee_manual_asset_id IS NOT NULL AND (fee_manual_asset_id = manual_asset_id "
            "OR fee_manual_asset_id = secondary_manual_asset_id))",
            name="fee_asset_distinct_from_trade_assets",
        ),
        CheckConstraint(
            "total_value IS NULL OR total_value >= 0",
            name="total_value_non_negative",
        ),
        CheckConstraint(
            "total_value IS NULL OR transaction_type IN "
            "('OPENING_BALANCE', 'REWARD', 'EXTERNAL_TRANSFER_IN', 'SMALL_ASSET_EXCHANGE')",
            name="total_value_only_for_valuation_types",
        ),
        CheckConstraint(
            "transaction_type != 'REWARD' OR total_value IS NOT NULL",
            name="total_value_required_for_valuation_types",
        ),
        CheckConstraint(
            f"(transaction_type = 'REWARD' AND valuation_method IN {_REWARD_METHODS_SQL}) "
            "OR (transaction_type = 'OPENING_BALANCE' "
            "AND (valuation_method IS NULL OR valuation_method = 'cost_basis')) "
            "OR (transaction_type = 'EXTERNAL_TRANSFER_IN' "
            "AND (valuation_method IS NULL OR valuation_method = 'cost_basis')) "
            f"OR (transaction_type = 'SMALL_ASSET_EXCHANGE' "
            f"AND (valuation_method IS NULL OR valuation_method IN {_SMALL_ASSET_METHODS_SQL})) "
            "OR (transaction_type NOT IN "
            "('OPENING_BALANCE', 'REWARD', 'EXTERNAL_TRANSFER_IN', 'SMALL_ASSET_EXCHANGE') "
            "AND valuation_method IS NULL)",
            name="valuation_method_consistency",
        ),
        CheckConstraint(
            "transaction_type != 'SMALL_ASSET_EXCHANGE' "
            "OR (total_value IS NULL AND valuation_method IS NULL) "
            "OR (total_value IS NOT NULL AND total_value > 0 "
            "AND COALESCE(valuation_method, '') IN ('verified_price', 'manual_value'))",
            name="small_asset_exchange_valuation_consistency",
        ),
        CheckConstraint(
            "transaction_type != 'OPENING_BALANCE' "
            "OR total_value IS NOT NULL OR valuation_method IS NULL",
            name="opening_unknown_cost_no_valuation",
        ),
        CheckConstraint(
            "transaction_type != 'EXTERNAL_TRANSFER_IN' "
            "OR (total_value IS NULL AND valuation_method IS NULL) "
            "OR (total_value IS NOT NULL AND COALESCE(valuation_method, '') = 'cost_basis')",
            name="external_transfer_in_valuation_consistency",
        ),
        CheckConstraint(
            "transaction_type != 'REWARD' "
            "OR (valuation_method = 'zero_cost' AND total_value = 0) "
            "OR (valuation_method IN ('verified_price', 'manual_value') AND total_value > 0)",
            name="reward_valuation_amount_consistency",
        ),
        CheckConstraint(
            "(transaction_type IN "
            "('ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT', "
            "'TOKEN_MIGRATION_IN', 'TOKEN_MIGRATION_OUT') "
            "AND transfer_group_id IS NOT NULL) "
            "OR (transaction_type NOT IN "
            "('ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT', "
            "'TOKEN_MIGRATION_IN', 'TOKEN_MIGRATION_OUT') "
            "AND transfer_group_id IS NULL)",
            name="transfer_group_consistency",
        ),
        Index("ix_portfolio_transactions_fingerprint", "fingerprint"),
        Index("ix_portfolio_transactions_account_executed", "account_id", "executed_at"),
        Index("ix_portfolio_transactions_executed_id", "executed_at", "id"),
        Index("ix_portfolio_transactions_transfer_group", "transfer_group_id"),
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
    secondary_instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id", ondelete="RESTRICT"), nullable=True
    )
    secondary_manual_asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("manual_assets.id", ondelete="RESTRICT"), nullable=True
    )
    secondary_quantity: Mapped[Decimal | None] = mapped_column(
        ScaledDecimal(DECIMAL_SCALE), nullable=True
    )
    fee_instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id", ondelete="RESTRICT"), nullable=True
    )
    fee_manual_asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("manual_assets.id", ondelete="RESTRICT"), nullable=True
    )
    fee_quantity: Mapped[Decimal | None] = mapped_column(
        ScaledDecimal(DECIMAL_SCALE), nullable=True
    )
    total_value: Mapped[Decimal | None] = mapped_column(ScaledDecimal(DECIMAL_SCALE), nullable=True)
    valuation_method: Mapped[str | None] = mapped_column(String(20), nullable=True)
    settlement_conversion_method: Mapped[str | None] = mapped_column(String(32), nullable=True)
    fee_audit_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    transfer_group_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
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
    instrument: Mapped[Instrument | None] = relationship(foreign_keys=[instrument_id])
    manual_asset: Mapped[ManualAsset | None] = relationship(foreign_keys=[manual_asset_id])
    secondary_instrument: Mapped[Instrument | None] = relationship(
        foreign_keys=[secondary_instrument_id]
    )
    secondary_manual_asset: Mapped[ManualAsset | None] = relationship(
        foreign_keys=[secondary_manual_asset_id]
    )
    fee_instrument: Mapped[Instrument | None] = relationship(foreign_keys=[fee_instrument_id])
    fee_manual_asset: Mapped[ManualAsset | None] = relationship(foreign_keys=[fee_manual_asset_id])


class ImportBatch(Base):
    """Audit record for one broker import attempt; never stores raw CSV/user ids."""

    __tablename__ = "import_batches"
    __table_args__ = (
        CheckConstraint("broker IN ('IBKR', 'BINANCE')", name="broker"),
        CheckConstraint("status IN ('previewed', 'committed', 'partial', 'failed')", name="status"),
        CheckConstraint("length(file_hash) = 64", name="file_hash_length"),
        CheckConstraint("total_rows >= 0", name="total_rows_non_negative"),
        CheckConstraint("created_count >= 0", name="created_count_non_negative"),
        CheckConstraint("skipped_count >= 0", name="skipped_count_non_negative"),
        CheckConstraint("error_count >= 0", name="error_count_non_negative"),
        CheckConstraint("pending_count >= 0", name="pending_count_non_negative"),
        Index("ix_import_batches_file_hash", "file_hash"),
        Index("ix_import_batches_broker_created", "broker", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    broker: Mapped[str] = mapped_column(String(32), nullable=False)
    format_type: Mapped[str] = mapped_column(String(32), nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    file_size: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    total_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    skipped_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    pending_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    summary_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    source_rows: Mapped[list[ImportSourceRow]] = relationship(
        back_populates="batch", cascade="save-update, merge"
    )
    candidate_matches: Mapped[list[ImportCandidateMatch]] = relationship(
        back_populates="batch", cascade="save-update, merge"
    )


class ImportSourceRow(Base):
    """One preserved, privacy-redacted source row linked to its batch/transaction."""

    __tablename__ = "import_source_rows"
    __table_args__ = (
        CheckConstraint("source_index >= 0", name="source_index_non_negative"),
        CheckConstraint(
            "action IN ('imported', 'already_imported', 'pending', 'skipped', 'error', "
            "'unsupported')",
            name="action",
        ),
        UniqueConstraint("batch_id", "source_index", name="uq_import_source_rows_batch_index"),
        Index("ix_import_source_rows_batch_index", "batch_id", "source_index"),
        Index("ix_import_source_rows_transaction_id", "transaction_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(
        ForeignKey("import_batches.id", ondelete="RESTRICT"), nullable=False
    )
    source_index: Mapped[int] = mapped_column(Integer, nullable=False)
    source_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_account: Mapped[str | None] = mapped_column(String(120), nullable=True)
    operation: Mapped[str | None] = mapped_column(String(80), nullable=True)
    coin: Mapped[str | None] = mapped_column(String(32), nullable=True)
    change_text: Mapped[str | None] = mapped_column(String(64), nullable=True)
    remark_masked: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_ref_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    identity_strength: Mapped[str | None] = mapped_column(String(32), nullable=True)
    classification: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ledger_effect: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False)
    decision_codes: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    warnings: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    errors: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    operation_known: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    source_event_candidate_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_group_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    duplicate_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("portfolio_transactions.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )

    batch: Mapped[ImportBatch] = relationship(back_populates="source_rows")


class ImportCandidateMatch(Base):
    """Audited pending product/candidate match without any ledger side effect."""

    __tablename__ = "import_candidate_matches"
    __table_args__ = (
        CheckConstraint("length(candidate_key) = 64", name="candidate_key_length"),
        UniqueConstraint(
            "batch_id", "candidate_key", name="uq_import_candidate_matches_batch_key"
        ),
        Index("ix_import_candidate_matches_batch_id", "batch_id"),
        Index("ix_import_candidate_matches_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(
        ForeignKey("import_batches.id", ondelete="RESTRICT"), nullable=False
    )
    candidate_key: Mapped[str] = mapped_column(String(64), nullable=False)
    event_group_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(64), nullable=False)
    coin: Mapped[str | None] = mapped_column(String(32), nullable=True)
    principal_quantity: Mapped[str | None] = mapped_column(String(64), nullable=True)
    settlement_quantity: Mapped[str | None] = mapped_column(String(64), nullable=True)
    yield_quantity: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_rows: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    details: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )

    batch: Mapped[ImportBatch] = relationship(back_populates="candidate_matches")
