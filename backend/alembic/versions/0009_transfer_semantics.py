"""M10 Stage 2.1 transfer semantics: internal, external and token migration

Revision ID: 0009_transfer_semantics
Revises: 0008_crypto_ledger_audit
Create Date: 2026-12-26 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0009_transfer_semantics"
down_revision: str | Sequence[str] | None = "0008_crypto_ledger_audit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CURRENCIES = "('TRY', 'USD', 'EUR')"
_REWARD_METHODS = "('verified_price', 'manual_value', 'zero_cost')"
_TYPES_0008 = (
    "('BUY', 'SELL', 'DEPOSIT', 'WITHDRAWAL', 'FEE', 'DIVIDEND', 'TRANSFER', "
    "'OPENING_BALANCE', 'SWAP', 'REWARD', 'ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT')"
)
_TYPES_0009 = (
    "('BUY', 'SELL', 'DEPOSIT', 'WITHDRAWAL', 'FEE', 'DIVIDEND', 'TRANSFER', "
    "'OPENING_BALANCE', 'SWAP', 'REWARD', 'ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT', "
    "'EXTERNAL_TRANSFER_IN', 'EXTERNAL_TRANSFER_OUT', "
    "'TOKEN_MIGRATION_IN', 'TOKEN_MIGRATION_OUT')"
)
_ASSET_TYPES_0008 = (
    "('BUY', 'SELL', 'DIVIDEND', 'OPENING_BALANCE', 'SWAP', 'REWARD', "
    "'ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT')"
)
_ASSET_TYPES_0009 = (
    "('BUY', 'SELL', 'DIVIDEND', 'OPENING_BALANCE', 'SWAP', 'REWARD', "
    "'ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT', "
    "'EXTERNAL_TRANSFER_IN', 'EXTERNAL_TRANSFER_OUT', "
    "'TOKEN_MIGRATION_IN', 'TOKEN_MIGRATION_OUT')"
)
_ASSET_REQUIRED_0008 = (
    "('BUY', 'SELL', 'OPENING_BALANCE', 'SWAP', 'REWARD', "
    "'ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT')"
)
_ASSET_REQUIRED_0009 = (
    "('BUY', 'SELL', 'OPENING_BALANCE', 'SWAP', 'REWARD', "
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


def _create_transactions_table(name: str, *, transfer_semantics: bool) -> None:
    transaction_types = _TYPES_0009 if transfer_semantics else _TYPES_0008
    asset_types = _ASSET_TYPES_0009 if transfer_semantics else _ASSET_TYPES_0008
    asset_required = _ASSET_REQUIRED_0009 if transfer_semantics else _ASSET_REQUIRED_0008
    total_value_types = (
        "('OPENING_BALANCE', 'REWARD', 'EXTERNAL_TRANSFER_IN')"
        if transfer_semantics
        else "('OPENING_BALANCE', 'REWARD')"
    )
    valuation_consistency = (
        f"(transaction_type = 'REWARD' AND valuation_method IN {_REWARD_METHODS}) "
        "OR (transaction_type = 'OPENING_BALANCE' "
        "AND (valuation_method IS NULL OR valuation_method = 'cost_basis')) "
        "OR (transaction_type = 'EXTERNAL_TRANSFER_IN' "
        "AND (valuation_method IS NULL OR valuation_method = 'cost_basis')) "
        "OR (transaction_type NOT IN "
        "('OPENING_BALANCE', 'REWARD', 'EXTERNAL_TRANSFER_IN') "
        "AND valuation_method IS NULL)"
        if transfer_semantics
        else f"(transaction_type = 'REWARD' AND valuation_method IN {_REWARD_METHODS}) "
        "OR (transaction_type = 'OPENING_BALANCE' "
        "AND (valuation_method IS NULL OR valuation_method = 'cost_basis')) "
        "OR (transaction_type NOT IN ('OPENING_BALANCE', 'REWARD') "
        "AND valuation_method IS NULL)"
    )
    transfer_group_consistency = (
        "(transaction_type IN "
        "('ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT', "
        "'TOKEN_MIGRATION_IN', 'TOKEN_MIGRATION_OUT') "
        "AND transfer_group_id IS NOT NULL) "
        "OR (transaction_type NOT IN "
        "('ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT', "
        "'TOKEN_MIGRATION_IN', 'TOKEN_MIGRATION_OUT') "
        "AND transfer_group_id IS NULL)"
        if transfer_semantics
        else "(transaction_type IN ('ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT') "
        "AND transfer_group_id IS NOT NULL) "
        "OR (transaction_type NOT IN ('ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT') "
        "AND transfer_group_id IS NULL)"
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
            "transaction_type != 'REWARD' "
            "OR (valuation_method = 'zero_cost' AND total_value = 0) "
            "OR (valuation_method IN ('verified_price', 'manual_value') AND total_value > 0)",
            name=op.f("ck_portfolio_transactions_reward_valuation_amount_consistency"),
        ),
        sa.CheckConstraint(
            transfer_group_consistency,
            name=op.f("ck_portfolio_transactions_transfer_group_consistency"),
        ),
    ]
    if transfer_semantics:
        constraints.append(
            sa.CheckConstraint(
                "transaction_type != 'EXTERNAL_TRANSFER_IN' "
                "OR (total_value IS NULL AND valuation_method IS NULL) "
                "OR (total_value IS NOT NULL AND COALESCE(valuation_method, '') = 'cost_basis')",
                name=op.f("ck_portfolio_transactions_external_transfer_in_valuation_consistency"),
            )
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


def _create_indexes() -> None:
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


def _guard_upgrade(bind: sa.engine.Connection) -> None:
    existing = bind.exec_driver_sql(
        "SELECT 1 FROM portfolio_transactions WHERE transaction_type IN "
        "('ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT') LIMIT 1"
    ).first()
    if existing is not None:
        raise RuntimeError(
            "0009 upgrade reddedildi: mevcut ASSET_TRANSFER kayıtları iç transfer mi token "
            "migration mı güvenle belirlenemiyor; sessiz dönüştürme yapılmadı."
        )


def _guard_downgrade(bind: sa.engine.Connection) -> None:
    existing = bind.exec_driver_sql(
        "SELECT 1 FROM portfolio_transactions WHERE transaction_type IN "
        "('ASSET_TRANSFER_IN', 'ASSET_TRANSFER_OUT', "
        "'EXTERNAL_TRANSFER_IN', 'EXTERNAL_TRANSFER_OUT', "
        "'TOKEN_MIGRATION_IN', 'TOKEN_MIGRATION_OUT') LIMIT 1"
    ).first()
    if existing is not None:
        raise RuntimeError(
            "0009 downgrade reddedildi: yeni transfer semantiğine bağlı kayıtlar var; "
            "veri kaybını önlemek için önce bu kayıtları açıkça kaldırın."
        )


def upgrade() -> None:
    bind = op.get_bind()
    _guard_upgrade(bind)
    _sqlite_fk_off(bind)

    _create_transactions_table("portfolio_transactions_0009_new", transfer_semantics=True)
    op.execute(
        sa.text(
            "INSERT INTO portfolio_transactions_0009_new "
            f"({_COLUMNS}) SELECT {_COLUMNS} FROM portfolio_transactions"
        )
    )
    op.drop_table("portfolio_transactions")
    op.rename_table("portfolio_transactions_0009_new", "portfolio_transactions")
    _create_indexes()
    _assert_fk_clean(bind)


def downgrade() -> None:
    bind = op.get_bind()
    _assert_fk_clean(bind)
    _guard_downgrade(bind)
    _sqlite_fk_off(bind)

    _create_transactions_table("portfolio_transactions_0009_old", transfer_semantics=False)
    op.execute(
        sa.text(
            "INSERT INTO portfolio_transactions_0009_old "
            f"({_COLUMNS}) SELECT {_COLUMNS} FROM portfolio_transactions"
        )
    )
    op.drop_table("portfolio_transactions")
    op.rename_table("portfolio_transactions_0009_old", "portfolio_transactions")
    _create_indexes()
    _assert_fk_clean(bind)
