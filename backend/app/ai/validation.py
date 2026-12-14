"""Semantic validation of the LLM report against the verified M2 snapshot.

The model output is untrusted.  Besides the Pydantic schema, the backend
enforces:

* instrument/date identity matches the snapshot,
* every structured price reference maps to a real snapshot level,
* free-text numbers are classified (price / percentage / period / count /
  date) and prices or dates that cannot be traced back to the snapshot are
  rejected,
* no guaranteed-return or order-instruction phrasing is accepted,
* partial data requires an explicit data-limitations section.

Rejecting an unverifiable claim means the report is not persisted at all.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date

from app.ai.schema import AIReportContent, EvidenceItem, PriceReference
from app.analysis.snapshot import PriceLevelZoneSnapshot, TechnicalAnalysisSnapshot

RELATIVE_TOLERANCE = 0.001
ABSOLUTE_TOLERANCE = 0.001
MAX_PERIOD_NUMBER = 250
MAX_COUNT_NUMBER = 10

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
    r"\b(sma|ema|rsi|macd|atr|bollinger|bb|gün|gun|günlük|gunluk|periyot|bar|hafta|yıl|yil)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ValidationProblem:
    """One deterministic validation failure with a machine-readable code."""

    code: str
    message: str


class ReportValidationError(Exception):
    """Raised when a schema-valid report contradicts the snapshot."""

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
    content: AIReportContent,
    snapshot: TechnicalAnalysisSnapshot,
) -> None:
    """Validate ``content`` against ``snapshot``; raise on unverifiable claims."""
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

    for path, text in _iter_texts(content):
        _check_dates(path, text, index.dates, problems)
        _check_numbers(path, text, index, problems)

    all_text = " ".join(text for _, text in _iter_texts(content)).lower()
    for phrase in PROHIBITED_PHRASES:
        if phrase in all_text:
            problems.append(
                ValidationProblem(
                    code="prohibited_advice",
                    message=f"Yatırım tavsiyesi/garanti içeren ifade kullanılamaz: '{phrase}'.",
                )
            )

    if problems:
        raise ReportValidationError(problems)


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


def _iter_texts(content: AIReportContent):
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
                message=f"{path}: '{token}' tarihi snapshot'ta doğrulanamadı.",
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
            continue

        if _matches(value, index.prices) or _matches(value, index.parameters):
            continue
        if _matches(value, index.counts):
            continue

        window = cleaned[max(0, start - 32) : min(len(cleaned), end + 24)]
        if PERIOD_KEYWORD_RE.search(window) and 0 <= abs(value) <= MAX_PERIOD_NUMBER:
            continue

        if _is_small_count(value):
            continue

        problems.append(
            ValidationProblem(
                code="numeric_claim_unverified",
                message=f"{path}: '{match.group(0)}' sayısı snapshot verisiyle eşleşmiyor.",
            )
        )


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
