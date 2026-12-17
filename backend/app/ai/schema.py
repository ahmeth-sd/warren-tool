"""Pydantic contracts for AI reports.

M4.1 introduces the investor-oriented multi-timeframe report contract
(``schema_version = "2.0.0"``):

``AIReportDraft``
    The schema handed to Gemini as ``response_schema``.  It contains **no**
    defaults, no ``const``, and no string-length constraints because Gemini's
    structured-output grammar ignores ``minLength``/``maxLength`` and does not
    guarantee ``default``/``const`` handling.  Every business field is
    required, so the model must always emit it.

``AIReportContent``
    The trusted application contract used for validation, storage, and
    markdown rendering.  It adds literals, defaults, length bounds, list
    bounds, backend-computed support/resistance distances, and the
    backend-computed ``data_quality`` block.

Legacy v1 models (``LegacyAIReport*``) are kept only so archived reports
produced before M4.1 remain readable and renderable; they are never produced
for new reports and are not part of the Gemini response schema.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

REPORT_SCHEMA_VERSION = "2.0.0"
LEGACY_REPORT_SCHEMA_VERSION = "1.0.0"

TrendDirection = Literal["up", "down", "sideways", "unclear"]
MomentumDirection = Literal["strengthening", "weakening", "mixed", "unclear"]
VolatilityRegime = Literal["low", "normal", "elevated", "unclear"]
PriceReferenceKind = Literal["support", "resistance", "last_close", "indicator"]

# --- M4.1 (v2) enums ------------------------------------------------------

Outlook = Literal["positive", "neutral", "negative", "insufficient_data"]
ReportTimeframe = Literal["1d", "1wk"]
IndicatorKey = Literal[
    "sma_20",
    "sma_50",
    "sma_200",
    "ema_12",
    "ema_26",
    "rsi_14",
    "macd_line",
    "macd_signal",
    "macd_histogram",
    "bollinger_basis",
    "bollinger_upper",
    "bollinger_lower",
    "atr_14",
]
ScenarioReliability = Literal["low", "medium", "high"]
DataSufficiencyValue = Literal["sufficient", "partial", "insufficient"]


class PriceReferenceV2Draft(BaseModel):
    """A price/indicator reference claimed by the model (v2 LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    level: float
    kind: PriceReferenceKind
    timeframe: ReportTimeframe
    label: str


class HorizonAssessmentDraft(BaseModel):
    """One time-horizon assessment (v2 LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    outlook: Outlook
    what_we_see: str
    investor_meaning: str
    what_could_change: str


class TimeHorizonAnalysisDraft(BaseModel):
    """Short/medium/long-term horizon assessments (v2 LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    short_term: HorizonAssessmentDraft
    medium_term: HorizonAssessmentDraft
    long_term: HorizonAssessmentDraft


class IndicatorInterpretationDraft(BaseModel):
    """Interpretation of one real snapshot indicator value (v2 LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    timeframe: ReportTimeframe
    indicator: IndicatorKey
    value: float
    state: str
    meaning: str
    consistency: str


class SupportResistanceLevelDraft(BaseModel):
    """One support/resistance level commentary (v2 LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    timeframe: ReportTimeframe
    level: float
    kind: Literal["support", "resistance"]
    label: str
    significance: str
    breakout_implication: str


class SupportResistanceAnalysisDraft(BaseModel):
    """Support/resistance analysis (v2 LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    summary: str
    supports: list[SupportResistanceLevelDraft] = Field(max_length=3)
    resistances: list[SupportResistanceLevelDraft] = Field(max_length=3)


class ScenarioV2Draft(BaseModel):
    """One conditional scenario (v2 LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    trigger_condition: str
    key_level: PriceReferenceV2Draft
    expected_technical_behavior: str
    supporting_factors: list[str] = Field(min_length=1, max_length=4)
    invalidation_condition: str
    reliability: ScenarioReliability


class ScenariosDraft(BaseModel):
    """The three required conditional scenarios (v2 LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    bullish: ScenarioV2Draft
    base: ScenarioV2Draft
    bearish: ScenarioV2Draft


class WatchlistItemDraft(BaseModel):
    """One practical follow-up item (v2 LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    title: str
    detail: str
    reference: PriceReferenceV2Draft | None


class AIReportDraft(BaseModel):
    """Gemini response schema for M4.1.  All fields are required and default-free."""

    model_config = ConfigDict(extra="forbid")

    as_of_bar_date: date
    headline: str
    executive_summary: str
    overall_technical_outlook: Outlook
    time_horizon_analysis: TimeHorizonAnalysisDraft
    indicator_interpretation: list[IndicatorInterpretationDraft] = Field(max_length=6)
    support_resistance_analysis: SupportResistanceAnalysisDraft
    scenarios: ScenariosDraft
    watchlist: list[WatchlistItemDraft] = Field(min_length=3, max_length=5)
    data_quality: str
    limitations: str | None


# --- M4.1 (v2) stored content --------------------------------------------


class PriceReferenceV2(BaseModel):
    """Stored price/indicator reference with its own timeframe."""

    model_config = ConfigDict(extra="forbid")

    level: float
    kind: PriceReferenceKind
    timeframe: ReportTimeframe
    label: str = Field(min_length=2, max_length=120)


class HorizonAssessment(BaseModel):
    """Stored time-horizon assessment."""

    model_config = ConfigDict(extra="forbid")

    outlook: Outlook
    what_we_see: str = Field(min_length=20, max_length=900)
    investor_meaning: str = Field(min_length=20, max_length=900)
    what_could_change: str = Field(min_length=20, max_length=900)


class TimeHorizonAnalysis(BaseModel):
    """Stored short/medium/long-term horizons."""

    model_config = ConfigDict(extra="forbid")

    short_term: HorizonAssessment
    medium_term: HorizonAssessment
    long_term: HorizonAssessment


class IndicatorInterpretation(BaseModel):
    """Stored indicator interpretation."""

    model_config = ConfigDict(extra="forbid")

    timeframe: ReportTimeframe
    indicator: IndicatorKey
    value: float
    state: str = Field(min_length=2, max_length=300)
    meaning: str = Field(min_length=20, max_length=700)
    consistency: str = Field(min_length=10, max_length=500)


class SupportResistanceLevel(BaseModel):
    """Stored support/resistance level with backend-computed distance."""

    model_config = ConfigDict(extra="forbid")

    timeframe: ReportTimeframe
    level: float
    kind: Literal["support", "resistance"]
    label: str = Field(min_length=2, max_length=120)
    significance: str = Field(min_length=10, max_length=400)
    breakout_implication: str = Field(min_length=10, max_length=400)
    distance_pct: float


class SupportResistanceAnalysis(BaseModel):
    """Stored support/resistance analysis."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=20, max_length=900)
    supports: list[SupportResistanceLevel] = Field(default_factory=list, max_length=3)
    resistances: list[SupportResistanceLevel] = Field(default_factory=list, max_length=3)


class ScenarioV2(BaseModel):
    """Stored conditional scenario."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=3, max_length=100)
    trigger_condition: str = Field(min_length=10, max_length=400)
    key_level: PriceReferenceV2
    expected_technical_behavior: str = Field(min_length=10, max_length=500)
    supporting_factors: list[str] = Field(min_length=1, max_length=4)
    invalidation_condition: str = Field(min_length=10, max_length=400)
    reliability: ScenarioReliability


class Scenarios(BaseModel):
    """Stored bullish/base/bearish scenarios."""

    model_config = ConfigDict(extra="forbid")

    bullish: ScenarioV2
    base: ScenarioV2
    bearish: ScenarioV2


class WatchlistItem(BaseModel):
    """Stored watchlist item."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=80)
    detail: str = Field(min_length=10, max_length=260)
    reference: PriceReferenceV2 | None = None


class DataQualityReport(BaseModel):
    """Backend-computed data quality and freshness block (never model-authored)."""

    model_config = ConfigDict(extra="forbid")

    last_completed_bar_date: date
    report_generated_date: date
    daily_last_bar_date: date | None
    weekly_last_bar_date: date | None
    timeframes_used: list[ReportTimeframe]
    data_source: str | None
    daily_data_age_days: int | None
    weekly_data_age_days: int | None
    daily_data_sufficiency: DataSufficiencyValue | None
    weekly_data_sufficiency: DataSufficiencyValue | None
    stale: bool
    daily_stale: bool
    weekly_stale: bool
    incomplete_bars_excluded: int
    excluded_daily_incomplete_bars: int
    excluded_weekly_incomplete_bars: int
    weekly_history_sufficient_for_long_term: bool
    weekly_bar_count: int | None
    daily_bar_count: int
    data_gap_note: str | None = None
    warnings: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    model_note: str | None = Field(default=None, max_length=800)


class AIReportContent(BaseModel):
    """Validated M4.1 report content persisted in ``ai_reports.report_json``."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["2.0.0"] = REPORT_SCHEMA_VERSION
    language: Literal["tr"] = "tr"
    as_of_bar_date: date
    headline: str = Field(min_length=10, max_length=180)
    executive_summary: str = Field(min_length=80, max_length=1000)
    overall_technical_outlook: Outlook
    time_horizon_analysis: TimeHorizonAnalysis
    indicator_interpretation: list[IndicatorInterpretation] = Field(max_length=6)
    support_resistance_analysis: SupportResistanceAnalysis
    scenarios: Scenarios
    watchlist: list[WatchlistItem] = Field(min_length=3, max_length=5)
    data_quality: DataQualityReport
    limitations: str | None = Field(default=None, max_length=800)


# --- Legacy v1 contracts (archive compatibility only) ---------------------


class LegacyEvidenceItemDraft(BaseModel):
    """One qualitative signal with a short title and explanation (v1 draft)."""

    model_config = ConfigDict(extra="forbid")

    title: str
    detail: str


class LegacyPriceReferenceDraft(BaseModel):
    """A price/indicator reference the v1 model claimed to read from the snapshot."""

    model_config = ConfigDict(extra="forbid")

    level: float
    kind: PriceReferenceKind
    label: str


class LegacyTrendDraft(BaseModel):
    """v1 trend assessment (LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    direction: TrendDirection
    summary: str
    evidence: list[LegacyEvidenceItemDraft] = Field(max_length=5)


class LegacyMomentumDraft(BaseModel):
    """v1 momentum assessment (LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    direction: MomentumDirection
    summary: str
    evidence: list[LegacyEvidenceItemDraft] = Field(max_length=5)


class LegacyVolatilityDraft(BaseModel):
    """v1 volatility assessment (LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    regime: VolatilityRegime
    summary: str
    evidence: list[LegacyEvidenceItemDraft] = Field(max_length=5)


class LegacySupportResistanceDraft(BaseModel):
    """v1 support/resistance reading (LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    summary: str
    key_supports: list[LegacyPriceReferenceDraft] = Field(max_length=3)
    key_resistances: list[LegacyPriceReferenceDraft] = Field(max_length=3)


class LegacyScenarioDraft(BaseModel):
    """v1 conditional scenario (LLM schema)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    condition: str
    expected_behavior: str
    invalidation: str | None


class LegacyAIReportDraft(BaseModel):
    """Legacy Gemini response schema (v1.0.0)."""

    model_config = ConfigDict(extra="forbid")

    as_of_bar_date: date
    headline: str
    overall_view: str
    trend: LegacyTrendDraft
    momentum: LegacyMomentumDraft
    volatility: LegacyVolatilityDraft
    support_resistance: LegacySupportResistanceDraft
    positive_signals: list[LegacyEvidenceItemDraft] = Field(max_length=6)
    risks: list[LegacyEvidenceItemDraft] = Field(max_length=6)
    conflicting_signals: list[LegacyEvidenceItemDraft] = Field(max_length=4)
    scenarios: list[LegacyScenarioDraft] = Field(min_length=2, max_length=3)
    conclusion: str
    data_limitations: str | None


class EvidenceItem(BaseModel):
    """Stored qualitative signal with length bounds."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=140)
    detail: str = Field(min_length=10, max_length=700)


class PriceReference(BaseModel):
    """Stored price/indicator reference."""

    model_config = ConfigDict(extra="forbid")

    level: float
    kind: PriceReferenceKind
    label: str = Field(min_length=2, max_length=120)


class Trend(BaseModel):
    """Stored trend assessment."""

    model_config = ConfigDict(extra="forbid")

    direction: TrendDirection
    summary: str = Field(min_length=20, max_length=1200)
    evidence: list[EvidenceItem] = Field(max_length=5)


class Momentum(BaseModel):
    """Stored momentum assessment."""

    model_config = ConfigDict(extra="forbid")

    direction: MomentumDirection
    summary: str = Field(min_length=20, max_length=1200)
    evidence: list[EvidenceItem] = Field(max_length=5)


class Volatility(BaseModel):
    """Stored volatility assessment."""

    model_config = ConfigDict(extra="forbid")

    regime: VolatilityRegime
    summary: str = Field(min_length=20, max_length=1200)
    evidence: list[EvidenceItem] = Field(max_length=5)


class SupportResistanceAssessment(BaseModel):
    """Stored support/resistance reading."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=20, max_length=1200)
    key_supports: list[PriceReference] = Field(default_factory=list, max_length=3)
    key_resistances: list[PriceReference] = Field(default_factory=list, max_length=3)


class LegacyScenario(BaseModel):
    """Stored v1 conditional scenario."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=3, max_length=100)
    condition: str = Field(min_length=10, max_length=500)
    expected_behavior: str = Field(min_length=10, max_length=700)
    invalidation: str | None = Field(default=None, max_length=400)


class LegacyAIReportContent(BaseModel):
    """Legacy v1.0.0 report content kept for archive read/render compatibility."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0.0"] = LEGACY_REPORT_SCHEMA_VERSION
    language: Literal["tr"] = "tr"
    as_of_bar_date: date
    headline: str = Field(min_length=10, max_length=180)
    overall_view: str = Field(min_length=20, max_length=1500)
    trend: Trend
    momentum: Momentum
    volatility: Volatility
    support_resistance: SupportResistanceAssessment
    positive_signals: list[EvidenceItem] = Field(default_factory=list, max_length=6)
    risks: list[EvidenceItem] = Field(default_factory=list, max_length=6)
    conflicting_signals: list[EvidenceItem] = Field(default_factory=list, max_length=4)
    scenarios: list[LegacyScenario] = Field(min_length=2, max_length=3)
    conclusion: str = Field(min_length=20, max_length=1500)
    data_limitations: str | None = Field(default=None, max_length=800)


StoredAIReportContent = AIReportContent | LegacyAIReportContent
