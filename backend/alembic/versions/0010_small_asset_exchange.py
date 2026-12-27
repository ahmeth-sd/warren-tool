"""M10 Stage 3 Small Asset Exchange and already_imported audit action

Revision ID: 0010_small_asset_exchange
Revises: 0009_transfer_semantics
Create Date: 2026-12-27 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0010_small_asset_exchange"
down_revision: str | Sequence[str] | None = "0009_transfer_semantics"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CURRENCIES = "('TRY', 'USD', 'EUR')"
_REWARD_METHODS = "('verified_price', 'manual_value', 'zero_cost')"
_SMALL_ASSET_METHODS = "('verified_price', 'manual_value')"
_TYPES_0009 = (
    "('BUY', 'SELL', 'DEPOSIT', 'WITHDRAWAL', 'FEE', 'DIVIDEND', 'TRANSFER', "
    "'OPENING_BALANCE', 'SWAP', 'REWARD', 'ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT', "
    "'EXTERNAL_TRANSFER_IN', 'EXTERNAL_TRANSFER_OUT', "
    "'TOKEN_MIGRATION_IN', 'TOKEN_MIGRATION_OUT')"
)
_TYPES_0010 = (
    "('BUY', 'SELL', 'DEPOSIT', 'WITHDRAWAL', 'FEE', 'DIVIDEND', 'TRANSFER', "
    "'OPENING_BALANCE', 'SWAP', 'SMALL_ASSET_EXCHANGE', 'REWARD', "
    "'ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT', "
    "'EXTERNAL_TRANSFER_IN', 'EXTERNAL_TRANSFER_OUT', "
    "'TOKEN_MIGRATION_IN', 'TOKEN_MIGRATION_OUT')"
)
_ASSET_TYPES_0009 = (
    "('BUY', 'SELL', 'DIVIDEND', 'OPENING_BALANCE', 'SWAP', 'REWARD', "
    "'ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT', "
    "'EXTERNAL_TRANSFER_IN', 'EXTERNAL_TRANSFER_OUT', "
    "'TOKEN_MIGRATION_IN', 'TOKEN_MIGRATION_OUT')"
)
_ASSET_TYPES_0010 = (
    "('BUY', 'SELL', 'DIVIDEND', 'OPENING_BALANCE', 'SWAP', 'SMALL_ASSET_EXCHANGE', 'REWARD', "
    "'ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT', "
    "'EXTERNAL_TRANSFER_IN', 'EXTERNAL_TRANSFER_OUT', "
    "'TOKEN_MIGRATION_IN', 'TOKEN_MIGRATION_OUT')"
)
_ASSET_REQUIRED_0009 = (
    "('BUY', 'SELL', 'OPENING_BALANCE', 'SWAP', 'REWARD', "
    "'ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT', "
    "'EXTERNAL_TRANSFER_IN', 'EXTERNAL_TRANSFER_OUT', "
    "'TOKEN_MIGRATION_IN', 'TOKEN_MIGRATION_OUT')"
)
_ASSET_REQUIRED_0010 = (
    "('BUY', 'SELL', 'OPENING_BALANCE', 'SWAP', 'SMALL_ASSET_EXCHANGE', 'REWARD', "
    "'ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT', "
    "'EXTERNAL_TRANSFER_IN', 'EXTERNAL_TRANSFER_OUT', "
    "'TOKEN_MIGRATION_IN', 'TOKEN_MIGRATION_OUT')"
)
_COLUMNS = (
    "id, account_id, transaction_type, executed_at, quantity, unit_price, fee, "
    "currency, fx_rate, instrument_id, manual_asset_id, transfer_account_id, "
    "secondary_instrument_id, secondary_manual_asset_id, secondary_quantity, "
    "fee_instrument_id, fee_manual_asset_id, fee_quantity, total_value, "
    "valuation_method, transfer_group_id, note, fingerprint, created_at, updated_at"
)
_SOURCE_COLUMNS = (
    "id, batch_id, source_index, source_line, source_account, operation, coin, "
    "change_text, remark_masked, source_ref_hash, identity_strength, classification, "
    "ledger_effect, status, decision_codes, warnings, errors, operation_known, "
    "source_event_candidate_key, event_group_id, duplicate_kind, action, "
    "transaction_id, created_at"
)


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


def _create_transactions_table(name: str, *, small_asset: bool) -> None:
    transaction_types = _TYPES_0010 if small_asset else _TYPES_0009
    asset_types = _ASSET_TYPES_0010 if small_asset else _ASSET_TYPES_0009
    asset_required = _ASSET_REQUIRED_0010 if small_asset else _ASSET_REQUIRED_0009
    total_value_types = (
        "('OPENING_BALANCE', 'REWARD', 'EXTERNAL_TRANSFER_IN', 'SMALL_ASSET_EXCHANGE')"
        if small_asset
        else "('OPENING_BALANCE', 'REWARD', 'EXTERNAL_TRANSFER_IN')"
    )
    dual_asset_types = (
        "('BUY', 'SELL', 'SWAP', 'SMALL_ASSET_EXCHANGE')"
        if small_asset
        else "('BUY', 'SELL', 'SWAP')"
    )
    valuation_consistency = (
        f"(transaction_type = 'REWARD' AND valuation_method IN {_REWARD_METHODS}) "
        "OR (transaction_type = 'OPENING_BALANCE' "
        "AND (valuation_method IS NULL OR valuation_method = 'cost_basis')) "
        "OR (transaction_type = 'EXTERNAL_TRANSFER_IN' "
        "AND (valuation_method IS NULL OR valuation_method = 'cost_basis')) "
        f"OR (transaction_type = 'SMALL_ASSET_EXCHANGE' "
        f"AND (valuation_method IS NULL OR valuation_method IN {_SMALL_ASSET_METHODS})) "
        "OR (transaction_type NOT IN "
        "('OPENING_BALANCE', 'REWARD', 'EXTERNAL_TRANSFER_IN', 'SMALL_ASSET_EXCHANGE') "
        "AND valuation_method IS NULL)"
        if small_asset
        else f"(transaction_type = 'REWARD' AND valuation_method IN {_REWARD_METHODS}) "
        "OR (transaction_type = 'OPENING_BALANCE' "
        "AND (valuation_method IS NULL OR valuation_method = 'cost_basis')) "
        "OR (transaction_type = 'EXTERNAL_TRANSFER_IN' "
        "AND (valuation_method IS NULL OR valuation_method = 'cost_basis')) "
        "OR (transaction_type NOT IN "
        "('OPENING_BALANCE', 'REWARD', 'EXTERNAL_TRANSFER_IN') "
        "AND valuation_method IS NULL)"
    )

    constraints: list[sa.CheckConstraint] = [
        sa.CheckConstraint(
            f"transaction_type IN {transaction_types}",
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
            f"transaction_type NOT IN {asset_required} "
            "OR instrument_id IS NOT NULL OR manual_asset_id IS NOT NULL",
            name=op.f("ck_portfolio_transactions_asset_required_for_trade"),
        ),
        sa.CheckConstraint(
            f"transaction_type IN {asset_types} "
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
            f"transaction_type IN {dual_asset_types} "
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
            f"total_value IS NULL OR transaction_type IN {total_value_types}",
            name=op.f("ck_portfolio_transactions_total_value_only_for_valuation_types"),
        ),
        sa.CheckConstraint(
            "transaction_type != 'REWARD' OR total_value IS NOT NULL",
            name=op.f("ck_portfolio_transactions_total_value_required_for_valuation_types"),
        ),
        sa.CheckConstraint(
            valuation_consistency,
            name=op.f("ck_portfolio_transactions_valuation_method_consistency"),
        ),
        sa.CheckConstraint(
            "transaction_type != 'OPENING_BALANCE' "
            "OR total_value IS NOT NULL OR valuation_method IS NULL",
            name=op.f("ck_portfolio_transactions_opening_unknown_cost_no_valuation"),
        ),
        sa.CheckConstraint(
            "transaction_type != 'EXTERNAL_TRANSFER_IN' "
            "OR (total_value IS NULL AND valuation_method IS NULL) "
            "OR (total_value IS NOT NULL AND COALESCE(valuation_method, '') = 'cost_basis')",
            name=op.f("ck_portfolio_transactions_external_transfer_in_valuation_consistency"),
        ),
        sa.CheckConstraint(
            "transaction_type != 'REWARD' "
            "OR (valuation_method = 'zero_cost' AND total_value = 0) "
            "OR (valuation_method IN ('verified_price', 'manual_value') AND total_value > 0)",
            name=op.f("ck_portfolio_transactions_reward_valuation_amount_consistency"),
        ),
        sa.CheckConstraint(
            "(transaction_type IN "
            "('ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT', "
            "'TOKEN_MIGRATION_IN', 'TOKEN_MIGRATION_OUT') "
            "AND transfer_group_id IS NOT NULL) "
            "OR (transaction_type NOT IN "
            "('ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT', "
            "'TOKEN_MIGRATION_IN', 'TOKEN_MIGRATION_OUT') "
            "AND transfer_group_id IS NULL)",
            name=op.f("ck_portfolio_transactions_transfer_group_consistency"),
        ),
    ]
    if small_asset:
        constraints.extend(
            [
                sa.CheckConstraint(
                    "transaction_type != 'SMALL_ASSET_EXCHANGE' "
                    "OR secondary_instrument_id IS NOT NULL "
                    "OR secondary_manual_asset_id IS NOT NULL",
                    name=op.f(
                        "ck_portfolio_transactions_small_asset_exchange_requires_secondary_asset"
                    ),
                ),
                sa.CheckConstraint(
                    "transaction_type != 'SMALL_ASSET_EXCHANGE' OR unit_price = 100000000",
                    name=op.f("ck_portfolio_transactions_small_asset_exchange_unit_price_one"),
                ),
                sa.CheckConstraint(
                    "transaction_type != 'SMALL_ASSET_EXCHANGE' "
                    "OR (total_value IS NULL AND valuation_method IS NULL) "
                    "OR (total_value IS NOT NULL AND total_value > 0 "
                    "AND COALESCE(valuation_method, '') IN "
                    "('verified_price', 'manual_value'))",
                    name=op.f("ck_portfolio_transactions_small_asset_exchange_valuation_consistency"),
                ),
            ]
        )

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
        *constraints,
    )


def _create_source_rows_table(name: str, *, small_asset: bool) -> None:
    action_check = (
        "action IN ('imported', 'already_imported', 'skipped', 'error', 'unsupported')"
        if small_asset
        else "action IN ('imported', 'skipped', 'error', 'unsupported')"
    )
    op.create_table(
        name,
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
        sa.CheckConstraint(action_check, name="action"),
    )


def _create_transaction_indexes() -> None:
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


def _create_source_row_indexes() -> None:
    op.create_index(
        "ix_import_source_rows_batch_index", "import_source_rows", ["batch_id", "source_index"]
    )
    op.create_index(
        "ix_import_source_rows_transaction_id", "import_source_rows", ["transaction_id"]
    )


def _reject(bind: sa.engine.Connection, message: str, query: str) -> None:
    if bind.exec_driver_sql(query).first() is not None:
        raise RuntimeError(message)


def upgrade() -> None:
    bind = op.get_bind()
    _sqlite_fk_off(bind)

    _create_transactions_table("portfolio_transactions_0010_new", small_asset=True)
    op.execute(
        sa.text(
            "INSERT INTO portfolio_transactions_0010_new "
            f"({_COLUMNS}) SELECT {_COLUMNS} FROM portfolio_transactions"
        )
    )
    op.drop_table("portfolio_transactions")
    op.rename_table("portfolio_transactions_0010_new", "portfolio_transactions")
    _create_transaction_indexes()

    _create_source_rows_table("import_source_rows_0010_new", small_asset=True)
    op.execute(
        sa.text(
            "INSERT INTO import_source_rows_0010_new "
            f"({_SOURCE_COLUMNS}) SELECT {_SOURCE_COLUMNS} FROM import_source_rows"
        )
    )
    op.drop_table("import_source_rows")
    op.rename_table("import_source_rows_0010_new", "import_source_rows")
    _create_source_row_indexes()
    _assert_fk_clean(bind)


def downgrade() -> None:
    bind = op.get_bind()
    _assert_fk_clean(bind)
    _reject(
        bind,
        "0010 downgrade reddedildi: SMALL_ASSET_EXCHANGE kayıtları var; veri kaybını önlemek "
        "için önce bu kayıtları açıkça kaldırın.",
        "SELECT 1 FROM portfolio_transactions "
        "WHERE transaction_type = 'SMALL_ASSET_EXCHANGE' LIMIT 1",
    )
    _reject(
        bind,
        "0010 downgrade reddedildi: already_imported audit kayıtları var; veri kaybını önlemek "
        "için önce bu kayıtları açıkça kaldırın.",
        "SELECT 1 FROM import_source_rows WHERE action = 'already_imported' LIMIT 1",
    )
    _sqlite_fk_off(bind)

    _create_transactions_table("portfolio_transactions_0010_old", small_asset=False)
    op.execute(
        sa.text(
            "INSERT INTO portfolio_transactions_0010_old "
            f"({_COLUMNS}) SELECT {_COLUMNS} FROM portfolio_transactions"
        )
    )
    op.drop_table("portfolio_transactions")
    op.rename_table("portfolio_transactions_0010_old", "portfolio_transactions")
    _create_transaction_indexes()

    _create_source_rows_table("import_source_rows_0010_old", small_asset=False)
    op.execute(
        sa.text(
            "INSERT INTO import_source_rows_0010_old "
            f"({_SOURCE_COLUMNS}) SELECT {_SOURCE_COLUMNS} FROM import_source_rows"
        )
    )
    op.drop_table("import_source_rows")
    op.rename_table("import_source_rows_0010_old", "import_source_rows")
    _create_source_row_indexes()
    _assert_fk_clean(bind)
