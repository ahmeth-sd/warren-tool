"""M10 Stage 2 crypto assets, dual-asset ledger fields and import audit tables

Revision ID: 0008_crypto_ledger_audit
Revises: 0007_portfolio_reviews
Create Date: 2026-12-26 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0008_crypto_ledger_audit"
down_revision: str | Sequence[str] | None = "0007_portfolio_reviews"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CURRENCIES = "('TRY', 'USD', 'EUR')"
_OLD_TRANSACTION_TYPES = "('BUY', 'SELL', 'DEPOSIT', 'WITHDRAWAL', 'FEE', 'DIVIDEND', 'TRANSFER')"
_NEW_TRANSACTION_TYPES = (
    "('BUY', 'SELL', 'DEPOSIT', 'WITHDRAWAL', 'FEE', 'DIVIDEND', 'TRANSFER', "
    "'OPENING_BALANCE', 'SWAP', 'REWARD', 'ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT')"
)
_REWARD_METHODS = "('verified_price', 'manual_value', 'zero_cost')"
_OLD_ASSET_TYPES = "('equity', 'etf')"
_NEW_ASSET_TYPES = "('equity', 'etf', 'crypto')"


def _sqlite_fk_off(bind: sa.engine.Connection) -> None:
    """Disable SQLite FK enforcement for a safe table rebuild."""
    if bind.dialect.name != "sqlite":
        return
    bind.exec_driver_sql("PRAGMA foreign_keys=OFF")
    if bind.exec_driver_sql("PRAGMA foreign_keys").scalar() != 0:
        raise RuntimeError("SQLite foreign_keys kapatılamadı; migration güvenli değil.")


def _assert_fk_clean(bind: sa.engine.Connection) -> None:
    if bind.dialect.name != "sqlite":
        return
    violations = bind.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"Migration sonrası foreign_key_check ihlali: {violations[:5]}")


def _create_instruments_table(name: str, asset_types_sql: str) -> None:
    op.create_table(
        name,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("asset_type", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_instruments")),
        sa.UniqueConstraint("symbol", "exchange", "currency", name=op.f("uq_instruments_symbol")),
        sa.CheckConstraint(
            f"asset_type IN {asset_types_sql}", name=op.f("ck_instruments_asset_type")
        ),
    )


def _create_old_transactions_table(name: str) -> None:
    op.create_table(
        name,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("transaction_type", sa.String(length=20), nullable=False),
        sa.Column("executed_at", sa.DateTime(), nullable=False),
        sa.Column("quantity", sa.BigInteger(), nullable=False),
        sa.Column("unit_price", sa.BigInteger(), nullable=False),
        sa.Column("fee", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("fx_rate", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("instrument_id", sa.Integer(), nullable=True),
        sa.Column("manual_asset_id", sa.Integer(), nullable=True),
        sa.Column("transfer_account_id", sa.Integer(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_portfolio_transactions")),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["portfolio_accounts.id"],
            name=op.f("fk_portfolio_transactions_account_id_portfolio_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
            name=op.f("fk_portfolio_transactions_instrument_id_instruments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["manual_asset_id"],
            ["manual_assets.id"],
            name=op.f("fk_portfolio_transactions_manual_asset_id_manual_assets"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["transfer_account_id"],
            ["portfolio_accounts.id"],
            name=op.f("fk_portfolio_transactions_transfer_account_id_portfolio_accounts"),
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            f"transaction_type IN {_OLD_TRANSACTION_TYPES}",
            name=op.f("ck_portfolio_transactions_transaction_type"),
        ),
        sa.CheckConstraint(
            f"currency IN {_CURRENCIES}", name=op.f("ck_portfolio_transactions_currency")
        ),
        sa.CheckConstraint(
            "quantity > 0", name=op.f("ck_portfolio_transactions_quantity_positive")
        ),
        sa.CheckConstraint(
            "unit_price > 0", name=op.f("ck_portfolio_transactions_unit_price_positive")
        ),
        sa.CheckConstraint("fee >= 0", name=op.f("ck_portfolio_transactions_fee_non_negative")),
        sa.CheckConstraint("fx_rate > 0", name=op.f("ck_portfolio_transactions_fx_rate_positive")),
        sa.CheckConstraint(
            "NOT (instrument_id IS NOT NULL AND manual_asset_id IS NOT NULL)",
            name=op.f("ck_portfolio_transactions_single_asset_reference"),
        ),
        sa.CheckConstraint(
            "transaction_type NOT IN ('BUY', 'SELL') "
            "OR instrument_id IS NOT NULL OR manual_asset_id IS NOT NULL",
            name=op.f("ck_portfolio_transactions_asset_required_for_trade"),
        ),
        sa.CheckConstraint(
            "transaction_type IN ('BUY', 'SELL', 'DIVIDEND') "
            "OR (instrument_id IS NULL AND manual_asset_id IS NULL)",
            name=op.f("ck_portfolio_transactions_asset_only_for_asset_types"),
        ),
        sa.CheckConstraint(
            "fee = 0 OR transaction_type IN ('BUY', 'SELL', 'DIVIDEND')",
            name=op.f("ck_portfolio_transactions_fee_only_for_asset_types"),
        ),
        sa.CheckConstraint(
            "(transaction_type = 'TRANSFER' AND transfer_account_id IS NOT NULL) "
            "OR (transaction_type != 'TRANSFER' AND transfer_account_id IS NULL)",
            name=op.f("ck_portfolio_transactions_transfer_account_consistency"),
        ),
        sa.CheckConstraint(
            "transfer_account_id IS NULL OR transfer_account_id != account_id",
            name=op.f("ck_portfolio_transactions_transfer_distinct_accounts"),
        ),
    )


def _create_new_transactions_table(name: str) -> None:
    op.create_table(
        name,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("transaction_type", sa.String(length=20), nullable=False),
        sa.Column("executed_at", sa.DateTime(), nullable=False),
        sa.Column("quantity", sa.BigInteger(), nullable=False),
        sa.Column("unit_price", sa.BigInteger(), nullable=False),
        sa.Column("fee", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("fx_rate", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("instrument_id", sa.Integer(), nullable=True),
        sa.Column("manual_asset_id", sa.Integer(), nullable=True),
        sa.Column("transfer_account_id", sa.Integer(), nullable=True),
        sa.Column("secondary_instrument_id", sa.Integer(), nullable=True),
        sa.Column("secondary_manual_asset_id", sa.Integer(), nullable=True),
        sa.Column("secondary_quantity", sa.BigInteger(), nullable=True),
        sa.Column("fee_instrument_id", sa.Integer(), nullable=True),
        sa.Column("fee_manual_asset_id", sa.Integer(), nullable=True),
        sa.Column("fee_quantity", sa.BigInteger(), nullable=True),
        sa.Column("total_value", sa.BigInteger(), nullable=True),
        sa.Column("valuation_method", sa.String(length=20), nullable=True),
        sa.Column("transfer_group_id", sa.String(length=64), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_portfolio_transactions")),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["portfolio_accounts.id"],
            name=op.f("fk_portfolio_transactions_account_id_portfolio_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
            name=op.f("fk_portfolio_transactions_instrument_id_instruments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["manual_asset_id"],
            ["manual_assets.id"],
            name=op.f("fk_portfolio_transactions_manual_asset_id_manual_assets"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["transfer_account_id"],
            ["portfolio_accounts.id"],
            name=op.f("fk_portfolio_transactions_transfer_account_id_portfolio_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["secondary_instrument_id"],
            ["instruments.id"],
            name=op.f("fk_portfolio_transactions_secondary_instrument_id_instruments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["secondary_manual_asset_id"],
            ["manual_assets.id"],
            name=op.f("fk_portfolio_transactions_secondary_manual_asset_id_manual_assets"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["fee_instrument_id"],
            ["instruments.id"],
            name=op.f("fk_portfolio_transactions_fee_instrument_id_instruments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["fee_manual_asset_id"],
            ["manual_assets.id"],
            name=op.f("fk_portfolio_transactions_fee_manual_asset_id_manual_assets"),
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            f"transaction_type IN {_NEW_TRANSACTION_TYPES}",
            name=op.f("ck_portfolio_transactions_transaction_type"),
        ),
        sa.CheckConstraint(
            f"currency IN {_CURRENCIES}", name=op.f("ck_portfolio_transactions_currency")
        ),
        sa.CheckConstraint(
            "quantity > 0", name=op.f("ck_portfolio_transactions_quantity_positive")
        ),
        sa.CheckConstraint(
            "unit_price > 0 OR transaction_type IN ('OPENING_BALANCE', 'REWARD')",
            name=op.f("ck_portfolio_transactions_unit_price_positive"),
        ),
        sa.CheckConstraint("fee >= 0", name=op.f("ck_portfolio_transactions_fee_non_negative")),
        sa.CheckConstraint("fx_rate > 0", name=op.f("ck_portfolio_transactions_fx_rate_positive")),
        sa.CheckConstraint(
            "NOT (instrument_id IS NOT NULL AND manual_asset_id IS NOT NULL)",
            name=op.f("ck_portfolio_transactions_single_asset_reference"),
        ),
        sa.CheckConstraint(
            "transaction_type NOT IN ('BUY', 'SELL', 'OPENING_BALANCE', 'SWAP', 'REWARD', "
            "'ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT') "
            "OR instrument_id IS NOT NULL OR manual_asset_id IS NOT NULL",
            name=op.f("ck_portfolio_transactions_asset_required_for_trade"),
        ),
        sa.CheckConstraint(
            "transaction_type IN ('BUY', 'SELL', 'DIVIDEND', 'OPENING_BALANCE', 'SWAP', 'REWARD', "
            "'ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT') "
            "OR (instrument_id IS NULL AND manual_asset_id IS NULL)",
            name=op.f("ck_portfolio_transactions_asset_only_for_asset_types"),
        ),
        sa.CheckConstraint(
            "fee = 0 OR transaction_type IN ('BUY', 'SELL', 'SWAP', 'DIVIDEND')",
            name=op.f("ck_portfolio_transactions_fee_only_for_asset_types"),
        ),
        sa.CheckConstraint(
            "(transaction_type = 'TRANSFER' AND transfer_account_id IS NOT NULL) "
            "OR (transaction_type != 'TRANSFER' AND transfer_account_id IS NULL)",
            name=op.f("ck_portfolio_transactions_transfer_account_consistency"),
        ),
        sa.CheckConstraint(
            "transfer_account_id IS NULL OR transfer_account_id != account_id",
            name=op.f("ck_portfolio_transactions_transfer_distinct_accounts"),
        ),
        sa.CheckConstraint(
            "NOT (secondary_instrument_id IS NOT NULL AND secondary_manual_asset_id IS NOT NULL)",
            name=op.f("ck_portfolio_transactions_secondary_single_reference"),
        ),
        sa.CheckConstraint(
            "((secondary_instrument_id IS NOT NULL OR secondary_manual_asset_id IS NOT NULL) "
            "AND secondary_quantity IS NOT NULL AND secondary_quantity > 0) "
            "OR ((secondary_instrument_id IS NULL AND secondary_manual_asset_id IS NULL) "
            "AND secondary_quantity IS NULL)",
            name=op.f("ck_portfolio_transactions_secondary_asset_consistency"),
        ),
        sa.CheckConstraint(
            "transaction_type IN ('BUY', 'SELL', 'SWAP') "
            "OR (secondary_instrument_id IS NULL AND secondary_manual_asset_id IS NULL "
            "AND secondary_quantity IS NULL)",
            name=op.f("ck_portfolio_transactions_secondary_only_for_dual_asset_types"),
        ),
        sa.CheckConstraint(
            "transaction_type != 'SWAP' "
            "OR secondary_instrument_id IS NOT NULL OR secondary_manual_asset_id IS NOT NULL",
            name=op.f("ck_portfolio_transactions_swap_requires_secondary_asset"),
        ),
        sa.CheckConstraint(
            "NOT (secondary_instrument_id IS NOT NULL "
            "AND secondary_instrument_id = instrument_id) "
            "AND NOT (secondary_manual_asset_id IS NOT NULL "
            "AND secondary_manual_asset_id = manual_asset_id)",
            name=op.f("ck_portfolio_transactions_secondary_distinct_from_primary"),
        ),
        sa.CheckConstraint(
            "NOT (fee_instrument_id IS NOT NULL AND fee_manual_asset_id IS NOT NULL)",
            name=op.f("ck_portfolio_transactions_fee_asset_single_reference"),
        ),
        sa.CheckConstraint(
            "((fee_instrument_id IS NOT NULL OR fee_manual_asset_id IS NOT NULL) "
            "AND fee_quantity IS NOT NULL AND fee_quantity > 0 AND fee = 0) "
            "OR ((fee_instrument_id IS NULL AND fee_manual_asset_id IS NULL) "
            "AND fee_quantity IS NULL)",
            name=op.f("ck_portfolio_transactions_fee_asset_consistency"),
        ),
        sa.CheckConstraint(
            "transaction_type IN ('BUY', 'SELL', 'SWAP') OR (fee_instrument_id IS NULL "
            "AND fee_manual_asset_id IS NULL AND fee_quantity IS NULL)",
            name=op.f("ck_portfolio_transactions_fee_asset_only_for_trade_types"),
        ),
        sa.CheckConstraint(
            "NOT (fee_instrument_id IS NOT NULL AND (fee_instrument_id = instrument_id "
            "OR fee_instrument_id = secondary_instrument_id)) "
            "AND NOT (fee_manual_asset_id IS NOT NULL AND (fee_manual_asset_id = manual_asset_id "
            "OR fee_manual_asset_id = secondary_manual_asset_id))",
            name=op.f("ck_portfolio_transactions_fee_asset_distinct_from_trade_assets"),
        ),
        sa.CheckConstraint(
            "total_value IS NULL OR total_value >= 0",
            name=op.f("ck_portfolio_transactions_total_value_non_negative"),
        ),
        sa.CheckConstraint(
            "total_value IS NULL OR transaction_type IN ('OPENING_BALANCE', 'REWARD')",
            name=op.f("ck_portfolio_transactions_total_value_only_for_valuation_types"),
        ),
        sa.CheckConstraint(
            "transaction_type != 'REWARD' OR total_value IS NOT NULL",
            name=op.f("ck_portfolio_transactions_total_value_required_for_valuation_types"),
        ),
        sa.CheckConstraint(
            f"(transaction_type = 'REWARD' AND valuation_method IN {_REWARD_METHODS}) "
            "OR (transaction_type = 'OPENING_BALANCE' "
            "AND (valuation_method IS NULL OR valuation_method = 'cost_basis')) "
            "OR (transaction_type NOT IN ('OPENING_BALANCE', 'REWARD') "
            "AND valuation_method IS NULL)",
            name=op.f("ck_portfolio_transactions_valuation_method_consistency"),
        ),
        sa.CheckConstraint(
            "transaction_type != 'OPENING_BALANCE' "
            "OR total_value IS NOT NULL OR valuation_method IS NULL",
            name=op.f("ck_portfolio_transactions_opening_unknown_cost_no_valuation"),
        ),
        sa.CheckConstraint(
            "transaction_type != 'REWARD' "
            "OR (valuation_method = 'zero_cost' AND total_value = 0) "
            "OR (valuation_method IN ('verified_price', 'manual_value') AND total_value > 0)",
            name=op.f("ck_portfolio_transactions_reward_valuation_amount_consistency"),
        ),
        sa.CheckConstraint(
            "(transaction_type IN ('ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT') "
            "AND transfer_group_id IS NOT NULL) "
            "OR (transaction_type NOT IN ('ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT') "
            "AND transfer_group_id IS NULL)",
            name=op.f("ck_portfolio_transactions_transfer_group_consistency"),
        ),
    )


def upgrade() -> None:
    bind = op.get_bind()
    _sqlite_fk_off(bind)

    # Rebuild instruments to extend the asset_type CHECK while preserving all FKs.
    _create_instruments_table("instruments_0008_new", _NEW_ASSET_TYPES)
    op.execute(
        sa.text(
            "INSERT INTO instruments_0008_new "
            "(id, symbol, exchange, currency, asset_type, name, timezone, is_active, created_at) "
            "SELECT id, symbol, exchange, currency, asset_type, name, timezone, is_active, "
            "created_at FROM instruments"
        )
    )
    op.drop_table("instruments")
    op.rename_table("instruments_0008_new", "instruments")

    # Rebuild the ledger table additively with the new fields and checks.
    _create_new_transactions_table("portfolio_transactions_0008_new")
    op.execute(
        sa.text(
            "INSERT INTO portfolio_transactions_0008_new "
            "(id, account_id, transaction_type, executed_at, quantity, unit_price, fee, "
            "currency, fx_rate, instrument_id, manual_asset_id, transfer_account_id, note, "
            "fingerprint, created_at, updated_at) "
            "SELECT id, account_id, transaction_type, executed_at, quantity, unit_price, fee, "
            "currency, fx_rate, instrument_id, manual_asset_id, transfer_account_id, note, "
            "fingerprint, created_at, updated_at FROM portfolio_transactions"
        )
    )
    op.drop_table("portfolio_transactions")
    op.rename_table("portfolio_transactions_0008_new", "portfolio_transactions")
    op.create_index(
        "ix_portfolio_transactions_fingerprint",
        "portfolio_transactions",
        ["fingerprint"],
    )
    op.create_index(
        "ix_portfolio_transactions_account_executed",
        "portfolio_transactions",
        ["account_id", "executed_at"],
    )
    op.create_index(
        "ix_portfolio_transactions_executed_id",
        "portfolio_transactions",
        ["executed_at", "id"],
    )
    op.create_index(
        "ix_portfolio_transactions_transfer_group",
        "portfolio_transactions",
        ["transfer_group_id"],
    )

    op.create_table(
        "import_batches",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("broker", sa.String(length=32), nullable=False),
        sa.Column("format_type", sa.String(length=32), nullable=False),
        sa.Column("file_hash", sa.String(length=64), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=True),
        sa.Column("file_size", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("total_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("skipped_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("summary_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_import_batches"),
        sa.CheckConstraint("broker IN ('IBKR', 'BINANCE')", name="broker"),
        sa.CheckConstraint(
            "status IN ('previewed', 'committed', 'partial', 'failed')", name="status"
        ),
        sa.CheckConstraint("length(file_hash) = 64", name="file_hash_length"),
        sa.CheckConstraint("total_rows >= 0", name="total_rows_non_negative"),
        sa.CheckConstraint("created_count >= 0", name="created_count_non_negative"),
        sa.CheckConstraint("skipped_count >= 0", name="skipped_count_non_negative"),
        sa.CheckConstraint("error_count >= 0", name="error_count_non_negative"),
    )
    op.create_index("ix_import_batches_file_hash", "import_batches", ["file_hash"])
    op.create_index("ix_import_batches_broker_created", "import_batches", ["broker", "created_at"])

    op.create_table(
        "import_source_rows",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("batch_id", sa.Integer(), nullable=False),
        sa.Column("source_index", sa.Integer(), nullable=False),
        sa.Column("source_line", sa.Integer(), nullable=True),
        sa.Column("source_account", sa.String(length=120), nullable=True),
        sa.Column("operation", sa.String(length=80), nullable=True),
        sa.Column("coin", sa.String(length=32), nullable=True),
        sa.Column("change_text", sa.String(length=64), nullable=True),
        sa.Column("remark_masked", sa.String(length=255), nullable=True),
        sa.Column("source_ref_hash", sa.String(length=64), nullable=True),
        sa.Column("identity_strength", sa.String(length=32), nullable=True),
        sa.Column("classification", sa.String(length=32), nullable=True),
        sa.Column("ledger_effect", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("decision_codes", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("errors", sa.JSON(), nullable=False),
        sa.Column("operation_known", sa.Boolean(), nullable=True),
        sa.Column("source_event_candidate_key", sa.String(length=64), nullable=True),
        sa.Column("event_group_id", sa.String(length=64), nullable=True),
        sa.Column("duplicate_kind", sa.String(length=32), nullable=True),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("transaction_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_import_source_rows"),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["import_batches.id"],
            name="fk_import_source_rows_batch_id_import_batches",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["transaction_id"],
            ["portfolio_transactions.id"],
            name="fk_import_source_rows_transaction_id_portfolio_transactions",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("batch_id", "source_index", name="uq_import_source_rows_batch_index"),
        sa.CheckConstraint("source_index >= 0", name="source_index_non_negative"),
        sa.CheckConstraint(
            "action IN ('imported', 'skipped', 'error', 'unsupported')", name="action"
        ),
    )
    op.create_index(
        "ix_import_source_rows_batch_index", "import_source_rows", ["batch_id", "source_index"]
    )
    op.create_index(
        "ix_import_source_rows_transaction_id", "import_source_rows", ["transaction_id"]
    )
    _assert_fk_clean(bind)


def _guard_downgrade(bind: sa.engine.Connection) -> None:
    checks = (
        ("kripto enstrümanı", "SELECT 1 FROM instruments WHERE asset_type = 'crypto' LIMIT 1"),
        (
            "M10 işlem türü/alanı",
            "SELECT 1 FROM portfolio_transactions WHERE "
            "transaction_type IN ('OPENING_BALANCE', 'SWAP', 'REWARD', "
            "'ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT') "
            "OR secondary_instrument_id IS NOT NULL OR secondary_manual_asset_id IS NOT NULL "
            "OR secondary_quantity IS NOT NULL OR fee_instrument_id IS NOT NULL "
            "OR fee_manual_asset_id IS NOT NULL OR fee_quantity IS NOT NULL "
            "OR total_value IS NOT NULL OR valuation_method IS NOT NULL "
            "OR transfer_group_id IS NOT NULL LIMIT 1",
        ),
        ("import_batches kaydı", "SELECT 1 FROM import_batches LIMIT 1"),
        ("import_source_rows kaydı", "SELECT 1 FROM import_source_rows LIMIT 1"),
    )
    for label, sql in checks:
        if bind.exec_driver_sql(sql).first() is not None:
            raise RuntimeError(
                f"0008 downgrade reddedildi: {label} verisi var; veri kaybını önlemek için "
                "önce bu kayıtları açıkça kaldırın."
            )


def downgrade() -> None:
    bind = op.get_bind()
    _assert_fk_clean(bind)
    _guard_downgrade(bind)
    _sqlite_fk_off(bind)

    op.drop_index("ix_import_source_rows_transaction_id", table_name="import_source_rows")
    op.drop_index("ix_import_source_rows_batch_index", table_name="import_source_rows")
    op.drop_table("import_source_rows")
    op.drop_index("ix_import_batches_broker_created", table_name="import_batches")
    op.drop_index("ix_import_batches_file_hash", table_name="import_batches")
    op.drop_table("import_batches")

    _create_old_transactions_table("portfolio_transactions_0008_old")
    op.execute(
        sa.text(
            "INSERT INTO portfolio_transactions_0008_old "
            "(id, account_id, transaction_type, executed_at, quantity, unit_price, fee, "
            "currency, fx_rate, instrument_id, manual_asset_id, transfer_account_id, note, "
            "fingerprint, created_at, updated_at) "
            "SELECT id, account_id, transaction_type, executed_at, quantity, unit_price, fee, "
            "currency, fx_rate, instrument_id, manual_asset_id, transfer_account_id, note, "
            "fingerprint, created_at, updated_at FROM portfolio_transactions"
        )
    )
    op.drop_table("portfolio_transactions")
    op.rename_table("portfolio_transactions_0008_old", "portfolio_transactions")
    op.create_index(
        "ix_portfolio_transactions_fingerprint",
        "portfolio_transactions",
        ["fingerprint"],
    )
    op.create_index(
        "ix_portfolio_transactions_account_executed",
        "portfolio_transactions",
        ["account_id", "executed_at"],
    )
    op.create_index(
        "ix_portfolio_transactions_executed_id",
        "portfolio_transactions",
        ["executed_at", "id"],
    )

    _create_instruments_table("instruments_0008_old", _OLD_ASSET_TYPES)
    op.execute(
        sa.text(
            "INSERT INTO instruments_0008_old "
            "(id, symbol, exchange, currency, asset_type, name, timezone, is_active, created_at) "
            "SELECT id, symbol, exchange, currency, asset_type, name, timezone, is_active, "
            "created_at FROM instruments"
        )
    )
    op.drop_table("instruments")
    op.rename_table("instruments_0008_old", "instruments")
    _assert_fk_clean(bind)
