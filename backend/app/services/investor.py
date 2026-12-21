"""Investor profile, optional decision journal and deterministic contextual prompts.

All persistence in this module is local SQLite only.  Nothing here calls the
market-data provider, the sync service or any LLM provider; contextual prompts
are derived deterministically from stored portfolio positions and decisions.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from app.core.time import utc_now_naive
from app.db.models import (
    DecisionEntry,
    DecisionRevision,
    Instrument,
    InvestorProfileRevision,
    InvestorSettings,
    ManualAsset,
    PromptDismissal,
)
from app.investor_constants import (
    DECISION_STATUSES,
    DECISION_TEXT_MAX_LENGTH,
    INVESTMENT_HORIZONS,
    LIQUIDITY_NEEDS,
    PROFILE_CHANGE_SOURCES,
    PROFILE_TEXT_MAX_LENGTH,
    PROMPT_ACTIONS,
    PROMPT_RULE_VERSION,
    PROMPT_SNOOZE_DAYS,
    PROMPT_TYPES,
    RISK_TOLERANCES,
)
from app.portfolio_constants import DEFAULT_DISPLAY_CURRENCY
from app.services.portfolio import build_portfolio_overview


class InvestorError(Exception):
    """Base error for investor profile and decision operations."""


class InvestorNotFoundError(InvestorError, LookupError):
    """Raised when a profile revision, decision, asset or active prompt is missing."""


class InvestorConflictError(InvestorError, ValueError):
    """Raised on closed-decision updates and stale prompt fingerprints."""


class InvestorValidationError(InvestorError, ValueError):
    """Raised when input fails business validation."""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _clean_required_text(value: str | None, label: str, max_length: int) -> str:
    text = (value or "").strip()
    if not text:
        raise InvestorValidationError(f"{label} zorunludur.")
    if len(text) > max_length:
        raise InvestorValidationError(f"{label} en fazla {max_length} karakter olabilir.")
    return text


def _clean_optional_text(value: str | None, label: str, max_length: int) -> str | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if len(text) > max_length:
        raise InvestorValidationError(f"{label} en fazla {max_length} karakter olabilir.")
    return text


def _commit_or_rollback(session: Session) -> None:
    try:
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        raise InvestorError("Kayıt veritabanına yazılamadı.") from exc


def compute_condition_fingerprint(
    prompt_type: str,
    target_key: str,
    state_fields: dict[str, Any],
) -> str:
    """Single deterministic helper for all contextual prompt condition fingerprints."""
    payload = {
        "rule_version": PROMPT_RULE_VERSION,
        "prompt_type": prompt_type,
        "target_key": target_key,
        "state": state_fields,
    }
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Investor profile (append-only revisions)
# ---------------------------------------------------------------------------


def get_current_profile(session: Session) -> InvestorProfileRevision | None:
    return session.scalars(
        select(InvestorProfileRevision)
        .order_by(InvestorProfileRevision.version_no.desc(), InvestorProfileRevision.id.desc())
        .limit(1)
    ).first()


def list_profile_revisions(session: Session) -> list[InvestorProfileRevision]:
    return list(
        session.scalars(
            select(InvestorProfileRevision).order_by(
                InvestorProfileRevision.version_no.desc(),
                InvestorProfileRevision.id.desc(),
            )
        ).all()
    )


def save_profile(
    session: Session,
    *,
    risk_tolerance: str,
    investment_horizon: str,
    liquidity_need: str,
    objectives: str | None = None,
    constraints: str | None = None,
    change_source: str = "manual_edit",
    change_note: str | None = None,
) -> InvestorProfileRevision:
    if risk_tolerance not in RISK_TOLERANCES:
        raise InvestorValidationError("Risk toleransı low, moderate veya high olmalıdır.")
    if investment_horizon not in INVESTMENT_HORIZONS:
        raise InvestorValidationError("Yatırım ufku short, medium veya long olmalıdır.")
    if liquidity_need not in LIQUIDITY_NEEDS:
        raise InvestorValidationError("Likidite ihtiyacı low, medium veya high olmalıdır.")
    if change_source not in PROFILE_CHANGE_SOURCES:
        raise InvestorValidationError("Profil değişiklik kaynağı geçersizdir.")

    cleaned_objectives = _clean_optional_text(objectives, "Hedefler", PROFILE_TEXT_MAX_LENGTH)
    cleaned_constraints = _clean_optional_text(constraints, "Kısıtlar", PROFILE_TEXT_MAX_LENGTH)
    cleaned_note = _clean_optional_text(change_note, "Değişiklik notu", PROFILE_TEXT_MAX_LENGTH)
    current_max = session.scalar(select(func.max(InvestorProfileRevision.version_no))) or 0
    revision = InvestorProfileRevision(
        version_no=int(current_max) + 1,
        risk_tolerance=risk_tolerance,
        investment_horizon=investment_horizon,
        liquidity_need=liquidity_need,
        objectives=cleaned_objectives,
        constraints=cleaned_constraints,
        change_source=change_source,
        change_note=cleaned_note,
    )
    session.add(revision)
    _commit_or_rollback(session)
    session.refresh(revision)
    return revision


# ---------------------------------------------------------------------------
# Optional decision journal (append-only revisions)
# ---------------------------------------------------------------------------


def _load_decision(session: Session, decision_id: int) -> DecisionEntry | None:
    return session.scalars(
        select(DecisionEntry)
        .where(DecisionEntry.id == decision_id)
        .options(
            selectinload(DecisionEntry.revisions),
            selectinload(DecisionEntry.instrument),
            selectinload(DecisionEntry.manual_asset),
        )
    ).first()


def list_decisions(session: Session, *, status: str | None = None) -> list[DecisionEntry]:
    if status is not None and status not in DECISION_STATUSES:
        raise InvestorValidationError("Karar durumu open veya closed olmalıdır.")
    query = (
        select(DecisionEntry)
        .options(
            selectinload(DecisionEntry.revisions),
            selectinload(DecisionEntry.instrument),
            selectinload(DecisionEntry.manual_asset),
        )
        .order_by(
            DecisionEntry.status.desc(),
            DecisionEntry.updated_at.desc(),
            DecisionEntry.id.desc(),
        )
    )
    if status is not None:
        query = query.where(DecisionEntry.status == status)
    return list(session.scalars(query).all())


def get_decision(session: Session, decision_id: int) -> DecisionEntry:
    entry = _load_decision(session, decision_id)
    if entry is None:
        raise InvestorNotFoundError(f"Karar kaydı bulunamadı: {decision_id}")
    return entry


def latest_decision_revision(entry: DecisionEntry) -> DecisionRevision:
    if not entry.revisions:
        raise InvestorError("Karar kaydının revizyonu bulunamadı.")
    return entry.revisions[-1]


def decision_target_label(entry: DecisionEntry) -> str:
    if entry.instrument is not None:
        return f"{entry.instrument.symbol} ({entry.instrument.name})"
    if entry.manual_asset is not None:
        return f"{entry.manual_asset.symbol} ({entry.manual_asset.name})"
    return "Portföy düzeyi"


def decision_target_kind(entry: DecisionEntry) -> str:
    if entry.instrument_id is not None:
        return "instrument"
    if entry.manual_asset_id is not None:
        return "manual_asset"
    return "portfolio"


def serialize_decision_revision(revision: DecisionRevision) -> dict[str, Any]:
    return {
        "id": revision.id,
        "decision_id": revision.decision_id,
        "version_no": revision.version_no,
        "thesis": revision.thesis,
        "expectation": revision.expectation,
        "review_date": revision.review_date,
        "change_type": revision.change_type,
        "change_reason": revision.change_reason,
        "created_at": revision.created_at,
    }


def serialize_decision(
    entry: DecisionEntry,
    *,
    include_revisions: bool = False,
) -> dict[str, Any]:
    latest = latest_decision_revision(entry)
    data: dict[str, Any] = {
        "id": entry.id,
        "instrument_id": entry.instrument_id,
        "manual_asset_id": entry.manual_asset_id,
        "target_kind": decision_target_kind(entry),
        "target_label": decision_target_label(entry),
        "status": entry.status,
        "thesis": latest.thesis,
        "expectation": latest.expectation,
        "review_date": latest.review_date,
        "version_no": latest.version_no,
        "change_type": latest.change_type,
        "change_reason": latest.change_reason,
        "created_at": entry.created_at,
        "updated_at": entry.updated_at,
    }
    if include_revisions:
        data["revisions"] = [serialize_decision_revision(revision) for revision in entry.revisions]
    return data


def _validate_decision_target(
    session: Session,
    instrument_id: int | None,
    manual_asset_id: int | None,
) -> None:
    if instrument_id is not None and manual_asset_id is not None:
        raise InvestorValidationError(
            "Bir karar kaydı en fazla bir enstrüman veya manuel varlığa bağlanabilir."
        )
    if instrument_id is not None and session.get(Instrument, instrument_id) is None:
        raise InvestorNotFoundError(f"Enstrüman bulunamadı: {instrument_id}")
    if manual_asset_id is not None and session.get(ManualAsset, manual_asset_id) is None:
        raise InvestorNotFoundError(f"Manuel varlık bulunamadı: {manual_asset_id}")


def create_decision(
    session: Session,
    *,
    instrument_id: int | None = None,
    manual_asset_id: int | None = None,
    thesis: str,
    expectation: str | None = None,
    review_date: date | None = None,
) -> DecisionEntry:
    _validate_decision_target(session, instrument_id, manual_asset_id)
    cleaned_thesis = _clean_required_text(thesis, "Gerekçe", DECISION_TEXT_MAX_LENGTH)
    cleaned_expectation = _clean_optional_text(expectation, "Beklenti", DECISION_TEXT_MAX_LENGTH)
    entry = DecisionEntry(
        instrument_id=instrument_id,
        manual_asset_id=manual_asset_id,
        status="open",
    )
    session.add(entry)
    try:
        session.flush()
        session.add(
            DecisionRevision(
                decision_id=entry.id,
                version_no=1,
                thesis=cleaned_thesis,
                expectation=cleaned_expectation,
                review_date=review_date,
                change_type="initial",
                change_reason=None,
            )
        )
        _commit_or_rollback(session)
    except InvestorError:
        session.rollback()
        raise
    except SQLAlchemyError as exc:
        session.rollback()
        raise InvestorError("Karar kaydı oluşturulamadı.") from exc
    return get_decision(session, entry.id)


def update_decision(
    session: Session,
    decision_id: int,
    *,
    thesis: str,
    expectation: str | None,
    review_date: date | None,
    change_type: str,
    change_reason: str,
) -> DecisionEntry:
    entry = get_decision(session, decision_id)
    if entry.status == "closed":
        raise InvestorConflictError(
            "Kapalı karar güncellenemez; aynı varlık için yeni bir karar kaydı oluşturun."
        )
    if change_type not in ("updated", "view_changed"):
        raise InvestorValidationError("Karar güncelleme türü updated veya view_changed olmalıdır.")
    cleaned_thesis = _clean_required_text(thesis, "Gerekçe", DECISION_TEXT_MAX_LENGTH)
    cleaned_expectation = _clean_optional_text(expectation, "Beklenti", DECISION_TEXT_MAX_LENGTH)
    cleaned_reason = _clean_required_text(
        change_reason, "Değişiklik nedeni", DECISION_TEXT_MAX_LENGTH
    )
    latest = latest_decision_revision(entry)
    entry.updated_at = utc_now_naive()
    session.add(
        DecisionRevision(
            decision_id=entry.id,
            version_no=latest.version_no + 1,
            thesis=cleaned_thesis,
            expectation=cleaned_expectation,
            review_date=review_date,
            change_type=change_type,
            change_reason=cleaned_reason,
        )
    )
    _commit_or_rollback(session)
    session.expire(entry, ["revisions"])
    return get_decision(session, decision_id)


def close_decision(
    session: Session,
    decision_id: int,
    *,
    change_reason: str | None = None,
) -> DecisionEntry:
    entry = get_decision(session, decision_id)
    if entry.status == "closed":
        raise InvestorConflictError("Karar kaydı zaten kapalı.")
    cleaned_reason = _clean_optional_text(change_reason, "Kapatma nedeni", DECISION_TEXT_MAX_LENGTH)
    latest = latest_decision_revision(entry)
    now = utc_now_naive()
    # The status update and the closing revision share one transaction; any
    # failure rolls both back together.
    entry.status = "closed"
    entry.updated_at = now
    session.add(
        DecisionRevision(
            decision_id=entry.id,
            version_no=latest.version_no + 1,
            thesis=latest.thesis,
            expectation=latest.expectation,
            review_date=latest.review_date,
            change_type="closed",
            change_reason=cleaned_reason,
        )
    )
    _commit_or_rollback(session)
    session.expire(entry, ["revisions"])
    return get_decision(session, decision_id)


# ---------------------------------------------------------------------------
# Preferences and contextual prompts
# ---------------------------------------------------------------------------


def prompts_enabled(session: Session) -> bool:
    settings = session.get(InvestorSettings, 1)
    return True if settings is None else settings.contextual_prompts_enabled


def set_prompts_enabled(session: Session, enabled: bool) -> InvestorSettings:
    settings = session.get(InvestorSettings, 1)
    now = utc_now_naive()
    if settings is None:
        settings = InvestorSettings(
            id=1,
            contextual_prompts_enabled=enabled,
            updated_at=now,
        )
        session.add(settings)
    else:
        settings.contextual_prompts_enabled = enabled
        settings.updated_at = now
    _commit_or_rollback(session)
    session.refresh(settings)
    return settings


def _latest_revision(entry: DecisionEntry) -> DecisionRevision | None:
    return entry.revisions[-1] if entry.revisions else None


def _load_prompt_dismissals(session: Session) -> dict[tuple[str, str], PromptDismissal]:
    rows = session.scalars(select(PromptDismissal)).all()
    return {(row.prompt_type, row.target_key): row for row in rows}


def _is_hidden(
    row: PromptDismissal | None,
    fingerprint: str,
    now: datetime,
) -> bool:
    if row is None:
        return False
    if row.action == "dismissed":
        return row.condition_fingerprint == fingerprint
    if row.action == "snoozed":
        return row.snoozed_until is not None and row.snoozed_until > now
    return False


def _load_entries_for_prompts(session: Session) -> list[DecisionEntry]:
    return list(
        session.scalars(
            select(DecisionEntry).options(
                selectinload(DecisionEntry.revisions),
                selectinload(DecisionEntry.instrument),
                selectinload(DecisionEntry.manual_asset),
            )
        ).all()
    )


def _decision_candidates(
    session: Session,
    entries: list[DecisionEntry],
    today: date,
) -> list[dict[str, Any]]:
    due: list[tuple[date, int, DecisionEntry]] = []
    for entry in entries:
        if entry.status != "open":
            continue
        latest = _latest_revision(entry)
        if latest is None or latest.review_date is None or latest.review_date > today:
            continue
        due.append((latest.review_date, entry.id, entry))
    due.sort(key=lambda item: (item[0], item[1]))

    candidates: list[dict[str, Any]] = []
    for _, _, entry in due:
        latest = _latest_revision(entry)
        assert latest is not None
        target_key = f"decision:{entry.id}"
        state = {
            "decision_id": entry.id,
            "version_no": latest.version_no,
            "status": entry.status,
            "review_date": latest.review_date.isoformat() if latest.review_date else None,
        }
        fingerprint = compute_condition_fingerprint("decision_review_due", target_key, state)
        label = decision_target_label(entry)
        candidates.append(
            {
                "prompt_type": "decision_review_due",
                "target_key": target_key,
                "condition_fingerprint": fingerprint,
                "title": "Karar gözden geçirme zamanı",
                "message": (
                    f"'{label}' için belirlediğiniz gözden geçirme tarihi geldi. "
                    "Görüşünüz değişti mi?"
                ),
                "target_kind": "decision",
                "target_label": label,
                "decision": {
                    "id": entry.id,
                    "thesis": latest.thesis,
                    "expectation": latest.expectation,
                    "review_date": latest.review_date,
                    "target_label": label,
                },
            }
        )
    return candidates


def _position_candidates(
    session: Session,
    entries: list[DecisionEntry],
) -> list[dict[str, Any]]:
    overview = build_portfolio_overview(session, DEFAULT_DISPLAY_CURRENCY)
    by_target: dict[tuple[str, int], list[DecisionEntry]] = {}
    for entry in entries:
        if entry.instrument_id is not None:
            by_target.setdefault(("instrument", entry.instrument_id), []).append(entry)
        elif entry.manual_asset_id is not None:
            by_target.setdefault(("manual_asset", entry.manual_asset_id), []).append(entry)

    positions = []
    for position in overview["positions"]:
        if position.get("quantity") is None or position["quantity"] <= 0:
            continue
        kind = position["asset_kind"]
        asset_id = (
            position["instrument_id"] if kind == "instrument" else position["manual_asset_id"]
        )
        if asset_id is None:
            continue
        positions.append((kind, int(asset_id), position))
    positions.sort(key=lambda item: (item[0], item[1]))

    candidates: list[dict[str, Any]] = []
    for kind, asset_id, position in positions:
        target_entries = by_target.get((kind, asset_id), [])
        if any(entry.status == "open" for entry in target_entries):
            continue
        latest_decision = (
            max(target_entries, key=lambda entry: entry.id) if target_entries else None
        )
        latest_revision = _latest_revision(latest_decision) if latest_decision else None
        target_key = f"{kind}:{asset_id}"
        state = {
            "asset_id": asset_id,
            "position_open": True,
            "open_decision_present": False,
            "latest_decision_id": latest_decision.id if latest_decision else None,
            "latest_decision_status": latest_decision.status if latest_decision else None,
            "latest_decision_version_no": (
                latest_revision.version_no if latest_revision is not None else None
            ),
        }
        fingerprint = compute_condition_fingerprint("new_position_rationale", target_key, state)
        symbol = str(position.get("symbol") or target_key)
        name = str(position.get("name") or symbol)
        label = f"{symbol} ({name})"
        candidates.append(
            {
                "prompt_type": "new_position_rationale",
                "target_key": target_key,
                "condition_fingerprint": fingerprint,
                "title": "Karar gerekçesi eklemek ister misiniz?",
                "message": (
                    f"'{label}' pozisyonunuz için açık bir karar kaydı yok. "
                    "Bu pozisyonu hangi gerekçeyle tuttuğunuzu not etmek ister misiniz?"
                ),
                "target_kind": kind,
                "target_label": label,
                "decision": None,
            }
        )
    return candidates


def _all_candidates(
    session: Session,
    now: datetime,
) -> list[dict[str, Any]]:
    entries = _load_entries_for_prompts(session)
    return _decision_candidates(session, entries, now.date()) + _position_candidates(
        session, entries
    )


def get_active_prompt(
    session: Session,
    *,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Return at most one active prompt, or ``None`` when hidden/disabled."""
    if not prompts_enabled(session):
        return None
    current_time = now or utc_now_naive()
    dismissals = _load_prompt_dismissals(session)
    for candidate in _all_candidates(session, current_time):
        row = dismissals.get((candidate["prompt_type"], candidate["target_key"]))
        if _is_hidden(row, candidate["condition_fingerprint"], current_time):
            continue
        return candidate
    return None


def _upsert_prompt_action(
    session: Session,
    *,
    prompt_type: str,
    target_key: str,
    condition_fingerprint: str,
    action: str,
    snoozed_until: datetime | None,
    now: datetime,
) -> PromptDismissal:
    if prompt_type not in PROMPT_TYPES:
        raise InvestorValidationError("Bağlamsal soru türü geçersizdir.")
    if action not in PROMPT_ACTIONS:
        raise InvestorValidationError("Bağlamsal soru işlemi geçersizdir.")
    candidates = _all_candidates(session, now)
    candidate = next(
        (
            item
            for item in candidates
            if item["prompt_type"] == prompt_type and item["target_key"] == target_key
        ),
        None,
    )
    if candidate is None:
        raise InvestorNotFoundError("Bağlamsal soru artık güncel değil.")
    if candidate["condition_fingerprint"] != condition_fingerprint:
        raise InvestorConflictError(
            "Bağlamsal sorunun koşulu değişti; güncel soruyu yeniden yükleyin."
        )
    row = session.scalars(
        select(PromptDismissal).where(
            PromptDismissal.prompt_type == prompt_type,
            PromptDismissal.target_key == target_key,
        )
    ).first()
    if row is None:
        row = PromptDismissal(
            prompt_type=prompt_type,
            target_key=target_key,
            condition_fingerprint=condition_fingerprint,
            action=action,
            snoozed_until=snoozed_until,
            updated_at=now,
        )
        session.add(row)
    else:
        row.condition_fingerprint = condition_fingerprint
        row.action = action
        row.snoozed_until = snoozed_until
        row.updated_at = now
    _commit_or_rollback(session)
    session.refresh(row)
    return row


def snooze_prompt(
    session: Session,
    *,
    prompt_type: str,
    target_key: str,
    condition_fingerprint: str,
    now: datetime | None = None,
) -> PromptDismissal:
    current_time = now or utc_now_naive()
    return _upsert_prompt_action(
        session,
        prompt_type=prompt_type,
        target_key=target_key,
        condition_fingerprint=condition_fingerprint,
        action="snoozed",
        snoozed_until=current_time + timedelta(days=PROMPT_SNOOZE_DAYS),
        now=current_time,
    )


def dismiss_prompt(
    session: Session,
    *,
    prompt_type: str,
    target_key: str,
    condition_fingerprint: str,
    now: datetime | None = None,
) -> PromptDismissal:
    current_time = now or utc_now_naive()
    return _upsert_prompt_action(
        session,
        prompt_type=prompt_type,
        target_key=target_key,
        condition_fingerprint=condition_fingerprint,
        action="dismissed",
        snoozed_until=None,
        now=current_time,
    )


def serialize_prompt_action(row: PromptDismissal) -> dict[str, Any]:
    return {
        "prompt_type": row.prompt_type,
        "target_key": row.target_key,
        "condition_fingerprint": row.condition_fingerprint,
        "action": row.action,
        "snoozed_until": row.snoozed_until,
    }
