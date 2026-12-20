"""portfolio ledger, manual assets and fx rates

Revision ID: 0005_portfolio_ledger
Revises: 0004_multi_timeframe_bars
Create Date: 2026-12-20 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0005_portfolio_ledger"
down_revision: str | Sequence[str] | None = "0004_multi_timeframe_bars"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CURRENCIES = "('TRY', 'USD', 'EUR')"
_ACCOUNT_TYPES = "('broker', 'bank', 'crypto', 'manual', 'other')"
_MANUAL_ASSET_TYPES = "('gold', 'ppf', 'other')"
_TRANSACTION_TYPES = "('BUY', 'SELL', 'DEPOSIT', 'WITHDRAWAL', 'FEE', 'DIVIDEND', 'TRANSFER')"


def upgrade() -> None:
    op.create_table(
        "manual_assets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("asset_type", sa.String(length=20), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False, server_default="adet"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_manual_assets"),
        sa.UniqueConstraint("symbol", name="uq_manual_assets_symbol"),
        sa.CheckConstraint(f"asset_type IN {_MANUAL_ASSET_TYPES}", name="asset_type"),
        sa.CheckConstraint(f"currency IN {_CURRENCIES}", name="currency"),
    )

    op.create_table(
        "portfolio_accounts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("broker", sa.String(length=120), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("account_type", sa.String(length=20), nullable=False, server_default="manual"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_portfolio_accounts"),
        sa.UniqueConstraint("name", name="uq_portfolio_accounts_name"),
        sa.CheckConstraint(f"currency IN {_CURRENCIES}", name="currency"),
        sa.CheckConstraint(f"account_type IN {_ACCOUNT_TYPES}", name="account_type"),
    )

    op.create_table(
        "fx_rates",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("base_currency", sa.String(length=3), nullable=False),
        sa.Column("quote_currency", sa.String(length=3), nullable=False),
        sa.Column("rate", sa.BigInteger(), nullable=False),
        sa.Column("as_of_date", sa.Date(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_fx_rates"),
        sa.UniqueConstraint(
            "base_currency", "quote_currency", "as_of_date", name="uq_fx_rates_pair_date"
        ),
        sa.CheckConstraint(f"base_currency IN {_CURRENCIES}", name="base_currency"),
        sa.CheckConstraint(f"quote_currency IN {_CURRENCIES}", name="quote_currency"),
        sa.CheckConstraint("base_currency != quote_currency", name="distinct_currencies"),
        sa.CheckConstraint("rate > 0", name="rate_positive"),
    )
    op.create_index(
        "ix_fx_rates_pair_date",
        "fx_rates",
        ["base_currency", "quote_currency", "as_of_date"],
    )

    op.create_table(
        "manual_asset_valuations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("manual_asset_id", sa.Integer(), nullable=False),
        sa.Column("valuation_date", sa.Date(), nullable=False),
        sa.Column("unit_price", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False, server_default="manual"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_manual_asset_valuations"),
        sa.ForeignKeyConstraint(
            ["manual_asset_id"],
            ["manual_assets.id"],
            name="fk_manual_asset_valuations_manual_asset_id_manual_assets",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "manual_asset_id", "valuation_date", name="uq_manual_asset_valuations_asset_date"
        ),
        sa.CheckConstraint("unit_price > 0", name="unit_price_positive"),
        sa.CheckConstraint("source = 'manual'", name="source_manual_only"),
    )
    op.create_index(
        "ix_manual_asset_valuations_asset_date",
        "manual_asset_valuations",
        ["manual_asset_id", "valuation_date"],
    )

    op.create_table(
        "portfolio_transactions",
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
        sa.PrimaryKeyConstraint("id", name="pk_portfolio_transactions"),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["portfolio_accounts.id"],
            name="fk_portfolio_transactions_account_id_portfolio_accounts",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
            name="fk_portfolio_transactions_instrument_id_instruments",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["manual_asset_id"],
            ["manual_assets.id"],
            name="fk_portfolio_transactions_manual_asset_id_manual_assets",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["transfer_account_id"],
            ["portfolio_accounts.id"],
            name="fk_portfolio_transactions_transfer_account_id_portfolio_accounts",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(f"transaction_type IN {_TRANSACTION_TYPES}", name="transaction_type"),
        sa.CheckConstraint(f"currency IN {_CURRENCIES}", name="currency"),
        sa.CheckConstraint("quantity > 0", name="quantity_positive"),
        sa.CheckConstraint("unit_price > 0", name="unit_price_positive"),
        sa.CheckConstraint("fee >= 0", name="fee_non_negative"),
        sa.CheckConstraint("fx_rate > 0", name="fx_rate_positive"),
        sa.CheckConstraint(
            "NOT (instrument_id IS NOT NULL AND manual_asset_id IS NOT NULL)",
            name="single_asset_reference",
        ),
        sa.CheckConstraint(
            "transaction_type NOT IN ('BUY', 'SELL') "
            "OR instrument_id IS NOT NULL OR manual_asset_id IS NOT NULL",
            name="asset_required_for_trade",
        ),
        sa.CheckConstraint(
            "transaction_type IN ('BUY', 'SELL', 'DIVIDEND') "
            "OR (instrument_id IS NULL AND manual_asset_id IS NULL)",
            name="asset_only_for_asset_types",
        ),
        sa.CheckConstraint(
            "fee = 0 OR transaction_type IN ('BUY', 'SELL', 'DIVIDEND')",
            name="fee_only_for_asset_types",
        ),
        sa.CheckConstraint(
            "(transaction_type = 'TRANSFER' AND transfer_account_id IS NOT NULL) "
            "OR (transaction_type != 'TRANSFER' AND transfer_account_id IS NULL)",
            name="transfer_account_consistency",
        ),
        sa.CheckConstraint(
            "transfer_account_id IS NULL OR transfer_account_id != account_id",
            name="transfer_distinct_accounts",
        ),
    )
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


def downgrade() -> None:
    op.drop_index("ix_portfolio_transactions_executed_id", table_name="portfolio_transactions")
    op.drop_index("ix_portfolio_transactions_account_executed", table_name="portfolio_transactions")
    op.drop_index("ix_portfolio_transactions_fingerprint", table_name="portfolio_transactions")
    op.drop_table("portfolio_transactions")
    op.drop_index("ix_manual_asset_valuations_asset_date", table_name="manual_asset_valuations")
    op.drop_table("manual_asset_valuations")
    op.drop_index("ix_fx_rates_pair_date", table_name="fx_rates")
    op.drop_table("fx_rates")
    op.drop_table("portfolio_accounts")
    op.drop_table("manual_assets")
