"""AI report endpoints: manual generation, archive listing, and detail.

Report generation is explicit and manual.  It reads stored bars through the
M2 analysis service only; it never syncs data or calls a market-data provider.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.ai.errors import (
    LLMAuthError,
    LLMConfigurationError,
    LLMInvalidOutputError,
    LLMInvalidRequestError,
    LLMModelNotFoundError,
    LLMProviderError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.ai.validation import ReportValidationError
from app.api.deps import get_db
from app.api.schemas.ai_report import (
    AIReportCreateRequest,
    AIReportCreateResponse,
    AIReportDetailRead,
    AIReportListRead,
    AIReportSummaryRead,
)
from app.db.models import AIReport, Instrument
from app.providers.base import Timeframe
from app.services.ai_reports import (
    AIReportInProgressError,
    AIReportInstrumentNotFoundError,
    AIReportInsufficientDataError,
    AIReportPersistenceError,
    AIReportServiceError,
    AIReportStoredDataError,
    AIReportUnsupportedTimeframeError,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["ai-reports"])


@router.post(
    "/instruments/{instrument_id}/ai-reports",
    response_model=AIReportCreateResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"description": "Existing report reused (no provider call)"},
        404: {"description": "Instrument not found"},
        409: {"description": "Report generation already in progress"},
        422: {"description": "Insufficient data or unsupported timeframe"},
        502: {"description": "Provider failure or invalid model output"},
        503: {"description": "AI provider not configured or rate limited"},
        504: {"description": "Provider timeout"},
    },
)
async def create_ai_report(
    request: Request,
    instrument_id: int,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    body: AIReportCreateRequest | None = None,
) -> AIReportCreateResponse:
    """Generate a report, or return the reusable one for the same snapshot."""
    payload = body or AIReportCreateRequest()
    service = request.app.state.ai_report_service
    try:
        report, reused = await service.generate(
            db,
            instrument_id,
            timeframe=payload.timeframe,
            force=payload.force,
        )
    except (AIReportServiceError, LLMInvalidOutputError, ReportValidationError) as exc:
        raise _ai_report_http_error(exc) from exc
    except LLMConfigurationError as exc:
        raise _ai_report_http_error(exc) from exc
    except (LLMTimeoutError, LLMRateLimitError, LLMProviderError) as exc:
        raise _ai_report_http_error(exc) from exc

    response.status_code = status.HTTP_200_OK if reused else status.HTTP_201_CREATED
    if not reused:
        response.headers["Location"] = f"/api/ai-reports/{report.id}"
    return AIReportCreateResponse(report=_detail(report), reused=reused)


@router.get(
    "/instruments/{instrument_id}/ai-reports",
    response_model=AIReportListRead,
)
def list_ai_reports(
    request: Request,
    instrument_id: int,
    db: Annotated[Session, Depends(get_db)],
    timeframe: Timeframe | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> AIReportListRead:
    """List archived reports for one instrument, newest first."""
    if db.get(Instrument, instrument_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Instrument {instrument_id} not found",
        )
    rows, total = request.app.state.ai_report_service.list_reports(
        db,
        instrument_id,
        timeframe=timeframe,
        limit=limit,
        offset=offset,
    )
    return AIReportListRead(items=[_summary(row) for row in rows], total=total)


@router.get("/ai-reports/{report_id}", response_model=AIReportDetailRead)
def get_ai_report(report_id: int, db: Annotated[Session, Depends(get_db)]) -> AIReportDetailRead:
    """Return one archived report with its stored snapshot metadata."""
    report = db.get(AIReport, report_id)
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"AI report {report_id} not found",
        )
    return _detail(report)


def _summary(report: AIReport) -> AIReportSummaryRead:
    payload = report.report_json if isinstance(report.report_json, dict) else {}
    return AIReportSummaryRead(
        id=report.id,
        instrument_id=report.instrument_id,
        timeframe=report.timeframe,
        as_of_bar_date=report.as_of_bar_date,
        currency=report.currency,
        headline=str(payload.get("headline") or "AI analiz raporu"),
        model_name=report.model_name,
        provider_name=report.provider_name,
        prompt_version=report.prompt_version,
        schema_version=str(payload.get("schema_version") or "unknown"),
        created_at=report.created_at,
    )


def _detail(report: AIReport) -> AIReportDetailRead:
    summary = _summary(report)
    payload = report.report_json if isinstance(report.report_json, dict) else {}
    snapshot = report.input_snapshot_json if isinstance(report.input_snapshot_json, dict) else {}
    return AIReportDetailRead(
        **summary.model_dump(),
        data_source=report.data_source,
        data_delay_note=report.data_delay_note,
        report_json=payload,
        report_markdown=report.report_markdown,
        input_snapshot_json=snapshot,
    )


def _ai_report_http_error(exc: Exception) -> HTTPException:
    """Translate service/provider errors without leaking provider internals."""
    if isinstance(exc, AIReportInstrumentNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, (AIReportInsufficientDataError, AIReportUnsupportedTimeframeError)):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        )
    if isinstance(exc, AIReportInProgressError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, LLMConfigurationError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI raporu yapılandırılmamış: GEMINI_API_KEY ve GEMINI_MODEL gerekli.",
        )
    if isinstance(exc, LLMRateLimitError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI sağlayıcı istek limiti aşıldı; lütfen biraz sonra tekrar deneyin.",
        )
    if isinstance(exc, LLMTimeoutError):
        return HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="AI sağlayıcı zaman aşımına uğradı; lütfen tekrar deneyin.",
        )
    if isinstance(exc, LLMAuthError):
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI sağlayıcı kimlik doğrulaması başarısız.",
        )
    if isinstance(exc, LLMUnavailableError):
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                "AI sağlayıcısı geçici olarak kullanılamıyor; lütfen biraz sonra tekrar deneyin."
            ),
        )
    if isinstance(exc, LLMInvalidRequestError):
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI sağlayıcısı isteği geçersiz buldu; istek şeması veya içeriği reddedildi.",
        )
    if isinstance(exc, LLMModelNotFoundError):
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI modeli bulunamadı veya desteklenmiyor; GEMINI_MODEL ayarını kontrol edin.",
        )
    if isinstance(exc, LLMProviderError):
        logger.warning("AI report provider failed: %s", type(exc).__name__)
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI sağlayıcısına ulaşılamadı veya isteği tamamlayamadı.",
        )
    if isinstance(exc, LLMInvalidOutputError):
        logger.warning("AI report output invalid: %s", type(exc).__name__)
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                "AI yanıtı boş, kesik veya geçersiz biçimde döndü; lütfen raporu yeniden üretin."
            ),
        )
    if isinstance(exc, ReportValidationError):
        logger.warning("AI report output rejected: %s", exc)
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI yanıtı doğrulanamadı; lütfen raporu yeniden üretin.",
        )
    if isinstance(exc, AIReportPersistenceError):
        return HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="AI raporu kaydedilemedi.",
        )
    if isinstance(exc, AIReportStoredDataError):
        return HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Saklı analiz verisi doğrulanamadı.",
        )
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="AI raporu üretilemedi.",
    )
