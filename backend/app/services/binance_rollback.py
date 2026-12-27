"""Safe rollback of one Binance import batch (caller owns the transaction)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import delete, inspect, select, text
from sqlalchemy.orm import Session

from app.db.models import (
    ImportBatch,
    ImportCandidateMatch,
    ImportSourceRow,
    Instrument,
    PortfolioTransaction,
)
from app.portfolio_constants import CRYPTO_EXCHANGE
from app.services.portfolio import PortfolioValidationError


class BinanceRollbackError(PortfolioValidationError):
    """Raised when a batch cannot be rolled back safely."""


def _instrument_reference_count(session: Session, instrument_id: int) -> int:
    inspector = inspect(session.get_bind())
    total = 0
    for table_name in inspector.get_table_names():
        if table_name == "instruments":
            continue
        for fk in inspector.get_foreign_keys(table_name):
            if fk.get("referred_table") != "instruments":
                continue
            constrained = fk.get("constrained_columns") or []
            if len(constrained) != 1:
                continue
            column = str(constrained[0]).replace('"', '""')
            table = table_name.replace('"', '""')
            total += int(
                session.execute(
                    text(f'SELECT COUNT(*) FROM "{table}" WHERE "{column}" = :instrument_id'),
                    {"instrument_id": instrument_id},
                ).scalar_one()
            )
    return total


def rollback_binance_batch(
    session: Session,
    *,
    batch_id: int,
    file_hash: str,
    created_instrument_ids: Iterable[int] | None = None,
) -> dict[str, Any]:
    """Delete exactly one Binance import and its orphaned crypto instruments.

    Caller owns commit/rollback. Refuses when the batch, hash, row counts or
    transaction ownership do not match, so unrelated ledger/IBKR data cannot be
    touched.
    """
    batch = session.get(ImportBatch, batch_id)
    if batch is None:
        raise BinanceRollbackError(f"Import batch bulunamadı: {batch_id}")
    if batch.broker != "BINANCE":
        raise BinanceRollbackError("Yalnızca BINANCE batch rollback'i desteklenir.")
    if batch.file_hash.lower() != file_hash.lower():
        raise BinanceRollbackError("Batch file_hash beklenen değerle uyuşmuyor.")
    if batch.status not in {"partial", "committed"}:
        raise BinanceRollbackError(
            f"Rollback için batch durumu uygun değil: {batch.status!r}"
        )
    batch_file_hash = batch.file_hash

    source_row_count = len(
        session.scalars(
            select(ImportSourceRow.id).where(ImportSourceRow.batch_id == batch.id)
        ).all()
    )
    match_count = len(
        session.scalars(
            select(ImportCandidateMatch.id).where(ImportCandidateMatch.batch_id == batch.id)
        ).all()
    )
    linked_tx_ids = {
        int(tx_id)
        for tx_id in session.scalars(
            select(ImportSourceRow.transaction_id).where(
                ImportSourceRow.batch_id == batch.id,
                ImportSourceRow.transaction_id.is_not(None),
            )
        ).all()
        if tx_id is not None
    }
    note_prefix = f"Binance import {batch.file_hash[:8]} |"
    note_tx_ids = {
        int(tx_id)
        for tx_id in session.scalars(
            select(PortfolioTransaction.id).where(
                PortfolioTransaction.note.like(f"{note_prefix}%")
            )
        ).all()
    }
    batch_tx_ids = sorted(linked_tx_ids | note_tx_ids)
    if len(batch_tx_ids) != int(batch.created_count):
        raise BinanceRollbackError(
            "Batch'e ait transaction sayısı created_count ile uyuşmuyor: "
            f"{len(batch_tx_ids)} != {batch.created_count}"
        )
    if batch_tx_ids:
        foreign_refs = {
            int(tx_id)
            for tx_id in session.scalars(
                select(ImportSourceRow.transaction_id).where(
                    ImportSourceRow.batch_id != batch.id,
                    ImportSourceRow.transaction_id.in_(batch_tx_ids),
                )
            ).all()
            if tx_id is not None
        }
        if foreign_refs:
            raise BinanceRollbackError(
                "Batch transaction'ları başka bir batch audit kaydı tarafından referans ediliyor."
            )

    if created_instrument_ids is not None:
        candidate_instrument_ids = {int(value) for value in created_instrument_ids}
    else:
        candidate_instrument_ids = set()
        if batch_tx_ids:
            for tx in session.scalars(
                select(PortfolioTransaction).where(PortfolioTransaction.id.in_(batch_tx_ids))
            ).all():
                for instrument_id in (
                    tx.instrument_id,
                    tx.secondary_instrument_id,
                    tx.fee_instrument_id,
                ):
                    if instrument_id is not None:
                        candidate_instrument_ids.add(int(instrument_id))
        if candidate_instrument_ids:
            candidate_instrument_ids = {
                int(instrument_id)
                for instrument_id in session.scalars(
                    select(Instrument.id).where(
                        Instrument.id.in_(sorted(candidate_instrument_ids)),
                        Instrument.exchange == CRYPTO_EXCHANGE,
                    )
                ).all()
            }

    session.execute(
        delete(ImportSourceRow).where(ImportSourceRow.batch_id == batch.id),
        execution_options={"synchronize_session": False},
    )
    session.execute(
        delete(ImportCandidateMatch).where(ImportCandidateMatch.batch_id == batch.id),
        execution_options={"synchronize_session": False},
    )
    if batch_tx_ids:
        session.execute(
            delete(PortfolioTransaction).where(PortfolioTransaction.id.in_(batch_tx_ids)),
            execution_options={"synchronize_session": False},
        )
    session.execute(
        delete(ImportBatch).where(ImportBatch.id == batch.id),
        execution_options={"synchronize_session": False},
    )
    session.flush()

    deleted_instrument_ids: list[int] = []
    kept_instrument_ids: list[int] = []
    for instrument_id in sorted(candidate_instrument_ids):
        instrument = session.get(Instrument, instrument_id)
        if instrument is None:
            continue
        if _instrument_reference_count(session, instrument_id) == 0:
            session.delete(instrument)
            deleted_instrument_ids.append(instrument_id)
        else:
            kept_instrument_ids.append(instrument_id)
    session.flush()

    return {
        "batch_id": batch_id,
        "file_hash": batch_file_hash,
        "deleted_source_rows": source_row_count,
        "deleted_candidate_matches": match_count,
        "deleted_transaction_count": len(batch_tx_ids),
        "deleted_transaction_ids": batch_tx_ids,
        "deleted_instrument_ids": deleted_instrument_ids,
        "kept_instrument_ids": kept_instrument_ids,
    }
