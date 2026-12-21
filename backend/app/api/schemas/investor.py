"""Pydantic schemas for the M9.1 investor profile and decision journal API."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

RiskTolerance = Literal["low", "moderate", "high"]
InvestmentHorizon = Literal["short", "medium", "long"]
LiquidityNeed = Literal["low", "medium", "high"]
ProfileChangeSource = Literal["manual_edit", "self_assessment"]
DecisionStatus = Literal["open", "closed"]
DecisionChangeType = Literal["updated", "view_changed"]
PromptType = Literal["decision_review_due", "new_position_rationale"]


class InvestorProfileUpdate(BaseModel):
    risk_tolerance: RiskTolerance
    investment_horizon: InvestmentHorizon
    liquidity_need: LiquidityNeed
    objectives: Annotated[str | None, Field(max_length=500)] = None
    constraints: Annotated[str | None, Field(max_length=500)] = None
    change_source: ProfileChangeSource = "manual_edit"
    change_note: Annotated[str | None, Field(max_length=500)] = None


class InvestorProfileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    version_no: int
    risk_tolerance: str
    investment_horizon: str
    liquidity_need: str
    objectives: str | None
    constraints: str | None
    change_source: str
    change_note: str | None
    created_at: datetime


class DecisionCreate(BaseModel):
    instrument_id: Annotated[int | None, Field(ge=1)] = None
    manual_asset_id: Annotated[int | None, Field(ge=1)] = None
    thesis: Annotated[str, Field(min_length=1, max_length=1000)]
    expectation: Annotated[str | None, Field(max_length=1000)] = None
    review_date: date | None = None


class DecisionUpdate(BaseModel):
    thesis: Annotated[str | None, Field(min_length=1, max_length=1000)] = None
    expectation: Annotated[str | None, Field(max_length=1000)] = None
    review_date: date | None = None
    change_type: DecisionChangeType = "updated"
    change_reason: Annotated[str, Field(min_length=1, max_length=1000)]


class DecisionClose(BaseModel):
    change_reason: Annotated[str | None, Field(max_length=1000)] = None


class DecisionRevisionRead(BaseModel):
    id: int
    decision_id: int
    version_no: int
    thesis: str
    expectation: str | None
    review_date: date | None
    change_type: str
    change_reason: str | None
    created_at: datetime


class DecisionRead(BaseModel):
    id: int
    instrument_id: int | None
    manual_asset_id: int | None
    target_kind: str
    target_label: str
    status: DecisionStatus
    thesis: str
    expectation: str | None
    review_date: date | None
    version_no: int
    change_type: str
    change_reason: str | None
    created_at: datetime
    updated_at: datetime


class DecisionDetailRead(DecisionRead):
    revisions: list[DecisionRevisionRead] = Field(default_factory=list)


class PromptDecisionRead(BaseModel):
    id: int
    thesis: str
    expectation: str | None
    review_date: date | None
    target_label: str


class PromptRead(BaseModel):
    prompt_type: PromptType
    target_key: str
    condition_fingerprint: str
    title: str
    message: str
    target_kind: str
    target_label: str
    decision: PromptDecisionRead | None = None


class PromptActionRequest(BaseModel):
    prompt_type: PromptType
    target_key: Annotated[str, Field(min_length=1, max_length=120)]
    condition_fingerprint: Annotated[str, Field(min_length=1, max_length=64)]


class PromptActionRead(BaseModel):
    prompt_type: PromptType
    target_key: str
    condition_fingerprint: str
    action: Literal["snoozed", "dismissed"]
    snoozed_until: datetime | None


class InvestorPreferencesRead(BaseModel):
    contextual_prompts_enabled: bool


class InvestorPreferencesUpdate(BaseModel):
    contextual_prompts_enabled: bool
