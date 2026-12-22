"""M9.2 approved, data-minimized portfolio and investor profile AI reviews.

Preview builds the exact payload sent to the provider and its deterministic
SHA-256 hash without calling the provider.  Generation requires explicit
consent plus the preview hash, rebuilds the payload from the same selections,
rejects stale hashes before any provider call, and persists the approved
payload verbatim alongside the validated report.  Deleting a report removes
the row, payload and report permanently, so it can no longer be reused.
"""

from __future__ import annotations

import hmac
import threading
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.ai.errors import LLMConfigurationError, LLMInvalidOutputError
from app.ai.portfolio_review_markdown import render_portfolio_review_markdown
from app.ai.portfolio_review_prompt import (
    PORTFOLIO_REVIEW_INPUT_PACK_VERSION,
    PORTFOLIO_REVIEW_PROMPT_VERSION,
    PORTFOLIO_REVIEW_SYSTEM_INSTRUCTION,
    PORTFOLIO_REVIEW_USER_INSTRUCTION,
    compute_payload_hash,
)
from app.ai.portfolio_review_schema import (
    PORTFOLIO_REVIEW_SCHEMA_VERSION,
    PortfolioReviewContent,
    PortfolioReviewDraft,
)
from app.ai.portfolio_review_validation import validate_portfolio_review_content
from app.ai.providers.base import LLMProvider, LLMRequest
from app.core.time import utc_now_naive
from app.db.models import PortfolioReviewReport
from app.portfolio_constants import SUPPORTED_CURRENCIES
from app.services import investor as investor_service
from app.services.portfolio import build_portfolio_overview

PORTFOLIO_REVIEW_MAX_DECISIONS = 25
PORTFOLIO_REVIEW_OPTIONAL_FIELDS: tuple[str, ...] = (
    "objectives",
    "constraints",
    "thesis",
    "expectation",
    "change_reason",
)

_OPTIONAL_FIELD_PATHS = {
    "objectives": "profile.objectives",
    "constraints": "profile.constraints",
    "thesis": "decisions.thesis",
    "expectation": "decisions.expectation",
    "change_reason": "decisions.change_reason",
}

_BASE_INCLUDED_FIELDS: tuple[str, ...] = (
    "portfolio.position_count",
    "portfolio.account_count",
    "portfolio.allocation_by_asset",
    "portfolio.allocation_by_currency",
    "portfolio.return_pct_reporting",
    "portfolio.data_quality",
    "profile.risk_tolerance",
    "profile.investment_horizon",
    "profile.liquidity_need",
    "decisions.structured_summary",
)

_ALWAYS_EXCLUDED_FIELDS: tuple[str, ...] = (
    "accounts.id",
    "accounts.name",
    "accounts.broker",
    "accounts.account_type",
    "accounts.note",
    "accounts.cash_balance",
    "accounts.cash_balance_reporting",
    "transactions.raw_ledger",
    "transactions.note",
    "positions.absolute_amounts",
    "profile.change_note",
)


class PortfolioReviewServiceError(Exception):
    """Base error for M9.2 portfolio review requests."""


class PortfolioReviewNotFoundError(PortfolioReviewServiceError, LookupError):
    """Raised when a review record does not exist."""


class PortfolioReviewConflictError(PortfolioReviewServiceError, ValueError):
    """Raised when the preview hash is stale or generation is already running."""


class PortfolioReviewValidationError(PortfolioReviewServiceError, ValueError):
    """Raised when selections, consent or payload hash are invalid."""


class PortfolioReviewInProgressError(PortfolioReviewServiceError):
    """Raised when another review with the same payload hash is running."""


class PortfolioReviewPersistenceError(PortfolioReviewServiceError):
    """Raised when a validated review cannot be stored or deleted."""


@dataclass(frozen=True, slots=True)
class PortfolioReviewContext:
    """Deterministic preview context for an approved portfolio review."""

    payload: dict[str, Any]
    payload_hash: str
    reporting_currency: str
    include_absolute_amounts: bool
    included_optional_fields: tuple[str, ...]
    profile_revision_id: int | None
    decision_revision_ids: list[int]
    decisions_truncated: bool
    decisions_total_open: int
    included_fields: list[str]
    excluded_fields: list[str]


def _normalize_currency(value: str) -> str:
    normalized = value.strip().upper() if isinstance(value, str) else ""
    if normalized not in SUPPORTED_CURRENCIES:
        raise PortfolioReviewValidationError("Raporlama para birimi TRY, USD veya EUR olmalıdır.")
    return normalized


def _normalize_optional_fields(fields: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    normalized: set[str] = set()
    for field in fields:
        if field not in PORTFOLIO_REVIEW_OPTIONAL_FIELDS:
            raise PortfolioReviewValidationError(f"Desteklenmeyen opsiyonel alan: {field!r}.")
        normalized.add(field)
    return tuple(sorted(normalized))


def _json_number(value: Any) -> int | float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (int, float)):
        return value
    return float(value)


def _decision_sort_key(entry: Any) -> tuple[bool, date, int]:
    latest = investor_service.latest_decision_revision(entry)
    return (latest.review_date is None, latest.review_date or date.max, entry.id)


def _included_excluded_fields(
    *,
    include_absolute_amounts: bool,
    included_optional_fields: tuple[str, ...],
) -> tuple[list[str], list[str]]:
    included = list(_BASE_INCLUDED_FIELDS)
    excluded = list(_ALWAYS_EXCLUDED_FIELDS)
    if include_absolute_amounts:
        included.append("portfolio.absolute_amounts")
    else:
        excluded.append("portfolio.absolute_amounts")
    for field in PORTFOLIO_REVIEW_OPTIONAL_FIELDS:
        path = _OPTIONAL_FIELD_PATHS[field]
        if field in included_optional_fields:
            included.append(path)
        else:
            excluded.append(path)
    return included, excluded


def build_portfolio_review_context(
    session: Session,
    *,
    reporting_currency: str = "TRY",
    include_absolute_amounts: bool = False,
    included_optional_fields: list[str] | tuple[str, ...] = (),
) -> PortfolioReviewContext:
    """Build the exact minimized payload and deterministic hash without AI calls."""
    currency = _normalize_currency(reporting_currency)
    optional_fields = _normalize_optional_fields(included_optional_fields)
    include_absolute = bool(include_absolute_amounts)

    overview = build_portfolio_overview(
        session,
        display_currency=currency,
        reporting_currency=currency,
    )
    summary = overview["summary"]
    profile = investor_service.get_current_profile(session)

    portfolio_payload: dict[str, Any] = {
        "position_count": int(summary["position_count"]),
        "account_count": int(summary["account_count"]),
        "allocation_by_asset": [
            {
                "kind": entry["kind"],
                "label": entry["label"],
                "currency": entry["currency"],
                "percentage": _json_number(entry["percentage"]),
            }
            for entry in overview["allocation_by_asset"]
        ],
        "allocation_by_currency": [
            {
                "currency": entry["label"],
                "percentage": _json_number(entry["percentage"]),
            }
            for entry in overview["allocation_by_currency"]
        ],
        "return_pct_reporting": _json_number(summary["return_pct_reporting"]),
        "data_quality": {
            "warnings": sorted({str(warning) for warning in summary["warnings"]}),
            "missing_price_count": int(summary["missing_price_count"]),
            "missing_fx_count": int(summary["missing_fx_count"]),
            "missing_historical_fx_count": int(summary["missing_historical_fx_count"]),
            "missing_current_fx_count": int(summary["missing_current_fx_count"]),
            "stale_price_count": int(summary["stale_price_count"]),
            "stale_fx_pair_count": int(summary["stale_fx_pair_count"]),
        },
    }
    if include_absolute:
        portfolio_payload["absolute_amounts"] = {
            "total_value": _json_number(summary["total_value_reporting"]),
            "total_positions_value": _json_number(summary["total_positions_value_reporting"]),
            "total_cash_value": _json_number(summary["total_cash_value_reporting"]),
            "total_cost_basis": _json_number(summary["total_cost_basis_reporting"]),
            "unrealized_pnl": _json_number(summary["unrealized_pnl_reporting"]),
            "realized_pnl": _json_number(summary["realized_pnl_reporting"]),
        }

    profile_payload: dict[str, Any] | None = None
    if profile is not None:
        profile_payload = {
            "risk_tolerance": profile.risk_tolerance,
            "investment_horizon": profile.investment_horizon,
            "liquidity_need": profile.liquidity_need,
        }
        if "objectives" in optional_fields:
            profile_payload["objectives"] = profile.objectives
        if "constraints" in optional_fields:
            profile_payload["constraints"] = profile.constraints

    open_decisions = investor_service.list_decisions(session, status="open")
    ordered_decisions = sorted(open_decisions, key=_decision_sort_key)
    selected_decisions = ordered_decisions[:PORTFOLIO_REVIEW_MAX_DECISIONS]
    decisions_payload: list[dict[str, Any]] = []
    decision_revision_ids: list[int] = []
    for entry in selected_decisions:
        latest = investor_service.latest_decision_revision(entry)
        decision_revision_ids.append(latest.id)
        item: dict[str, Any] = {
            "target_kind": investor_service.decision_target_kind(entry),
            "target_label": investor_service.decision_target_label(entry),
            "status": entry.status,
            "review_date": latest.review_date.isoformat() if latest.review_date else None,
        }
        if "thesis" in optional_fields:
            item["thesis"] = latest.thesis
        if "expectation" in optional_fields:
            item["expectation"] = latest.expectation
        if "change_reason" in optional_fields:
            item["change_reason"] = latest.change_reason
        decisions_payload.append(item)

    payload: dict[str, Any] = {
        "payload_version": PORTFOLIO_REVIEW_INPUT_PACK_VERSION,
        "reporting_currency": currency,
        "options": {
            "include_absolute_amounts": include_absolute,
            "included_optional_fields": list(optional_fields),
        },
        "portfolio": portfolio_payload,
        "profile": profile_payload,
        "decisions": decisions_payload,
        "decisions_total_open": len(open_decisions),
        "decisions_truncated": len(open_decisions) > PORTFOLIO_REVIEW_MAX_DECISIONS,
    }

    included_fields, excluded_fields = _included_excluded_fields(
        include_absolute_amounts=include_absolute,
        included_optional_fields=optional_fields,
    )
    return PortfolioReviewContext(
        payload=payload,
        payload_hash=compute_payload_hash(payload),
        reporting_currency=currency,
        include_absolute_amounts=include_absolute,
        included_optional_fields=optional_fields,
        profile_revision_id=profile.id if profile is not None else None,
        decision_revision_ids=decision_revision_ids,
        decisions_truncated=len(open_decisions) > PORTFOLIO_REVIEW_MAX_DECISIONS,
        decisions_total_open=len(open_decisions),
        included_fields=included_fields,
        excluded_fields=excluded_fields,
    )


class PortfolioReviewService:
    """Preview, generate, reuse, archive and permanently delete M9.2 reviews."""

    _ACTIVE: set[str] = set()
    _ACTIVE_LOCK = threading.Lock()

    def __init__(
        self,
        provider: LLMProvider | None,
        *,
        prompt_version: str = PORTFOLIO_REVIEW_PROMPT_VERSION,
        schema_version: str = PORTFOLIO_REVIEW_SCHEMA_VERSION,
    ) -> None:
        self._provider = provider
        self._prompt_version = prompt_version
        self._schema_version = schema_version

    def preview(
        self,
        session: Session,
        *,
        reporting_currency: str = "TRY",
        include_absolute_amounts: bool = False,
        included_optional_fields: list[str] | tuple[str, ...] = (),
    ) -> PortfolioReviewContext:
        return build_portfolio_review_context(
            session,
            reporting_currency=reporting_currency,
            include_absolute_amounts=include_absolute_amounts,
            included_optional_fields=included_optional_fields,
        )

    async def generate(
        self,
        session: Session,
        *,
        reporting_currency: str = "TRY",
        include_absolute_amounts: bool = False,
        included_optional_fields: list[str] | tuple[str, ...] = (),
        consent: bool = False,
        payload_hash: str = "",
        force: bool = False,
    ) -> tuple[PortfolioReviewReport, bool]:
        """Return ``(report, reused)`` after consent and hash verification."""
        if consent is not True:
            raise PortfolioReviewValidationError(
                "AI değerlendirmesi için açık kullanıcı onayı (consent=true) zorunludur."
            )
        if (
            not isinstance(payload_hash, str)
            or len(payload_hash) != 64
            or any(character not in "0123456789abcdef" for character in payload_hash)
        ):
            raise PortfolioReviewValidationError(
                "payload_hash 64 haneli küçük harfli SHA-256 değeri olmalıdır."
            )
        context = self._build_context(
            session,
            reporting_currency=reporting_currency,
            include_absolute_amounts=include_absolute_amounts,
            included_optional_fields=included_optional_fields,
        )
        if not hmac.compare_digest(context.payload_hash, payload_hash):
            raise PortfolioReviewConflictError(
                "Önizlenen bağlam güncel değil veya payload_hash eşleşmiyor; "
                "provider çağrılmadı. Lütfen yeni bir önizleme alın."
            )
        if self._provider is None:
            raise LLMConfigurationError("AI sağlayıcısı yapılandırılmamış.")

        if not force:
            existing = self._find_reusable(session, context.payload_hash)
            if existing is not None:
                return existing, True

        consent_confirmed_at = utc_now_naive()
        session.rollback()
        self._acquire(context.payload_hash)
        try:
            result = await self._provider.generate(
                LLMRequest(
                    model=self._provider.model_name,
                    system_instruction=PORTFOLIO_REVIEW_SYSTEM_INSTRUCTION,
                    payload=context.payload,
                    user_instruction=PORTFOLIO_REVIEW_USER_INSTRUCTION,
                    response_schema=PortfolioReviewDraft,
                )
            )
            content = self._validate_output(result.content, context.payload)
            markdown = render_portfolio_review_markdown(
                content,
                context.payload,
                model_name=self._provider.model_name,
                provider_name=self._provider.name,
                prompt_version=self._prompt_version,
                consent_confirmed_at=consent_confirmed_at,
            )
            report = PortfolioReviewReport(
                reporting_currency=context.reporting_currency,
                profile_revision_id=context.profile_revision_id,
                decision_revision_ids=list(context.decision_revision_ids),
                included_optional_fields=list(context.included_optional_fields),
                include_absolute_amounts=context.include_absolute_amounts,
                payload_hash=context.payload_hash,
                provider_name=self._provider.name,
                model_name=self._provider.model_name,
                prompt_version=self._prompt_version,
                schema_version=self._schema_version,
                input_snapshot_json=context.payload,
                report_json=content.model_dump(mode="json"),
                report_markdown=markdown,
                consent_confirmed_at=consent_confirmed_at,
            )
            session.add(report)
            try:
                session.commit()
            except SQLAlchemyError as exc:
                session.rollback()
                raise PortfolioReviewPersistenceError(
                    "Portföy değerlendirmesi kaydedilemedi."
                ) from exc
            session.refresh(report)
            return report, False
        finally:
            self._release(context.payload_hash)

    def list_reports(
        self,
        session: Session,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[PortfolioReviewReport], int]:
        total = session.scalar(select(func.count()).select_from(PortfolioReviewReport)) or 0
        rows = session.scalars(
            select(PortfolioReviewReport)
            .order_by(
                PortfolioReviewReport.created_at.desc(),
                PortfolioReviewReport.id.desc(),
            )
            .limit(limit)
            .offset(offset)
        ).all()
        return list(rows), int(total)

    def get_report(self, session: Session, report_id: int) -> PortfolioReviewReport | None:
        return session.get(PortfolioReviewReport, report_id)

    def delete_report(self, session: Session, report_id: int) -> None:
        report = session.get(PortfolioReviewReport, report_id)
        if report is None:
            raise PortfolioReviewNotFoundError(f"Portföy değerlendirmesi bulunamadı: {report_id}")
        try:
            session.delete(report)
            session.commit()
        except SQLAlchemyError as exc:
            session.rollback()
            raise PortfolioReviewPersistenceError("Portföy değerlendirmesi silinemedi.") from exc

    def _build_context(
        self,
        session: Session,
        *,
        reporting_currency: str,
        include_absolute_amounts: bool,
        included_optional_fields: list[str] | tuple[str, ...],
    ) -> PortfolioReviewContext:
        return build_portfolio_review_context(
            session,
            reporting_currency=reporting_currency,
            include_absolute_amounts=include_absolute_amounts,
            included_optional_fields=included_optional_fields,
        )

    def _validate_output(
        self,
        raw: dict[str, Any],
        payload: dict[str, Any],
    ) -> PortfolioReviewContent:
        try:
            draft = PortfolioReviewDraft.model_validate(raw)
        except ValidationError as exc:
            raise LLMInvalidOutputError(
                "AI yanıtı portföy değerlendirmesi şemasına uymuyor."
            ) from exc
        try:
            content = PortfolioReviewContent.model_validate(draft.model_dump())
        except ValidationError as exc:
            raise LLMInvalidOutputError(
                "AI yanıtı portföy değerlendirmesi alan sınırlarına uymuyor."
            ) from exc
        validate_portfolio_review_content(content, payload)
        return content

    def _find_reusable(
        self,
        session: Session,
        payload_hash: str,
    ) -> PortfolioReviewReport | None:
        assert self._provider is not None
        return session.scalars(
            select(PortfolioReviewReport)
            .where(
                PortfolioReviewReport.payload_hash == payload_hash,
                PortfolioReviewReport.provider_name == self._provider.name,
                PortfolioReviewReport.model_name == self._provider.model_name,
                PortfolioReviewReport.prompt_version == self._prompt_version,
                PortfolioReviewReport.schema_version == self._schema_version,
            )
            .order_by(
                PortfolioReviewReport.created_at.desc(),
                PortfolioReviewReport.id.desc(),
            )
            .limit(1)
        ).first()

    @classmethod
    def _acquire(cls, key: str) -> None:
        with cls._ACTIVE_LOCK:
            if key in cls._ACTIVE:
                raise PortfolioReviewInProgressError(
                    "Bu portföy bağlamı için değerlendirme üretimi zaten devam ediyor."
                )
            cls._ACTIVE.add(key)

    @classmethod
    def _release(cls, key: str) -> None:
        with cls._ACTIVE_LOCK:
            cls._ACTIVE.discard(key)


__all__ = [
    "PORTFOLIO_REVIEW_MAX_DECISIONS",
    "PORTFOLIO_REVIEW_OPTIONAL_FIELDS",
    "PortfolioReviewConflictError",
    "PortfolioReviewContext",
    "PortfolioReviewInProgressError",
    "PortfolioReviewNotFoundError",
    "PortfolioReviewPersistenceError",
    "PortfolioReviewService",
    "PortfolioReviewServiceError",
    "PortfolioReviewValidationError",
    "build_portfolio_review_context",
]
