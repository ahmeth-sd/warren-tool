"""AI report orchestration: snapshot -> prompt -> LLM -> validate -> persist.

The service is the only writer of ``ai_reports``.  It never calls the market
data provider or the sync service, and it commits only after the model output
has passed schema and semantic validation.
"""

from __future__ import annotations

import threading
from datetime import date
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.ai.errors import LLMConfigurationError, LLMInvalidOutputError
from app.ai.markdown import render_report_markdown
from app.ai.prompt import (
    INPUT_PACK_VERSION,
    PROMPT_VERSION,
    SYSTEM_INSTRUCTION,
    build_prompt_payload,
    compute_payload_hash,
)
from app.ai.providers.base import LLMProvider, LLMRequest
from app.ai.schema import REPORT_SCHEMA_VERSION, AIReportContent, AIReportDraft
from app.ai.validation import ReportValidationError, validate_report_content
from app.analysis.snapshot import TechnicalAnalysisSnapshot
from app.db.models import AIReport
from app.services.analysis import (
    AnalysisInstrumentNotFoundError,
    AnalysisValidationError,
    TechnicalAnalysisService,
)

USER_INSTRUCTION = (
    "Aşağıdaki doğrulanmış teknik analiz JSON verisini sistem talimatındaki kurallara "
    "göre yorumla ve şemaya uygun Türkçe raporu üret."
)


class AIReportServiceError(Exception):
    """Base error for AI report requests."""


class AIReportInstrumentNotFoundError(AIReportServiceError):
    """Raised when the requested instrument does not exist."""


class AIReportStoredDataError(AIReportServiceError):
    """Raised when stored bars fail analysis input validation."""


class AIReportInsufficientDataError(AIReportServiceError):
    """Raised when the snapshot has no usable bars for a report."""


class AIReportUnsupportedTimeframeError(AIReportServiceError):
    """Raised for timeframes not supported by the v1 report pipeline."""


class AIReportInProgressError(AIReportServiceError):
    """Raised when another report for the same instrument/timeframe is running."""


class AIReportPersistenceError(AIReportServiceError):
    """Raised when the validated report cannot be stored."""


class AIReportService:
    """Generate, reuse, archive, and fetch AI reports."""

    _ACTIVE: set[tuple[int, str]] = set()
    _ACTIVE_LOCK = threading.Lock()

    def __init__(
        self,
        provider: LLMProvider | None,
        *,
        analysis_service: TechnicalAnalysisService | None = None,
        prompt_version: str = PROMPT_VERSION,
        report_schema_version: str = REPORT_SCHEMA_VERSION,
    ) -> None:
        self._provider = provider
        self._analysis = analysis_service or TechnicalAnalysisService()
        self._prompt_version = prompt_version
        self._report_schema_version = report_schema_version

    async def generate(
        self,
        session: Session,
        instrument_id: int,
        *,
        timeframe: str = "1d",
        force: bool = False,
    ) -> tuple[AIReport, bool]:
        """Return ``(report, reused)``; store a new report only after validation."""
        if timeframe != "1d":
            raise AIReportUnsupportedTimeframeError(
                "Şu anda yalnızca günlük (1d) AI raporu destekleniyor."
            )
        if self._provider is None:
            raise LLMConfigurationError("AI sağlayıcısı yapılandırılmamış.")

        snapshot = self._load_snapshot(session, instrument_id)
        payload = build_prompt_payload(snapshot)
        snapshot_hash = compute_payload_hash(payload)

        if not force:
            existing = self._find_reusable(
                session,
                instrument_id=instrument_id,
                timeframe=timeframe,
                as_of_bar_date=snapshot.as_of_bar_date,
                snapshot_hash=snapshot_hash,
                model_name=self._provider.model_name,
                provider_name=self._provider.name,
            )
            if existing is not None:
                return existing, True

        # Do not keep a database transaction open while the provider is called.
        session.rollback()

        key = (instrument_id, timeframe)
        self._acquire(key)
        try:
            result = await self._provider.generate(
                LLMRequest(
                    model=self._provider.model_name,
                    system_instruction=SYSTEM_INSTRUCTION,
                    payload=payload,
                    user_instruction=USER_INSTRUCTION,
                    response_schema=AIReportDraft,
                )
            )
            content = self._validate_output(result.content, snapshot)
            markdown = render_report_markdown(
                content,
                snapshot,
                model_name=self._provider.model_name,
                provider_name=self._provider.name,
                prompt_version=self._prompt_version,
            )
            report = AIReport(
                instrument_id=instrument_id,
                timeframe=timeframe,
                as_of_bar_date=snapshot.as_of_bar_date,
                currency=snapshot.currency,
                data_source=snapshot.source_provider or "unknown",
                data_delay_note=snapshot.data_delay_note,
                provider_name=self._provider.name,
                model_name=self._provider.model_name,
                prompt_version=self._prompt_version,
                input_snapshot_json={
                    "snapshot": snapshot.model_dump(mode="json"),
                    "pack_version": INPUT_PACK_VERSION,
                    "snapshot_hash": snapshot_hash,
                    "token_usage": {
                        "input_tokens": result.input_tokens,
                        "output_tokens": result.output_tokens,
                        "latency_ms": result.latency_ms,
                    },
                },
                report_json=content.model_dump(mode="json"),
                report_markdown=markdown,
            )
            session.add(report)
            try:
                session.commit()
            except SQLAlchemyError as exc:
                session.rollback()
                raise AIReportPersistenceError("AI raporu kaydedilemedi.") from exc
            session.refresh(report)
            return report, False
        finally:
            self._release(key)

    def list_reports(
        self,
        session: Session,
        instrument_id: int,
        *,
        timeframe: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[AIReport], int]:
        """Return a page of archived reports plus the total count."""
        filters = [AIReport.instrument_id == instrument_id]
        if timeframe is not None:
            filters.append(AIReport.timeframe == timeframe)

        total = session.scalar(select(func.count()).select_from(AIReport).where(*filters)) or 0
        rows = session.scalars(
            select(AIReport)
            .where(*filters)
            .order_by(AIReport.created_at.desc(), AIReport.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        return list(rows), total

    def get_report(self, session: Session, report_id: int) -> AIReport | None:
        """Return one archived report by id."""
        return session.get(AIReport, report_id)

    def _load_snapshot(
        self,
        session: Session,
        instrument_id: int,
    ) -> TechnicalAnalysisSnapshot:
        try:
            snapshot = self._analysis.snapshot_for_instrument(session, instrument_id)
        except AnalysisInstrumentNotFoundError as exc:
            raise AIReportInstrumentNotFoundError(f"Instrument {instrument_id} not found") from exc
        except AnalysisValidationError as exc:
            raise AIReportStoredDataError(str(exc)) from exc

        if (
            snapshot.bar_count == 0
            or snapshot.as_of_bar_date is None
            or snapshot.data_sufficiency == "insufficient"
        ):
            raise AIReportInsufficientDataError("Rapor üretmek için yeterli saklı günlük veri yok.")
        return snapshot

    def _validate_output(
        self,
        raw: dict[str, Any],
        snapshot: TechnicalAnalysisSnapshot,
    ) -> AIReportContent:
        try:
            draft = AIReportDraft.model_validate(raw)
        except ValidationError as exc:
            raise LLMInvalidOutputError("AI yanıtı rapor şemasına uymuyor.") from exc
        try:
            content = AIReportContent.model_validate(draft.model_dump())
        except ValidationError as exc:
            raise LLMInvalidOutputError("AI yanıtı alan sınırlarına uymuyor.") from exc
        validate_report_content(content, snapshot)
        return content

    def _find_reusable(
        self,
        session: Session,
        *,
        instrument_id: int,
        timeframe: str,
        as_of_bar_date: date,
        snapshot_hash: str,
        model_name: str,
        provider_name: str,
    ) -> AIReport | None:
        rows = session.scalars(
            select(AIReport)
            .where(
                AIReport.instrument_id == instrument_id,
                AIReport.timeframe == timeframe,
                AIReport.as_of_bar_date == as_of_bar_date,
            )
            .order_by(AIReport.created_at.desc(), AIReport.id.desc())
        ).all()
        for row in rows:
            meta = row.input_snapshot_json if isinstance(row.input_snapshot_json, dict) else {}
            report = row.report_json if isinstance(row.report_json, dict) else {}
            if (
                meta.get("snapshot_hash") == snapshot_hash
                and row.provider_name == provider_name
                and row.model_name == model_name
                and row.prompt_version == self._prompt_version
                and report.get("schema_version") == self._report_schema_version
            ):
                return row
        return None

    @classmethod
    def _acquire(cls, key: tuple[int, str]) -> None:
        with cls._ACTIVE_LOCK:
            if key in cls._ACTIVE:
                raise AIReportInProgressError("Bu enstrüman için rapor üretimi zaten devam ediyor.")
            cls._ACTIVE.add(key)

    @classmethod
    def _release(cls, key: tuple[int, str]) -> None:
        with cls._ACTIVE_LOCK:
            cls._ACTIVE.discard(key)


__all__ = [
    "AIReportInProgressError",
    "AIReportInsufficientDataError",
    "AIReportInstrumentNotFoundError",
    "AIReportPersistenceError",
    "AIReportService",
    "AIReportServiceError",
    "AIReportStoredDataError",
    "AIReportUnsupportedTimeframeError",
    "ReportValidationError",
]
