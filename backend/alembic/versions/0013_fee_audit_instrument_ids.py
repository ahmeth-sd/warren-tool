"""M10.1 fee audit backfill: add instrument_id to legacy fee audits

Revision ID: 0013_fee_audit_instrument_ids
Revises: 0012_binance_ledger_integrity
Create Date: 2026-12-27 00:00:00.000000

"""

import json
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0013_fee_audit_instrument_ids"
down_revision: str | Sequence[str] | None = "0012_binance_ledger_integrity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _resolve_instrument_ids(bind: sa.engine.Connection) -> dict[str, int]:
    rows = bind.execute(
        sa.text(
            "SELECT id, symbol, asset_type, exchange, currency FROM instruments"
        )
    ).all()
    candidates: dict[str, list[tuple[int, str, str, str]]] = {}
    for instrument_id, symbol, asset_type, exchange, currency in rows:
        candidates.setdefault(str(symbol).upper(), []).append(
            (int(instrument_id), str(asset_type), str(exchange), str(currency))
        )
    resolved: dict[str, int] = {}
    for symbol, entries in candidates.items():
        crypto_usd = [
            entry
            for entry in entries
            if entry[1] == "crypto" and entry[2] == "CRYPTO" and entry[3] == "USD"
        ]
        if len(crypto_usd) == 1:
            resolved[symbol] = crypto_usd[0][0]
        elif len(entries) == 1:
            resolved[symbol] = entries[0][0]
    return resolved


def _load_audits(raw: object) -> list[object] | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            return None
    else:
        value = raw
    return value if isinstance(value, list) else None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    lookup = _resolve_instrument_ids(bind)
    rows = bind.execute(
        sa.text(
            "SELECT id, fee_audit_json FROM portfolio_transactions "
            "WHERE fee_audit_json IS NOT NULL"
        )
    ).all()
    for tx_id, raw in rows:
        audits = _load_audits(raw)
        if audits is None:
            continue
        changed = False
        updated: list[object] = []
        for audit in audits:
            if not isinstance(audit, dict):
                updated.append(audit)
                continue
            entry = dict(audit)
            if entry.get("instrument_id") is None:
                symbol = str(entry.get("symbol") or "").upper()
                instrument_id = lookup.get(symbol)
                if instrument_id is None:
                    raise RuntimeError(
                        "0013 upgrade reddedildi: fee audit varlığı enstrümana "
                        f"çözümlenemedi ({symbol!r})."
                    )
                entry["instrument_id"] = instrument_id
                changed = True
            updated.append(entry)
        if changed:
            bind.execute(
                sa.text(
                    "UPDATE portfolio_transactions SET fee_audit_json = :audits "
                    "WHERE id = :tx_id"
                ),
                {"audits": json.dumps(updated), "tx_id": int(tx_id)},
            )
    violations = bind.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"Migration sonrası foreign_key_check ihlali: {violations[:5]}")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    rows = bind.execute(
        sa.text(
            "SELECT id, fee_audit_json FROM portfolio_transactions "
            "WHERE fee_audit_json IS NOT NULL"
        )
    ).all()
    for tx_id, raw in rows:
        audits = _load_audits(raw)
        if audits is None:
            continue
        changed = False
        updated: list[object] = []
        for audit in audits:
            if not isinstance(audit, dict):
                updated.append(audit)
                continue
            entry = dict(audit)
            if "instrument_id" in entry:
                entry.pop("instrument_id")
                changed = True
            updated.append(entry)
        if changed:
            bind.execute(
                sa.text(
                    "UPDATE portfolio_transactions SET fee_audit_json = :audits "
                    "WHERE id = :tx_id"
                ),
                {"audits": json.dumps(updated), "tx_id": int(tx_id)},
            )
