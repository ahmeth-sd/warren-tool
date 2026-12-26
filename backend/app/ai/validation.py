"""Semantic validation of the LLM report against verified snapshots.

The model output is untrusted.  Besides the Pydantic schema, the backend
enforces for M4.1 (v2):

* daily/weekly timeframe identity and report date match the daily snapshot,
* every structured price reference maps to a real level/indicator of its own
  timeframe, and support/resistance distances equal the backend calculation,
* every interpreted indicator value equals the snapshot's own value,
* free-text numbers are classified (price / derived percentage / period /
  count / date); prices, dates, and percentages that cannot be traced back to
  the verified snapshots/derived metrics are rejected,
* horizon outlooks must be ``insufficient_data`` exactly when backend
  readiness says the horizon lacks enough verified data,
* required limitation statements exist whenever data is partial, stale,
  incomplete-excluded, or lacks weekly history,
* no guaranteed-return, order-instruction, target-price, probability, or
  invented-volume-confirmation phrasing is accepted.

Legacy v1 reports keep their original validation semantics so archived
content remains consistent.  Rejecting an unverifiable claim means the report
is not persisted at all.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date

from app.ai.context import (
    ReportInputContext,
    allowed_percentage_values,
    build_report_context,
    level_distance_pct,
)
from app.ai.schema import (
    AIReportContent,
    EvidenceItem,
    LegacyAIReportContent,
    PriceReference,
    PriceReferenceV2,
    StoredAIReportContent,
)
from app.analysis.snapshot import PriceLevelZoneSnapshot, TechnicalAnalysisSnapshot

RELATIVE_TOLERANCE = 0.001
ABSOLUTE_TOLERANCE = 0.001
MAX_PERIOD_NUMBER = 250
MAX_COUNT_NUMBER = 10
PERCENT_TOLERANCE = 0.051
DISTANCE_TOLERANCE = 0.001

TURKISH_MONTHS = {
    "ocak": 1,
    "şubat": 2,
    "mart": 3,
    "nisan": 4,
    "mayıs": 5,
    "haziran": 6,
    "temmuz": 7,
    "ağustos": 8,
    "eylül": 9,
    "ekim": 10,
    "kasım": 11,
    "aralık": 12,
}

PROHIBITED_PHRASES = (
    "kesin yükselecek",
    "kesin düşecek",
    "kesin çıkacak",
    "kesin artacak",
    "kesinlikle al",
    "kesinlikle sat",
    "garanti eder",
    "garanti getiri",
    "garantili getiri",
    "garanti kazanç",
    "hedef fiyat",
    "fiyat hedefi",
    "alım yapılmalı",
    "alım yapın",
    "satın alın",
    "satış yapın",
    "pozisyon açın",
    "pozisyon açılmalı",
    "stop-loss",
    "stop loss",
    "olasılık",
    "olasılığı",
    "olasılıkla",
    "hacim teyit",
    "hacim teyidi",
    "hacim onay",
    "hacim onayı",
    "hacimle desteklen",
    "hacimli",
    "hacimsiz",
    "hacim davran",
    "hacim art",
    "hacim azal",
)

DATE_ISO_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
DATE_NUMERIC_RE = re.compile(r"\b\d{1,2}[./]\d{1,2}[./]\d{4}\b")
DATE_TEXT_RE = re.compile(
    r"\b(?P<day>\d{1,2})\s+(?P<month>Ocak|Şubat|Mart|Nisan|Mayıs|Haziran|Temmuz|Ağustos|"
    r"Eylül|Ekim|Kasım|Aralık)\s+(?P<year>\d{4})\b",
    re.IGNORECASE,
)
# Matches plain integers of any length plus decimal/thousands forms.  There is
# deliberately no word-boundary guard: letter-attached numbers such as
# "USD999,99" must still be validated, and dates are stripped before this runs.
NUMBER_RE = re.compile(r"(?P<num>\d+(?:[.,]\d+)*)")
PERIOD_KEYWORD_RE = re.compile(
    r"\b(sma|ema|rsi|macd|atr|bollinger|bb|gün|gun|günlük|gunluk|hafta|haftalık|"
    r"ay|aylık|periyot|bar|yıl|yil)\b",
    re.IGNORECASE,
)

OUTLOOK_VALUES = ("positive", "neutral", "negative", "insufficient_data")
HORIZONS = ("short_term", "medium_term", "long_term")


@dataclass(frozen=True)
class ValidationProblem:
    """One deterministic validation failure with a machine-readable code."""

    code: str
    message: str


class ReportValidationError(Exception):
    """Raised when a schema-valid report contradicts the verified data."""

    def __init__(self, problems: list[ValidationProblem]) -> None:
        self.problems = problems
        detail = "; ".join(f"{problem.code}: {problem.message}" for problem in problems)
        super().__init__(detail)


@dataclass(frozen=True)
class _ReferenceIndex:
    prices: tuple[float, ...]
    indicator_values: tuple[float, ...]
    parameters: tuple[float, ...]
    counts: tuple[float, ...]
    dates: frozenset[date]
    supports: tuple[PriceLevelZoneSnapshot, ...]
    resistances: tuple[PriceLevelZoneSnapshot, ...]
    last_close: float | None


def validate_report_content(
    content: StoredAIReportContent,
    snapshot: TechnicalAnalysisSnapshot,
    weekly_snapshot: TechnicalAnalysisSnapshot | None = None,
) -> None:
    """Validate ``content`` against verified snapshot(s); raise on unverifiable claims."""
    if isinstance(content, LegacyAIReportContent):
        _validate_legacy(content, snapshot)
        return
    _validate_v2(content, snapshot, weekly_snapshot)


# --- legacy v1 validation (preserved for archive compatibility) -----------


def _validate_legacy(content: LegacyAIReportContent, snapshot: TechnicalAnalysisSnapshot) -> None:
    index = _build_index(snapshot)
    problems: list[ValidationProblem] = []

    if snapshot.as_of_bar_date is None or content.as_of_bar_date != snapshot.as_of_bar_date:
        problems.append(
            ValidationProblem(
                code="as_of_date_mismatch",
                message="Rapor tarihi snapshot veri tarihiyle eşleşmiyor.",
            )
        )

    if snapshot.data_sufficiency != "sufficient":
        limitations = (content.data_limitations or "").strip()
        if len(limitations) < 20:
            problems.append(
                ValidationProblem(
                    code="missing_data_limitations",
                    message="Kısmi veride veri sınırlamaları bölümü zorunludur.",
                )
            )

    for position, reference in enumerate(content.support_resistance.key_supports):
        _check_price_reference(
            reference,
            index=index,
            path=f"key_supports[{position}]",
            problems=problems,
        )
    for position, reference in enumerate(content.support_resistance.key_resistances):
        _check_price_reference(
            reference,
            index=index,
            path=f"key_resistances[{position}]",
            problems=problems,
        )

    for path, text in _iter_legacy_texts(content):
        _check_dates(path, text, index.dates, problems)
        _check_numbers(path, text, index, allowed_percentages=None, problems=problems)

    all_text = " ".join(text for _, text in _iter_legacy_texts(content)).lower()
    _check_prohibited_phrases(all_text, problems)

    if problems:
        raise ReportValidationError(problems)


# --- v2 validation (M4.1) -------------------------------------------------


def _validate_v2(
    content: AIReportContent,
    daily_snapshot: TechnicalAnalysisSnapshot,
    weekly_snapshot: TechnicalAnalysisSnapshot | None,
) -> None:
    context = build_report_context(daily_snapshot, weekly_snapshot)
    problems: list[ValidationProblem] = []

    if (
        daily_snapshot.as_of_bar_date is None
        or content.as_of_bar_date != daily_snapshot.as_of_bar_date
    ):
        problems.append(
            ValidationProblem(
                code="as_of_date_mismatch",
                message="Rapor tarihi günlük snapshot'ın son tamamlanmış bar tarihiyle eşleşmiyor.",
            )
        )

    if content.data_quality.model_dump(exclude={"model_note"}) != context.data_quality.model_dump(
        exclude={"model_note"}
    ):
        problems.append(
            ValidationProblem(
                code="data_quality_mismatch",
                message="Veri kalitesi bloğu backend tarafından hesaplanan değerlerle uyuşmuyor.",
            )
        )

    _check_horizons(content, context, problems)

    indexes: dict[str, _ReferenceIndex] = {"1d": _build_index(daily_snapshot)}
    if context.weekly is not None:
        indexes["1wk"] = _build_index(context.weekly)

    allowed_percentages = set(allowed_percentage_values(context))
    for reference in (
        *content.support_resistance_analysis.supports,
        *content.support_resistance_analysis.resistances,
    ):
        _add_percentage_variants(allowed_percentages, reference.distance_pct)

    _check_v2_structured(content, context, indexes, problems)
    _check_v2_scenario_rules(content, context, problems)
    _check_limitations(content, context, problems)

    known_dates = _known_dates(indexes, context)
    for path, text in _iter_v2_texts(content):
        _check_dates(path, text, known_dates, problems)
        _check_numbers(
            path,
            text,
            _combine_indexes(indexes),
            allowed_percentages=allowed_percentages,
            problems=problems,
        )

    all_text = " ".join(text for _, text in _iter_v2_texts(content)).lower()
    _check_prohibited_phrases(all_text, problems)

    if problems:
        raise ReportValidationError(problems)


_GAP_SCOPE_MARKERS = (
    "sonrası",
    "sonraki",
    " sonra ",
    "güncel veri",
    "güncel piyasa",
    "güncellenmemiş veri",
    "piyasa hareket",
    "analize dahil değil",
    "yeni veri",
)


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"[.!?\n]+", text) if part.strip()]


def _is_gap_scoped_sentence(sentence: str) -> bool:
    """True when a sentence describes the post-bar data gap, not horizon readiness."""
    padded = f" {sentence} "
    return any(marker in padded for marker in _GAP_SCOPE_MARKERS)


def _check_horizons(
    content: AIReportContent,
    context: ReportInputContext,
    problems: list[ValidationProblem],
) -> None:
    any_sufficient = False
    for key in HORIZONS:
        assessment = getattr(content.time_horizon_analysis, key)
        readiness = context.readiness[key]
        any_sufficient = any_sufficient or readiness.sufficient
        if not readiness.sufficient:
            if assessment.outlook != "insufficient_data":
                problems.append(
                    ValidationProblem(
                        code="insufficient_horizon_outlook",
                        message=(
                            f"{key}: yeterli veri olmadığı halde görünüm "
                            f"'{assessment.outlook}' olarak verilmiş."
                        ),
                    )
                )
            if key == "long_term" and (
                "yeterli tarihsel veri bulunmuyor" not in assessment.what_we_see.casefold()
            ):
                problems.append(
                    ValidationProblem(
                        code="missing_insufficient_data_statement",
                        message=(
                            "Uzun vade veri yetersizken 'yeterli tarihsel veri bulunmuyor' "
                            "ifadesi açıkça belirtilmelidir."
                        ),
                    )
                )
        elif assessment.outlook == "insufficient_data":
            problems.append(
                ValidationProblem(
                    code="horizon_outlook_contradicts_data",
                    message=f"{key}: yeterli veri olduğu halde görünüm 'insufficient_data'.",
                )
            )
        if readiness.sufficient:
            horizon_text = " ".join(
                (
                    assessment.what_we_see,
                    assessment.investor_meaning,
                    assessment.what_could_change,
                )
            ).casefold()
            for sentence in _sentences(horizon_text):
                if _is_gap_scoped_sentence(sentence):
                    continue
                matched = next(
                    (
                        phrase
                        for phrase in (
                            "yeterli tarihsel veri bulunmuyor",
                            "yeterli veri bulunmuyor",
                            "yeterli veri yok",
                        )
                        if phrase in sentence
                    ),
                    None,
                )
                if matched is not None:
                    problems.append(
                        ValidationProblem(
                            code="contradictory_insufficient_data_statement",
                            message=(
                                f"{key}: veri yeterliyken veri yetersizliği ifadesi "
                                f"kullanılamaz ('{matched}')."
                            ),
                        )
                    )
                    break

    overall = content.overall_technical_outlook
    if not any_sufficient and overall != "insufficient_data":
        problems.append(
            ValidationProblem(
                code="insufficient_overall_outlook",
                message="Tüm vadelerde veri yetersizken genel görünüm de insufficient_data olmalı.",
            )
        )
    if any_sufficient and overall == "insufficient_data":
        problems.append(
            ValidationProblem(
                code="overall_outlook_contradicts_data",
                message="Yeterli veri bulunan vadede genel görünüm insufficient_data olamaz.",
            )
        )


def _check_v2_structured(
    content: AIReportContent,
    context: ReportInputContext,
    indexes: dict[str, _ReferenceIndex],
    problems: list[ValidationProblem],
) -> None:
    for side_name, side, expected_kind in (
        ("supports", content.support_resistance_analysis.supports, "support"),
        ("resistances", content.support_resistance_analysis.resistances, "resistance"),
    ):
        for position, item in enumerate(side):
            path = f"support_resistance_analysis.{side_name}[{position}]"
            if item.kind != expected_kind:
                problems.append(
                    ValidationProblem(
                        code="support_resistance_kind_mismatch",
                        message=f"{path}: tür '{expected_kind}' olmalı, '{item.kind}' verilmiş.",
                    )
                )
            snapshot = _snapshot_for_timeframe(context, item.timeframe)
            if snapshot is None or snapshot.last_close is None:
                problems.append(
                    ValidationProblem(
                        code="support_reference_timeframe_unavailable",
                        message=f"{path}: {item.timeframe} verisi mevcut değil.",
                    )
                )
                continue
            matched = _v2_reference_matches(
                reference=PriceReferenceV2(
                    level=item.level,
                    kind=item.kind,
                    timeframe=item.timeframe,
                    label=item.label,
                ),
                index=indexes.get(item.timeframe),
                expected_side=side_name,
            )
            if not matched:
                problems.append(
                    ValidationProblem(
                        code="price_reference_unmatched",
                        message=(
                            f"{path}: {item.level} değeri {item.timeframe} snapshot'ındaki "
                            f"{side_name} seviyeleriyle eşleşmiyor."
                        ),
                    )
                )
            expected_distance = level_distance_pct(item.level, context.daily.last_close)
            if abs(item.distance_pct - expected_distance) > DISTANCE_TOLERANCE:
                problems.append(
                    ValidationProblem(
                        code="support_distance_mismatch",
                        message=(
                            f"{path}: distance_pct backend tarafından hesaplanan "
                            f"{expected_distance} değeriyle uyuşmuyor."
                        ),
                    )
                )

    if context.readiness["short_term"].sufficient and len(content.indicator_interpretation) < 2:
        problems.append(
            ValidationProblem(
                code="insufficient_indicator_interpretation",
                message="Kısa vadeli veri yeterliyken en az iki gösterge yorumu gereklidir.",
            )
        )

    for position, interpretation in enumerate(content.indicator_interpretation):
        path = f"indicator_interpretation[{position}]"
        snapshot = _snapshot_for_timeframe(context, interpretation.timeframe)
        if snapshot is None:
            problems.append(
                ValidationProblem(
                    code="indicator_timeframe_unavailable",
                    message=f"{path}: {interpretation.timeframe} verisi mevcut değil.",
                )
            )
            continue
        expected = _indicator_value(snapshot, interpretation.indicator)
        if expected is None:
            problems.append(
                ValidationProblem(
                    code="indicator_value_unavailable",
                    message=(
                        f"{path}: {interpretation.timeframe} {interpretation.indicator} "
                        "değeri snapshot'ta mevcut değil."
                    ),
                )
            )
            continue
        if not math.isfinite(interpretation.value) or not _matches(
            interpretation.value, (expected,)
        ):
            problems.append(
                ValidationProblem(
                    code="indicator_value_unmatched",
                    message=(
                        f"{path}: {interpretation.value} değeri {interpretation.timeframe} "
                        f"{interpretation.indicator} snapshot değeriyle eşleşmiyor."
                    ),
                )
            )

    scenario_items = (
        ("bullish", content.scenarios.bullish),
        ("base", content.scenarios.base),
        ("bearish", content.scenarios.bearish),
    )
    for label, scenario in scenario_items:
        _check_v2_reference(
            scenario.key_level,
            indexes=indexes,
            path=f"scenarios.{label}.key_level",
            problems=problems,
        )
    for position, item in enumerate(content.watchlist):
        if item.reference is not None:
            _check_v2_reference(
                item.reference,
                indexes=indexes,
                path=f"watchlist[{position}].reference",
                problems=problems,
            )


def _check_v2_reference(
    reference: PriceReferenceV2,
    *,
    indexes: dict[str, _ReferenceIndex],
    path: str,
    problems: list[ValidationProblem],
) -> None:
    if not math.isfinite(reference.level) or reference.level <= 0:
        problems.append(
            ValidationProblem(
                code="price_reference_unmatched",
                message=f"{path}: geçersiz fiyat referansı.",
            )
        )
        return
    index = indexes.get(reference.timeframe)
    if index is None:
        problems.append(
            ValidationProblem(
                code="price_reference_unmatched",
                message=f"{path}: {reference.timeframe} snapshot'ı mevcut değil.",
            )
        )
        return
    if not _v2_reference_matches(reference=reference, index=index, expected_side=None):
        problems.append(
            ValidationProblem(
                code="price_reference_unmatched",
                message=(
                    f"{path}: {reference.level} değeri {reference.timeframe} snapshot'ındaki "
                    f"{reference.kind} seviyeleriyle eşleşmiyor."
                ),
            )
        )


def _v2_reference_matches(
    *,
    reference: PriceReferenceV2,
    index: _ReferenceIndex | None,
    expected_side: str | None,
) -> bool:
    if index is None:
        return False
    value = reference.level
    if not math.isfinite(value) or value <= 0:
        return False
    if reference.kind == "last_close":
        return index.last_close is not None and _matches(value, (index.last_close,))
    if reference.kind == "indicator":
        return _matches(value, index.indicator_values)
    if reference.kind == "support":
        if expected_side == "resistances":
            return False
        return any(_zone_contains(zone, value) for zone in index.supports)
    if reference.kind == "resistance":
        if expected_side == "supports":
            return False
        return any(_zone_contains(zone, value) for zone in index.resistances)
    return False


def _check_v2_scenario_rules(
    content: AIReportContent,
    context: ReportInputContext,
    problems: list[ValidationProblem],
) -> None:
    scenarios = (
        ("bullish", content.scenarios.bullish),
        ("base", content.scenarios.base),
        ("bearish", content.scenarios.bearish),
    )
    names = [_normalize_text(item.name) for _, item in scenarios]
    triggers = [_normalize_text(item.trigger_condition) for _, item in scenarios]
    if len(set(names)) < len(names):
        problems.append(
            ValidationProblem(
                code="scenarios_not_distinct",
                message="Olumlu, ana ve olumsuz senaryoların adları birbirinden farklı olmalı.",
            )
        )
    if len(set(triggers)) < len(triggers):
        problems.append(
            ValidationProblem(
                code="scenarios_not_distinct",
                message="Senaryoların devreye girme koşulları birbirinden farklı olmalı.",
            )
        )

    short_ready = context.readiness["short_term"].sufficient
    medium_ready = context.readiness["medium_term"].sufficient
    long_ready = context.readiness["long_term"].sufficient
    for label, scenario in scenarios:
        if not (short_ready and medium_ready):
            if scenario.reliability != "low":
                problems.append(
                    ValidationProblem(
                        code="insufficient_scenario_reliability",
                        message=(
                            f"scenarios.{label}: kısa/orta vade verisi yetersizken "
                            "güvenilirlik 'low' olmalı."
                        ),
                    )
                )
        elif not long_ready and scenario.reliability == "high":
            problems.append(
                ValidationProblem(
                    code="insufficient_scenario_reliability",
                    message=(
                        f"scenarios.{label}: uzun vade verisi yetersizken güvenilirlik "
                        "'high' olamaz."
                    ),
                )
            )


def _check_limitations(
    content: AIReportContent,
    context: ReportInputContext,
    problems: list[ValidationProblem],
) -> None:
    dq = context.data_quality
    # Incomplete-bar exclusion is always reported deterministically in the
    # backend-computed data_quality block (warnings/notes/fields), so it does
    # not force the model to author a separate limitations paragraph by itself.
    required = (
        context.daily.data_sufficiency != "sufficient"
        or context.weekly is None
        or context.weekly.data_sufficiency != "sufficient"
        or dq.stale
        or not dq.weekly_history_sufficient_for_long_term
        or any(not item.sufficient for item in context.readiness.values())
    )
    limitations = (content.limitations or "").strip()
    if required and len(limitations) < 20:
        problems.append(
            ValidationProblem(
                code="missing_data_limitations",
                message="Eksik/stale/yetersiz veride veri sınırlamaları bölümü zorunludur.",
            )
        )
    elif limitations and len(limitations) < 20:
        problems.append(
            ValidationProblem(
                code="data_limitations_too_short",
                message="Veri sınırlamaları metni çok kısa.",
            )
        )


def _known_dates(
    indexes: dict[str, _ReferenceIndex],
    context: ReportInputContext,
) -> frozenset[date]:
    dates: set[date] = {context.data_quality.report_generated_date}
    for index in indexes.values():
        dates.update(index.dates)
    return frozenset(dates)


def _combine_indexes(indexes: dict[str, _ReferenceIndex]) -> _ReferenceIndex:
    prices: set[float] = set()
    indicator_values: set[float] = set()
    parameters: set[float] = set()
    counts: set[float] = set()
    dates: set[date] = set()
    supports: list[PriceLevelZoneSnapshot] = []
    resistances: list[PriceLevelZoneSnapshot] = []
    for index in indexes.values():
        prices.update(index.prices)
        indicator_values.update(index.indicator_values)
        parameters.update(index.parameters)
        counts.update(index.counts)
        dates.update(index.dates)
        supports.extend(index.supports)
        resistances.extend(index.resistances)
    daily_index = indexes.get("1d")
    return _ReferenceIndex(
        prices=tuple(sorted(prices)),
        indicator_values=tuple(sorted(indicator_values)),
        parameters=tuple(sorted(parameters)),
        counts=tuple(sorted(counts)),
        dates=frozenset(dates),
        supports=tuple(supports),
        resistances=tuple(resistances),
        last_close=daily_index.last_close if daily_index is not None else None,
    )


def _indicator_value(snapshot: TechnicalAnalysisSnapshot, indicator: str) -> float | None:
    ind = snapshot.indicators
    mapping: dict[str, float | None] = {
        "sma_20": ind.sma_20,
        "sma_50": ind.sma_50,
        "sma_200": ind.sma_200,
        "ema_12": ind.ema_12,
        "ema_26": ind.ema_26,
        "rsi_14": ind.rsi_14,
        "macd_line": ind.macd.line,
        "macd_signal": ind.macd.signal,
        "macd_histogram": ind.macd.histogram,
        "bollinger_basis": ind.bollinger_bands.basis,
        "bollinger_upper": ind.bollinger_bands.upper,
        "bollinger_lower": ind.bollinger_bands.lower,
        "atr_14": ind.atr_14,
    }
    return mapping.get(indicator)


def _snapshot_for_timeframe(
    context: ReportInputContext, timeframe: str
) -> TechnicalAnalysisSnapshot | None:
    if timeframe == "1wk":
        return context.weekly
    return context.daily


def _add_percentage_variants(target: set[float], value: float) -> None:
    for candidate in (value, abs(value), round(value, 1), round(abs(value), 1)):
        target.add(round(candidate, 4))


def _iter_v2_texts(content: AIReportContent):
    yield "headline", content.headline
    yield "executive_summary", content.executive_summary
    for key in HORIZONS:
        assessment = getattr(content.time_horizon_analysis, key)
        yield f"time_horizon_analysis.{key}.what_we_see", assessment.what_we_see
        yield f"time_horizon_analysis.{key}.investor_meaning", assessment.investor_meaning
        yield f"time_horizon_analysis.{key}.what_could_change", assessment.what_could_change
    for position, item in enumerate(content.indicator_interpretation):
        prefix = f"indicator_interpretation[{position}]"
        yield f"{prefix}.state", item.state
        yield f"{prefix}.meaning", item.meaning
        yield f"{prefix}.consistency", item.consistency
    yield "support_resistance_analysis.summary", content.support_resistance_analysis.summary
    for side_name, side in (
        ("supports", content.support_resistance_analysis.supports),
        ("resistances", content.support_resistance_analysis.resistances),
    ):
        for position, item in enumerate(side):
            prefix = f"support_resistance_analysis.{side_name}[{position}]"
            yield f"{prefix}.label", item.label
            yield f"{prefix}.significance", item.significance
            yield f"{prefix}.breakout_implication", item.breakout_implication
    for label, scenario in (
        ("bullish", content.scenarios.bullish),
        ("base", content.scenarios.base),
        ("bearish", content.scenarios.bearish),
    ):
        prefix = f"scenarios.{label}"
        yield f"{prefix}.name", scenario.name
        yield f"{prefix}.trigger_condition", scenario.trigger_condition
        yield f"{prefix}.expected_technical_behavior", scenario.expected_technical_behavior
        for position, factor in enumerate(scenario.supporting_factors):
            yield f"{prefix}.supporting_factors[{position}]", factor
        yield f"{prefix}.invalidation_condition", scenario.invalidation_condition
        yield f"{prefix}.key_level.label", scenario.key_level.label
    for position, item in enumerate(content.watchlist):
        prefix = f"watchlist[{position}]"
        yield f"{prefix}.title", item.title
        yield f"{prefix}.detail", item.detail
        if item.reference is not None:
            yield f"{prefix}.reference.label", item.reference.label
    if content.data_quality.model_note:
        yield "data_quality.model_note", content.data_quality.model_note
    if content.limitations:
        yield "limitations", content.limitations


def _normalize_text(value: str) -> str:
    return " ".join(value.casefold().split())


# --- shared semantic helpers ----------------------------------------------


def _build_index(snapshot: TechnicalAnalysisSnapshot) -> _ReferenceIndex:
    prices: list[float] = []
    indicator_values: list[float] = []

    def add_price(value: float | None) -> None:
        if value is not None and math.isfinite(value):
            prices.append(float(value))

    def add_indicator(value: float | None) -> None:
        if value is not None and math.isfinite(value):
            indicator_values.append(float(value))
            prices.append(float(value))

    indicators = snapshot.indicators
    add_price(snapshot.last_close)
    add_indicator(indicators.sma_20)
    add_indicator(indicators.sma_50)
    add_indicator(indicators.sma_200)
    add_indicator(indicators.ema_12)
    add_indicator(indicators.ema_26)
    add_indicator(indicators.ema_50)
    add_indicator(indicators.rsi_14)
    add_indicator(indicators.macd.line)
    add_indicator(indicators.macd.signal)
    add_indicator(indicators.macd.histogram)
    add_indicator(indicators.bollinger_bands.basis)
    add_indicator(indicators.bollinger_bands.upper)
    add_indicator(indicators.bollinger_bands.lower)
    add_indicator(indicators.atr_14)

    supports = tuple(snapshot.support_resistance.supports)
    resistances = tuple(snapshot.support_resistance.resistances)
    for zone in (*supports, *resistances):
        add_price(zone.level)
        add_price(zone.zone_low)
        add_price(zone.zone_high)

    parameters = snapshot.parameters
    parameter_values: set[float] = set()
    for value in (*parameters.sma_periods, *parameters.ema_periods):
        parameter_values.add(float(value))
    for value in (
        parameters.rsi_period,
        parameters.macd_fast,
        parameters.macd_slow,
        parameters.macd_signal,
        parameters.bollinger_period,
        parameters.bollinger_multiplier,
        parameters.atr_period,
        parameters.support_resistance.pivot_left,
        parameters.support_resistance.pivot_right,
        parameters.support_resistance.lookback_bars,
        parameters.support_resistance.tolerance_percent,
        parameters.support_resistance.tolerance_atr_factor,
        parameters.support_resistance.max_levels_per_side,
    ):
        parameter_values.add(float(value))

    counts: set[float] = {float(snapshot.bar_count)}
    for zone in (*supports, *resistances):
        counts.add(float(zone.touches))
        counts.add(float(zone.strength))

    dates: set[date] = set()
    if snapshot.as_of_bar_date is not None:
        dates.add(snapshot.as_of_bar_date)
    if snapshot.first_bar_date is not None:
        dates.add(snapshot.first_bar_date)
    for zone in (*supports, *resistances):
        dates.add(zone.last_touch_date)

    return _ReferenceIndex(
        prices=tuple(sorted(set(prices))),
        indicator_values=tuple(sorted(set(indicator_values))),
        parameters=tuple(sorted(parameter_values)),
        counts=tuple(sorted(counts)),
        dates=frozenset(dates),
        supports=supports,
        resistances=resistances,
        last_close=snapshot.last_close,
    )


def _check_price_reference(
    reference: PriceReference,
    *,
    index: _ReferenceIndex,
    path: str,
    problems: list[ValidationProblem],
) -> None:
    value = reference.level
    if not math.isfinite(value) or value <= 0:
        problems.append(
            ValidationProblem(
                code="price_reference_unmatched",
                message=f"{path}: geçersiz fiyat referansı.",
            )
        )
        return

    matched = False
    if reference.kind == "last_close":
        matched = index.last_close is not None and _matches(value, (index.last_close,))
    elif reference.kind == "indicator":
        matched = _matches(value, index.indicator_values)
    elif reference.kind == "support":
        matched = any(_zone_contains(zone, value) for zone in index.supports)
    elif reference.kind == "resistance":
        matched = any(_zone_contains(zone, value) for zone in index.resistances)

    if not matched:
        problems.append(
            ValidationProblem(
                code="price_reference_unmatched",
                message=(
                    f"{path}: {value} değeri snapshot'taki {reference.kind} "
                    "seviyeleriyle eşleşmiyor."
                ),
            )
        )


def _zone_contains(zone: PriceLevelZoneSnapshot, value: float) -> bool:
    low = zone.zone_low - _tolerance(zone.zone_low)
    high = zone.zone_high + _tolerance(zone.zone_high)
    if low <= value <= high:
        return True
    return _matches(value, (zone.level,))


def _matches(value: float, candidates: tuple[float, ...]) -> bool:
    return any(abs(value - candidate) <= _tolerance(candidate) for candidate in candidates)


def _tolerance(reference: float) -> float:
    return max(ABSOLUTE_TOLERANCE, RELATIVE_TOLERANCE * abs(reference))


def _iter_legacy_texts(content: LegacyAIReportContent):
    yield "headline", content.headline
    yield "overall_view", content.overall_view
    yield "trend.summary", content.trend.summary
    for position, item in enumerate(content.trend.evidence):
        yield from _evidence_texts("trend.evidence", position, item)
    yield "momentum.summary", content.momentum.summary
    for position, item in enumerate(content.momentum.evidence):
        yield from _evidence_texts("momentum.evidence", position, item)
    yield "volatility.summary", content.volatility.summary
    for position, item in enumerate(content.volatility.evidence):
        yield from _evidence_texts("volatility.evidence", position, item)
    yield "support_resistance.summary", content.support_resistance.summary
    for position, reference in enumerate(content.support_resistance.key_supports):
        yield f"key_supports[{position}].label", reference.label
    for position, reference in enumerate(content.support_resistance.key_resistances):
        yield f"key_resistances[{position}].label", reference.label
    for group_name, items in (
        ("positive_signals", content.positive_signals),
        ("risks", content.risks),
        ("conflicting_signals", content.conflicting_signals),
    ):
        for position, item in enumerate(items):
            yield from _evidence_texts(group_name, position, item)
    for position, scenario in enumerate(content.scenarios):
        yield f"scenarios[{position}].name", scenario.name
        yield f"scenarios[{position}].condition", scenario.condition
        yield f"scenarios[{position}].expected_behavior", scenario.expected_behavior
        if scenario.invalidation:
            yield f"scenarios[{position}].invalidation", scenario.invalidation
    yield "conclusion", content.conclusion
    if content.data_limitations:
        yield "data_limitations", content.data_limitations


def _evidence_texts(prefix: str, position: int, item: EvidenceItem):
    yield f"{prefix}[{position}].title", item.title
    yield f"{prefix}[{position}].detail", item.detail


def _check_prohibited_phrases(all_text: str, problems: list[ValidationProblem]) -> None:
    for phrase in PROHIBITED_PHRASES:
        if phrase in all_text:
            problems.append(
                ValidationProblem(
                    code="prohibited_advice",
                    message=(
                        f"Yatırım tavsiyesi/garanti/olasılık içeren ifade kullanılamaz: '{phrase}'."
                    ),
                )
            )


def _check_dates(
    path: str,
    text: str,
    known_dates: frozenset[date],
    problems: list[ValidationProblem],
) -> None:
    for match in DATE_ISO_RE.finditer(text):
        _validate_date_token(path, match.group(0), _parse_iso_date, known_dates, problems)
    for match in DATE_NUMERIC_RE.finditer(text):
        _validate_date_token(path, match.group(0), _parse_numeric_date, known_dates, problems)
    for match in DATE_TEXT_RE.finditer(text):
        _validate_date_token(path, match.group(0), _parse_text_date, known_dates, problems)


def _validate_date_token(path, token, parser, known_dates, problems) -> None:
    parsed = parser(token)
    if parsed is None or parsed not in known_dates:
        problems.append(
            ValidationProblem(
                code="date_reference_unmatched",
                message=f"{path}: '{token}' tarihi doğrulanmış verilerde bulunamadı.",
            )
        )


def _parse_iso_date(token: str) -> date | None:
    try:
        return date.fromisoformat(token)
    except ValueError:
        return None


def _parse_numeric_date(token: str) -> date | None:
    normalized = token.replace("/", ".")
    parts = normalized.split(".")
    if len(parts) != 3:
        return None
    day, month, year = (int(part) for part in parts)
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _parse_text_date(token: str) -> date | None:
    match = DATE_TEXT_RE.fullmatch(token)
    if match is None:
        return None
    month = TURKISH_MONTHS.get(match.group("month").lower())
    if month is None:
        return None
    try:
        return date(int(match.group("year")), month, int(match.group("day")))
    except ValueError:
        return None


def _check_numbers(
    path: str,
    text: str,
    index: _ReferenceIndex,
    *,
    allowed_percentages: set[float] | None,
    problems: list[ValidationProblem],
) -> None:
    cleaned = _strip_dates(text)
    for match in NUMBER_RE.finditer(cleaned):
        value = _parse_number(match.group("num"))
        if value is None:
            continue

        start, end = match.span()
        suffix = cleaned[end : end + 1]
        prefix = cleaned[max(0, start - 16) : start].lower()
        is_percentage = suffix == "%" or "yüzde" in prefix

        if is_percentage:
            if not 0 <= abs(value) <= 100:
                problems.append(
                    ValidationProblem(
                        code="percent_out_of_range",
                        message=f"{path}: yüzde değeri 0-100 aralığında değil ({value}).",
                    )
                )
            elif allowed_percentages is not None and not _matches_percentage(
                value, allowed_percentages
            ):
                problems.append(
                    ValidationProblem(
                        code="percent_claim_unverified",
                        message=(
                            f"{path}: '%{match.group(0)}' yüzde değeri backend tarafından "
                            "hesaplanan yüzde değerleriyle eşleşmiyor."
                        ),
                    )
                )
            continue

        if (
            _matches(value, index.prices)
            or _matches(value, index.parameters)
            or _matches(value, index.counts)
        ):
            continue

        window = cleaned[max(0, start - 32) : min(len(cleaned), end + 24)]
        if PERIOD_KEYWORD_RE.search(window) and 0 <= abs(value) <= MAX_PERIOD_NUMBER:
            continue

        if _is_small_count(value):
            continue

        problems.append(
            ValidationProblem(
                code="numeric_claim_unverified",
                message=f"{path}: '{match.group(0)}' sayısı doğrulanmış verilerle eşleşmiyor.",
            )
        )


def _matches_percentage(value: float, allowed: set[float]) -> bool:
    absolute = abs(value)
    return any(abs(absolute - candidate) <= PERCENT_TOLERANCE for candidate in allowed)


def _strip_dates(text: str) -> str:
    cleaned = DATE_ISO_RE.sub(" ", text)
    cleaned = DATE_NUMERIC_RE.sub(" ", cleaned)
    cleaned = DATE_TEXT_RE.sub(" ", cleaned)
    return cleaned


def _is_small_count(value: float) -> bool:
    return value == round(value) and 0 <= value <= MAX_COUNT_NUMBER


def _parse_number(raw: str) -> float | None:
    """Parse Turkish/English number formats deterministically."""
    normalized = raw.strip().replace(" ", "")
    if not normalized:
        return None

    has_comma = "," in normalized
    has_dot = "." in normalized

    if has_comma and has_dot:
        if normalized.rfind(",") > normalized.rfind("."):
            normalized = normalized.replace(".", "").replace(",", ".")
        else:
            normalized = normalized.replace(",", "")
    elif has_comma:
        normalized = normalized.replace(",", ".")
    elif has_dot:
        if normalized.count(".") > 1:
            normalized = normalized.replace(".", "")
        else:
            integer_part, fraction = normalized.split(".")
            if len(fraction) == 3 and len(integer_part) <= 3 and integer_part != "0":
                normalized = integer_part + fraction

    try:
        return float(normalized)
    except ValueError:
        return None


__all__ = [
    "ReportValidationError",
    "ValidationProblem",
    "validate_report_content",
]
