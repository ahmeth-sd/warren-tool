"""M10.1 Binance ledger integrity: PEG assumption and fee audit columns.

Revision ID: 0012_binance_ledger_integrity
Revises: 0011_pending_audit_candidates
Create Date: 2026-12-27 00:00:00.000000

"""

import json
from collections.abc import Sequence
from decimal import Decimal

import sqlalchemy as sa

from alembic import op

revision: str = "0012_binance_ledger_integrity"
down_revision: str | Sequence[str] | None = "0011_pending_audit_candidates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _backfill_fee_audits(bind: sa.engine.Connection) -> None:
    rows = bind.execute(
        sa.text(
            "SELECT s.transaction_id, s.coin, s.change_text, "
            "pi.symbol AS primary_symbol, si.symbol AS secondary_symbol "
            "FROM import_source_rows s "
            "JOIN portfolio_transactions t ON t.id = s.transaction_id "
            "LEFT JOIN instruments pi ON pi.id = t.instrument_id "
            "LEFT JOIN instruments si ON si.id = t.secondary_instrument_id "
            "WHERE s.operation = 'Transaction Fee' AND s.transaction_id IS NOT NULL "
            "AND s.coin IS NOT NULL AND s.change_text IS NOT NULL"
        )
    ).all()
    by_tx: dict[int, list[dict[str, str]]] = {}
    for tx_id, coin, change_text, primary_symbol, secondary_symbol in rows:
        try:
            quantity = abs(Decimal(str(change_text)))
        except Exception:  # noqa: BLE001 - legacy malformed audit row is left untouched
            continue
        if quantity <= 0:
            continue
        coin_upper = str(coin).upper()
        primary_upper = str(primary_symbol or "").upper()
        secondary_upper = str(secondary_symbol or "").upper()
        if coin_upper == primary_upper:
            treatment = "netted_base"
        elif coin_upper == secondary_upper:
            treatment = "netted_settlement"
        else:
            treatment = "separate_fee"
        by_tx.setdefault(int(tx_id), []).append(
            {
                "symbol": coin_upper,
                "quantity": format(quantity.normalize(), "f"),
                "treatment": treatment,
            }
        )
    for tx_id, audits in by_tx.items():
        bind.execute(
            sa.text("UPDATE portfolio_transactions SET fee_audit_json = :audits WHERE id = :tx_id"),
            {"audits": json.dumps(audits), "tx_id": tx_id},
        )


def upgrade() -> None:
    bind = op.get_bind()
    op.add_column(
        "portfolio_transactions",
        sa.Column("settlement_conversion_method", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "portfolio_transactions",
        sa.Column("fee_audit_json", sa.JSON(), nullable=True),
    )

    if bind.dialect.name == "sqlite":
        bind.execute(
            sa.text(
                "UPDATE portfolio_transactions "
                "SET settlement_conversion_method = 'PEG_ASSUMPTION' "
                "WHERE transaction_type IN ('BUY', 'SELL') "
                "AND secondary_instrument_id IS NOT NULL "
                "AND secondary_quantity IS NOT NULL "
                "AND EXISTS ("
                "SELECT 1 FROM instruments "
                "WHERE instruments.id = portfolio_transactions.secondary_instrument_id "
                "AND instruments.symbol = 'USDT' AND instruments.currency = 'USD'"
                ")"
            )
        )
        _backfill_fee_audits(bind)

    violations = (
        bind.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
        if bind.dialect.name == "sqlite"
        else []
    )
    if violations:
        raise RuntimeError(f"Migration sonrası foreign_key_check ihlali: {violations[:5]}")


def downgrade() -> None:
    bind = op.get_bind()
    populated = bind.execute(
        sa.text(
            "SELECT 1 FROM portfolio_transactions "
            "WHERE settlement_conversion_method IS NOT NULL "
            "OR fee_audit_json IS NOT NULL LIMIT 1"
        )
    ).first()
    if populated is not None:
        raise RuntimeError(
            "0012 downgrade reddedildi: PEG_ASSUMPTION veya ücret audit verisi var; "
            "veri kaybını önlemek için önce bu alanları açıkça kaldırın."
        )
    op.drop_column("portfolio_transactions", "fee_audit_json")
    op.drop_column("portfolio_transactions", "settlement_conversion_method")
