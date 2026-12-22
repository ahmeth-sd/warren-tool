"""M9.2 approved portfolio review endpoints.

Preview never calls the AI provider.  Generation requires explicit consent and
the exact preview hash.  The existing M4.1 AI report endpoints and M8 portfolio
endpoints are unchanged.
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
from app.ai.portfolio_review_validation import PortfolioReviewOutputValidationError
from app.api.deps import get_db
from app.api.schemas.portfolio_review import (
    PortfolioReviewCreateResponse,
    PortfolioReviewDetailRead,
    PortfolioReviewGenerateRequest,
    PortfolioReviewListRead,
    PortfolioReviewPreviewRead,
    PortfolioReviewPreviewRequest,
    PortfolioReviewSummaryRead,
)
from app.db.models import PortfolioReviewReport
from app.services.portfolio_reviews import (
    PortfolioReviewConflictError,
    PortfolioReviewInProgressError,
    PortfolioReviewNotFoundError,
    PortfolioReviewPersistenceError,
    PortfolioReviewServiceError,
    PortfolioReviewValidationError,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/portfolio/reviews", tags=["portfolio-reviews"])


@router.post("/preview", response_model=PortfolioReviewPreviewRead)
def preview_portfolio_review(
    request: Request,
    body: PortfolioReviewPreviewRequest,
    db: Annotated[Session, Depends(get_db)],
) -> PortfolioReviewPreviewRead:
    """Return the exact minimized payload and deterministic hash without AI calls."""
    service = request.app.state.portfolio_review_service
    try:
        context = service.preview(
            db,
            reporting_currency=body.reporting_currency,
            include_absolute_amounts=body.include_absolute_amounts,
            included_optional_fields=body.included_optional_fields,
        )
    except PortfolioReviewServiceError as exc:
        raise _portfolio_review_http_error(exc) from exc
    return PortfolioReviewPreviewRead(
        reporting_currency=context.reporting_currency,
        include_absolute_amounts=context.include_absolute_amounts,
        included_optional_fields=list(context.included_optional_fields),
        included_fields=list(context.included_fields),
        excluded_fields=list(context.excluded_fields),
        payload_hash=context.payload_hash,
        payload=context.payload,
        profile_revision_id=context.profile_revision_id,
        decision_revision_ids=list(context.decision_revision_ids),
        decisions_truncated=context.decisions_truncated,
        decisions_total_open=context.decisions_total_open,
    )


@router.post(
    "",
    response_model=PortfolioReviewCreateResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"description": "Existing review reused (no provider call)"},
        409: {"description": "Stale payload hash or generation already in progress"},
        422: {"description": "Missing consent or invalid selections/hash"},
        502: {"description": "Provider failure or invalid model output"},
        503: {"description": "AI provider not configured or rate limited"},
        504: {"description": "Provider timeout"},
    },
)
async def create_portfolio_review(
    request: Request,
    body: PortfolioReviewGenerateRequest,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> PortfolioReviewCreateResponse:
    """Generate a review after explicit consent, or reuse the matching record."""
    service = request.app.state.portfolio_review_service
    try:
        report, reused = await service.generate(
            db,
            reporting_currency=body.reporting_currency,
            include_absolute_amounts=body.include_absolute_amounts,
            included_optional_fields=body.included_optional_fields,
            consent=body.consent,
            payload_hash=body.payload_hash,
            force=body.force,
        )
    except (
        PortfolioReviewServiceError,
        LLMInvalidOutputError,
        PortfolioReviewOutputValidationError,
    ) as exc:
        raise _portfolio_review_http_error(exc) from exc
    except LLMConfigurationError as exc:
        raise _portfolio_review_http_error(exc) from exc
    except (LLMTimeoutError, LLMRateLimitError, LLMProviderError) as exc:
        raise _portfolio_review_http_error(exc) from exc

    response.status_code = status.HTTP_200_OK if reused else status.HTTP_201_CREATED
    if not reused:
        response.headers["Location"] = f"/api/portfolio/reviews/{report.id}"
    return PortfolioReviewCreateResponse(report=_detail(report), reused=reused)


@router.get("", response_model=PortfolioReviewListRead)
def list_portfolio_reviews(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> PortfolioReviewListRead:
    service = request.app.state.portfolio_review_service
    rows, total = service.list_reports(db, limit=limit, offset=offset)
    return PortfolioReviewListRead(
        items=[_summary(row) for row in rows],
        total=total,
    )


@router.get("/{report_id}", response_model=PortfolioReviewDetailRead)
def get_portfolio_review(
    request: Request,
    report_id: int,
    db: Annotated[Session, Depends(get_db)],
) -> PortfolioReviewDetailRead:
    report = request.app.state.portfolio_review_service.get_report(db, report_id)
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Portföy değerlendirmesi bulunamadı: {report_id}",
        )
    return _detail(report)


@router.delete("/{report_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_portfolio_review(
    request: Request,
    report_id: int,
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    """Permanently delete the report, approved payload and markdown."""
    try:
        request.app.state.portfolio_review_service.delete_report(db, report_id)
    except PortfolioReviewServiceError as exc:
        raise _portfolio_review_http_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _summary(report: PortfolioReviewReport) -> PortfolioReviewSummaryRead:
    payload = report.report_json if isinstance(report.report_json, dict) else {}
    return PortfolioReviewSummaryRead(
        id=report.id,
        reporting_currency=report.reporting_currency,
        headline=str(payload.get("headline") or "Portföy değerlendirmesi"),
        provider_name=report.provider_name,
        model_name=report.model_name,
        prompt_version=report.prompt_version,
        schema_version=report.schema_version,
        consent_confirmed_at=report.consent_confirmed_at,
        created_at=report.created_at,
    )


def _detail(report: PortfolioReviewReport) -> PortfolioReviewDetailRead:
    summary = _summary(report)
    report_payload = report.report_json if isinstance(report.report_json, dict) else {}
    snapshot = report.input_snapshot_json if isinstance(report.input_snapshot_json, dict) else {}
    return PortfolioReviewDetailRead(
        **summary.model_dump(),
        profile_revision_id=report.profile_revision_id,
        decision_revision_ids=list(report.decision_revision_ids or []),
        included_optional_fields=list(report.included_optional_fields or []),
        include_absolute_amounts=report.include_absolute_amounts,
        payload_hash=report.payload_hash,
        input_snapshot_json=snapshot,
        report_json=report_payload,
        report_markdown=report.report_markdown,
    )


def _portfolio_review_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, PortfolioReviewNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, PortfolioReviewValidationError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        )
    if isinstance(exc, (PortfolioReviewConflictError, PortfolioReviewInProgressError)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, LLMConfigurationError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI değerlendirmesi yapılandırılmamış: GEMINI_API_KEY ve GEMINI_MODEL gerekli.",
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
        logger.warning("Portfolio review provider failed: %s", type(exc).__name__)
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI sağlayıcısına ulaşılamadı veya isteği tamamlayamadı.",
        )
    if isinstance(exc, PortfolioReviewOutputValidationError):
        logger.warning(
            "Portfolio review output rejected codes=%s",
            ",".join(problem.code for problem in exc.problems),
        )
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                "AI yanıtı onaylanan bağlamla doğrulanamadı "
                "(kaynakta olmayan sayı/tarih veya yasaklı ifade); "
                "lütfen değerlendirmeyi yeniden üretin."
            ),
        )
    if isinstance(exc, LLMInvalidOutputError):
        logger.warning(
            "Portfolio review output invalid: %s",
            type(exc).__name__,
        )
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                "AI yanıtı boş, kesik veya geçersiz biçimde döndü; "
                "lütfen değerlendirmeyi yeniden üretin."
            ),
        )
    if isinstance(exc, PortfolioReviewPersistenceError):
        return HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        )
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Portföy değerlendirmesi üretilemedi.",
    )


__all__ = ["router"]
