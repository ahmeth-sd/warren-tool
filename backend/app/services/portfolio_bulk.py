"""Bulk portfolio import validation and persistence.

The caller owns the SQLAlchemy transaction.  This service validates every
candidate before issuing any DML, replays the ledger once, and writes the
transactions plus privacy-safe import audit rows inside the active transaction.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.time import utc_now_naive
from app.db.models import ImportBatch, PortfolioTransaction
from app.services import import_audit
from app.services import portfolio as portfolio_service
from app.services.portfolio import (
    PortfolioConflictError,
    TransactionInput,
    TransactionValidationContext,
)


@dataclass(frozen=True, slots=True)
class BulkTransactionCandidate:
    source_index: int
    payload: TransactionInput
    allow_duplicate: bool = False
    # Additional source rows (e.g. both legs of Small Asset Exchange, trade
    # fee/spend/revenue rows) linked to the same created transaction.
    related_source_indexes: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class BulkImportPlan:
    broker: str
    format_type: str
    file_hash: str
    file_name: str | None
    file_size: int
    total_rows: int
    skipped_count: int
    summary: Mapping[str, Any]
    candidates: Sequence[BulkTransactionCandidate]
    source_rows: Sequence[Mapping[str, Any]]
    pending_count: int = 0
    batch_status: str = "committed"
    candidate_matches: Sequence[Mapping[str, Any]] = ()


@dataclass(frozen=True, slots=True)
class BulkImportResult:
    created_ids: tuple[int, ...]
    created_by_index: Mapping[int, int]
    batch: ImportBatch


def commit_import_plan(session: Session, plan: BulkImportPlan) -> BulkImportResult:
    """Validate and persist one import plan without committing the session."""
    instruments = portfolio_service._load_instruments(session)  # noqa: SLF001
    accounts = {account.id: account for account in portfolio_service.list_accounts(session)}
    manual_assets = portfolio_service._load_manual_assets_map(session)  # noqa: SLF001
    existing_transactions = list(session.scalars(select(PortfolioTransaction)).all())
    validation_context = TransactionValidationContext(
        accounts=accounts,
        instruments=instruments,
        manual_assets=manual_assets,
        fingerprints={tx.fingerprint for tx in existing_transactions},
    )

    ordered_candidates = [
        candidate
        for _position, candidate in sorted(
            enumerate(plan.candidates),
            key=lambda item: (
                item[1].payload.executed_at,
                item[1].source_index,
                item[0],
            ),
        )
    ]
    prepared: list[tuple[BulkTransactionCandidate, dict[str, Any], str]] = []
    for candidate in ordered_candidates:
        try:
            values, fingerprint = portfolio_service._validate_transaction_payload(  # noqa: SLF001
                session,
                candidate.payload,
                existing_tx_id=None,
                allow_duplicate=candidate.allow_duplicate,
                replay=False,
                validation_context=validation_context,
            )
        except PortfolioConflictError as exc:
            raise PortfolioConflictError(
                "Mükerrer kayıt nedeniyle aktarım iptal edildi (hiçbir işlem yazılmadı): "
                f"Satır {candidate.source_index}: {exc}"
            ) from exc
        validation_context.fingerprints.add(fingerprint)
        prepared.append((candidate, values, fingerprint))

    existing_ledger = [
        portfolio_service._to_ledger_transaction(tx)  # noqa: SLF001
        for tx in existing_transactions
    ]
    candidate_ledger = [
        portfolio_service._ledger_candidate_from_values(values, None)  # noqa: SLF001
        for _candidate, values, _fingerprint in prepared
    ]
    portfolio_service._replay_ledger(  # noqa: SLF001
        session,
        [*existing_ledger, *candidate_ledger],
        accounts,
        instruments,
        manual_assets,
    )

    transactions = [
        PortfolioTransaction(fingerprint=fingerprint, **values)
        for _candidate, values, fingerprint in prepared
    ]
    session.add_all(transactions)
    session.flush()

    created_ids = tuple(transaction.id for transaction in transactions)
    created_by_index: dict[int, int] = {}
    for candidate, transaction in zip(ordered_candidates, transactions, strict=True):
        created_by_index.setdefault(candidate.source_index, transaction.id)
        for related_index in candidate.related_source_indexes:
            created_by_index[related_index] = transaction.id

    batch = import_audit.create_import_batch(
        session,
        broker=plan.broker,
        format_type=plan.format_type,
        file_hash=plan.file_hash,
        file_name=plan.file_name,
        file_size=plan.file_size,
        status=plan.batch_status,
        total_rows=plan.total_rows,
        created_count=len(created_ids),
        skipped_count=plan.skipped_count,
        error_count=0,
        pending_count=plan.pending_count,
        summary=plan.summary,
        completed_at=utc_now_naive(),
    )
    source_rows: list[dict[str, Any]] = []
    for spec in plan.source_rows:
        row = dict(spec)
        row["transaction_id"] = created_by_index.get(int(row["source_index"]))
        source_rows.append(row)
    import_audit.add_import_source_rows(session, batch, source_rows)
    if plan.candidate_matches:
        import_audit.add_import_candidate_matches(session, batch, plan.candidate_matches)
    return BulkImportResult(
        created_ids=created_ids,
        created_by_index=created_by_index,
        batch=batch,
    )
