"""Privacy-safe audit persistence helpers for broker imports.

The audit classes deliberately accept only already-redacted row attributes.
Raw CSV content, ``User ID`` values and raw wallet/campaign references must
never be passed here; callers supply masked labels and hashes only.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ImportBatch, ImportCandidateMatch, ImportSourceRow
from app.services.portfolio import PortfolioValidationError

_MAX_SHORT = 255


def _optional_text(value: str | None, limit: int = _MAX_SHORT) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(str(value).split())
    return cleaned[:limit] if cleaned else None


def _safe_file_name(value: str | None) -> str | None:
    if value is None:
        return None
    basename = str(value).replace("\\", "/").rsplit("/", 1)[-1]
    return _optional_text(basename)


def _string_list(values: Iterable[Any] | None) -> list[str]:
    if values is None:
        return []
    return [str(value) for value in values if value is not None]


def create_import_batch(
    session: Session,
    *,
    broker: str,
    format_type: str,
    file_hash: str,
    status: str,
    file_name: str | None = None,
    file_size: int = 0,
    total_rows: int = 0,
    created_count: int = 0,
    skipped_count: int = 0,
    error_count: int = 0,
    pending_count: int = 0,
    summary: Mapping[str, Any] | None = None,
    completed_at: datetime | None = None,
) -> ImportBatch:
    """Create one import batch audit row without touching raw source data."""
    normalized_broker = broker.strip().upper()
    if normalized_broker not in {"IBKR", "BINANCE"}:
        raise PortfolioValidationError(f"Bilinmeyen içe aktarma kaynağı: {broker!r}")
    if len(file_hash) != 64:
        raise PortfolioValidationError("Dosya hash'i 64 karakter olmalıdır.")
    batch = ImportBatch(
        broker=normalized_broker,
        format_type=(format_type or "unknown")[:32],
        file_hash=file_hash,
        file_name=_safe_file_name(file_name),
        file_size=max(int(file_size), 0),
        status=status,
        total_rows=max(int(total_rows), 0),
        created_count=max(int(created_count), 0),
        skipped_count=max(int(skipped_count), 0),
        error_count=max(int(error_count), 0),
        pending_count=max(int(pending_count), 0),
        summary_json=dict(summary or {}),
        completed_at=completed_at,
    )
    session.add(batch)
    session.flush()
    return batch


def _new_import_source_row(
    batch_id: int,
    *,
    source_index: int,
    status: str,
    action: str,
    source_line: int | None = None,
    source_account: str | None = None,
    operation: str | None = None,
    coin: str | None = None,
    change_text: str | None = None,
    remark_masked: str | None = None,
    source_ref_hash: str | None = None,
    identity_strength: str | None = None,
    classification: str | None = None,
    ledger_effect: str | None = None,
    decision_codes: Iterable[str] | None = None,
    warnings: Iterable[str] | None = None,
    errors: Iterable[str] | None = None,
    operation_known: bool | None = None,
    source_event_candidate_key: str | None = None,
    event_group_id: str | None = None,
    duplicate_kind: str | None = None,
    transaction_id: int | None = None,
) -> ImportSourceRow:
    if source_index < 0:
        raise PortfolioValidationError("Kaynak satır indeksi negatif olamaz.")
    return ImportSourceRow(
        batch_id=batch_id,
        source_index=source_index,
        source_line=source_line,
        source_account=_optional_text(source_account, 120),
        operation=_optional_text(operation, 80),
        coin=_optional_text(coin, 32),
        change_text=_optional_text(change_text, 64),
        remark_masked=_optional_text(remark_masked, _MAX_SHORT),
        source_ref_hash=_optional_text(source_ref_hash, 64),
        identity_strength=_optional_text(identity_strength, 32),
        classification=_optional_text(classification, 32),
        ledger_effect=_optional_text(ledger_effect, 32),
        status=status,
        decision_codes=_string_list(decision_codes),
        warnings=_string_list(warnings),
        errors=_string_list(errors),
        operation_known=operation_known,
        source_event_candidate_key=_optional_text(source_event_candidate_key, 64),
        event_group_id=_optional_text(event_group_id, 64),
        duplicate_kind=_optional_text(duplicate_kind, 32),
        action=action,
        transaction_id=transaction_id,
    )


def add_import_source_row(
    session: Session,
    batch: ImportBatch,
    **fields: Any,
) -> ImportSourceRow:
    """Persist one preserved source row using masked/hash-only fields."""
    row = _new_import_source_row(batch.id, **fields)
    session.add(row)
    session.flush()
    return row


def add_import_source_rows(
    session: Session,
    batch: ImportBatch,
    rows: Iterable[Mapping[str, Any]],
) -> list[ImportSourceRow]:
    """Persist source rows in one bulk flush within the caller's transaction."""
    items = [_new_import_source_row(batch.id, **dict(row)) for row in rows]
    session.add_all(items)
    session.flush()
    return items


def add_import_candidate_matches(
    session: Session,
    batch: ImportBatch,
    matches: Iterable[Mapping[str, Any]],
) -> list[ImportCandidateMatch]:
    """Persist privacy-safe candidate match audit rows inside the caller transaction."""
    items: list[ImportCandidateMatch] = []
    for raw in matches:
        spec = dict(raw)
        candidate_key = str(spec.get("candidate_key") or "")
        if len(candidate_key) != 64:
            raise PortfolioValidationError("Aday eşleşme anahtarı 64 karakter olmalıdır.")
        raw_source_rows = list(spec.get("source_rows") or [])
        try:
            source_rows = [int(value) for value in raw_source_rows]
        except (TypeError, ValueError) as exc:
            raise PortfolioValidationError(
                "Aday eşleşme source_rows indeksleri tam sayı olmalıdır."
            ) from exc
        if any(value < 0 for value in source_rows):
            raise PortfolioValidationError(
                "Aday eşleşme source_rows indeksleri negatif olamaz."
            )
        if len(set(source_rows)) != len(source_rows):
            raise PortfolioValidationError(
                "Aday eşleşme source_rows indeksleri tekrar edemez."
            )
        if source_rows:
            pending_indexes = set(
                session.scalars(
                    select(ImportSourceRow.source_index).where(
                        ImportSourceRow.batch_id == batch.id,
                        ImportSourceRow.source_index.in_(source_rows),
                        ImportSourceRow.action == "pending",
                    )
                ).all()
            )
            if pending_indexes != set(source_rows):
                raise PortfolioValidationError(
                    "Aday eşleşme source_rows indeksleri aynı batch'in pending audit "
                    "satırlarına karşılık gelmelidir."
                )
        details = dict(spec.get("details") or {})
        items.append(
            ImportCandidateMatch(
                batch_id=batch.id,
                candidate_key=candidate_key,
                event_group_id=_optional_text(spec.get("event_group_id"), 64),
                kind=_optional_text(str(spec.get("kind") or "unknown"), 64) or "unknown",
                status=_optional_text(str(spec.get("status") or "UNRESOLVED_DECISION"), 64)
                or "UNRESOLVED_DECISION",
                coin=_optional_text(spec.get("coin"), 32),
                principal_quantity=_optional_text(spec.get("principal_quantity"), 64),
                settlement_quantity=_optional_text(spec.get("settlement_quantity"), 64),
                yield_quantity=_optional_text(spec.get("yield_quantity"), 64),
                source_rows=source_rows,
                details=details,
            )
        )
    session.add_all(items)
    session.flush()
    return items
