"""Restrict PEG_ASSUMPTION backfill to canonical crypto USDT/USD instruments.

0012 backfilled PEG_ASSUMPTION for any BUY/SELL whose secondary instrument had
symbol='USDT' and currency='USD', without checking asset_type/exchange. This
corrective migration clears PEG_ASSUMPTION from every non-canonical record and
leaves canonical crypto USDT/USD (CRYPTO) records untouched.

Revision ID: 0014_restrict_peg_assumption
Revises: 0013_fee_audit_instrument_ids
Create Date: 2026-12-27 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0014_restrict_peg_assumption"
down_revision: str | Sequence[str] | None = "0013_fee_audit_instrument_ids"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CANONICAL_USDT_USD_SECONDARY = (
    "SELECT 1 FROM instruments "
    "WHERE instruments.id = portfolio_transactions.secondary_instrument_id "
    "AND instruments.symbol = 'USDT' "
    "AND instruments.currency = 'USD' "
    "AND instruments.asset_type = 'crypto' "
    "AND instruments.exchange = 'CRYPTO'"
)


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "UPDATE portfolio_transactions "
            "SET settlement_conversion_method = NULL "
            "WHERE settlement_conversion_method = 'PEG_ASSUMPTION' "
            "AND (secondary_instrument_id IS NULL "
            f"OR NOT EXISTS ({_CANONICAL_USDT_USD_SECONDARY}))"
        )
    )
    invalid_remaining = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM portfolio_transactions "
            "WHERE settlement_conversion_method = 'PEG_ASSUMPTION' "
            "AND (secondary_instrument_id IS NULL "
            f"OR NOT EXISTS ({_CANONICAL_USDT_USD_SECONDARY}))"
        )
    ).scalar_one()
    if invalid_remaining:
        raise RuntimeError(
            "0014 upgrade reddedildi: kanonik olmayan PEG_ASSUMPTION kaydı kaldı."
        )
    violations = (
        bind.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
        if bind.dialect.name == "sqlite"
        else []
    )
    if violations:
        raise RuntimeError(f"Migration sonrası foreign_key_check ihlali: {violations[:5]}")


def downgrade() -> None:
    # The correction removes an invalid accounting assumption. Downgrading must
    # not reintroduce PEG_ASSUMPTION on non-crypto or non-CRYPTO USDT/USD legs.
    pass
