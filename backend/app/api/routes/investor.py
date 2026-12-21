"""Investor profile, optional decision journal and contextual prompt endpoints."""

from __future__ import annotations

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.schemas.investor import (
    DecisionClose,
    DecisionCreate,
    DecisionDetailRead,
    DecisionRead,
    DecisionUpdate,
    InvestorPreferencesRead,
    InvestorPreferencesUpdate,
    InvestorProfileRead,
    InvestorProfileUpdate,
    PromptActionRead,
    PromptActionRequest,
    PromptRead,
)
from app.services import investor as investor_service
from app.services.investor import (
    InvestorConflictError,
    InvestorError,
    InvestorNotFoundError,
    InvestorValidationError,
)

router = APIRouter(prefix="/investor", tags=["investor"])


def _raise_http(exc: InvestorError) -> NoReturn:
    if isinstance(exc, InvestorNotFoundError):
        code = status.HTTP_404_NOT_FOUND
    elif isinstance(exc, InvestorConflictError):
        code = status.HTTP_409_CONFLICT
    elif isinstance(exc, InvestorValidationError):
        code = status.HTTP_422_UNPROCESSABLE_CONTENT
    else:
        code = status.HTTP_400_BAD_REQUEST
    raise HTTPException(status_code=code, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------


@router.get("/profile", response_model=InvestorProfileRead | None)
def get_profile(db: Annotated[Session, Depends(get_db)]) -> InvestorProfileRead | None:
    revision = investor_service.get_current_profile(db)
    return InvestorProfileRead.model_validate(revision) if revision is not None else None


@router.put("/profile", response_model=InvestorProfileRead)
def save_profile(
    body: InvestorProfileUpdate,
    db: Annotated[Session, Depends(get_db)],
) -> InvestorProfileRead:
    try:
        revision = investor_service.save_profile(
            db,
            risk_tolerance=body.risk_tolerance,
            investment_horizon=body.investment_horizon,
            liquidity_need=body.liquidity_need,
            objectives=body.objectives,
            constraints=body.constraints,
            change_source=body.change_source,
            change_note=body.change_note,
        )
    except InvestorError as exc:
        _raise_http(exc)
    return InvestorProfileRead.model_validate(revision)


@router.get("/profile/revisions", response_model=list[InvestorProfileRead])
def list_profile_revisions(
    db: Annotated[Session, Depends(get_db)],
) -> list[InvestorProfileRead]:
    return [
        InvestorProfileRead.model_validate(revision)
        for revision in investor_service.list_profile_revisions(db)
    ]


# ---------------------------------------------------------------------------
# Decisions
# ---------------------------------------------------------------------------


@router.get("/decisions", response_model=list[DecisionRead])
def list_decisions(
    db: Annotated[Session, Depends(get_db)],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
) -> list[DecisionRead]:
    try:
        entries = investor_service.list_decisions(db, status=status_filter)
    except InvestorError as exc:
        _raise_http(exc)
    return [DecisionRead(**investor_service.serialize_decision(entry)) for entry in entries]


@router.post("/decisions", response_model=DecisionDetailRead, status_code=status.HTTP_201_CREATED)
def create_decision(
    body: DecisionCreate,
    db: Annotated[Session, Depends(get_db)],
) -> DecisionDetailRead:
    try:
        entry = investor_service.create_decision(
            db,
            instrument_id=body.instrument_id,
            manual_asset_id=body.manual_asset_id,
            thesis=body.thesis,
            expectation=body.expectation,
            review_date=body.review_date,
        )
    except InvestorError as exc:
        _raise_http(exc)
    return DecisionDetailRead(**investor_service.serialize_decision(entry, include_revisions=True))


@router.get("/decisions/{decision_id}", response_model=DecisionDetailRead)
def get_decision(
    decision_id: int,
    db: Annotated[Session, Depends(get_db)],
) -> DecisionDetailRead:
    try:
        entry = investor_service.get_decision(db, decision_id)
    except InvestorError as exc:
        _raise_http(exc)
    return DecisionDetailRead(**investor_service.serialize_decision(entry, include_revisions=True))


@router.patch("/decisions/{decision_id}", response_model=DecisionDetailRead)
def update_decision(
    decision_id: int,
    body: DecisionUpdate,
    db: Annotated[Session, Depends(get_db)],
) -> DecisionDetailRead:
    try:
        entry = investor_service.get_decision(db, decision_id)
        latest = investor_service.latest_decision_revision(entry)
        provided = body.model_fields_set
        thesis = body.thesis if "thesis" in provided and body.thesis is not None else latest.thesis
        expectation = body.expectation if "expectation" in provided else latest.expectation
        review_date = body.review_date if "review_date" in provided else latest.review_date
        entry = investor_service.update_decision(
            db,
            decision_id,
            thesis=thesis,
            expectation=expectation,
            review_date=review_date,
            change_type=body.change_type,
            change_reason=body.change_reason,
        )
    except InvestorError as exc:
        _raise_http(exc)
    return DecisionDetailRead(**investor_service.serialize_decision(entry, include_revisions=True))


@router.post("/decisions/{decision_id}/close", response_model=DecisionDetailRead)
def close_decision(
    decision_id: int,
    db: Annotated[Session, Depends(get_db)],
    body: DecisionClose | None = None,
) -> DecisionDetailRead:
    payload = body or DecisionClose()
    try:
        entry = investor_service.close_decision(
            db,
            decision_id,
            change_reason=payload.change_reason,
        )
    except InvestorError as exc:
        _raise_http(exc)
    return DecisionDetailRead(**investor_service.serialize_decision(entry, include_revisions=True))


# ---------------------------------------------------------------------------
# Contextual prompts and preferences
# ---------------------------------------------------------------------------


@router.get("/prompts", response_model=PromptRead | None)
def get_active_prompt(db: Annotated[Session, Depends(get_db)]) -> PromptRead | None:
    prompt = investor_service.get_active_prompt(db)
    return PromptRead(**prompt) if prompt is not None else None


@router.post("/prompts/snooze", response_model=PromptActionRead)
def snooze_prompt(
    body: PromptActionRequest,
    db: Annotated[Session, Depends(get_db)],
) -> PromptActionRead:
    try:
        row = investor_service.snooze_prompt(
            db,
            prompt_type=body.prompt_type,
            target_key=body.target_key,
            condition_fingerprint=body.condition_fingerprint,
        )
    except InvestorError as exc:
        _raise_http(exc)
    return PromptActionRead(**investor_service.serialize_prompt_action(row))


@router.post("/prompts/dismiss", response_model=PromptActionRead)
def dismiss_prompt(
    body: PromptActionRequest,
    db: Annotated[Session, Depends(get_db)],
) -> PromptActionRead:
    try:
        row = investor_service.dismiss_prompt(
            db,
            prompt_type=body.prompt_type,
            target_key=body.target_key,
            condition_fingerprint=body.condition_fingerprint,
        )
    except InvestorError as exc:
        _raise_http(exc)
    return PromptActionRead(**investor_service.serialize_prompt_action(row))


@router.get("/preferences", response_model=InvestorPreferencesRead)
def get_preferences(db: Annotated[Session, Depends(get_db)]) -> InvestorPreferencesRead:
    return InvestorPreferencesRead(contextual_prompts_enabled=investor_service.prompts_enabled(db))


@router.put("/preferences", response_model=InvestorPreferencesRead)
def update_preferences(
    body: InvestorPreferencesUpdate,
    db: Annotated[Session, Depends(get_db)],
) -> InvestorPreferencesRead:
    try:
        settings = investor_service.set_prompts_enabled(db, body.contextual_prompts_enabled)
    except InvestorError as exc:
        _raise_http(exc)
    return InvestorPreferencesRead(contextual_prompts_enabled=settings.contextual_prompts_enabled)
