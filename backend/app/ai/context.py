"""Deterministic multi-timeframe input context for M4.1 AI reports.

The LLM never computes indicator distances, support/resistance percentages,
freshness, or readiness flags.  This module derives every such value once from
the two canonical snapshots (daily ``1d`` and weekly ``1wk``), builds the
compact prompt payload, and produces the trusted ``data_quality`` block that
is stored with the report.  Both snapshots keep their own timeframe identity;
no value is ever transferred from one timeframe to the other.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from app.ai.schema import (
    REPORT_SCHEMA_VERSION,
    AIReportContent,
    AIReportDraft,
    DataQualityReport,
)
from app.analysis.snapshot import (
    MacdHistogramDirection,
    PriceLevelZoneSnapshot,
    TechnicalAnalysisSnapshot,
)

INPUT_PACK_VERSION = "2.0.0"
PROMPT_VERSION = "m4.1-report-v5"

DAILY_STALE_AFTER_DAYS = 5
WEEKLY_STALE_AFTER_DAYS = 14
SHORT_TERM_MIN_DAILY_BARS = 50
MEDIUM_TERM_MIN_WEEKLY_BARS = 50
LONG_TERM_MIN_WEEKLY_BARS = 200

LONG_TERM_INSUFFICIENT_PHRASE = "Uzun vadeli teknik görünüm için yeterli tarihsel veri bulunmuyor."

HorizonName = Literal["short_term", "medium_term", "long_term"]

RSI_ZONE_LABELS = {
    "overbought": "Aşırı alım",
    "near_overbought": "Aşırı alıma yakın",
    "neutral": "Nötr",
    "near_oversold": "Aşırı satıma yakın",
    "oversold": "Aşırı satım",
}

TURKISH_MONTHS = (
    "",
    "Ocak",
    "Şubat",
    "Mart",
    "Nisan",
    "Mayıs",
    "Haziran",
    "Temmuz",
    "Ağustos",
    "Eylül",
    "Ekim",
    "Kasım",
    "Aralık",
)


@dataclass(frozen=True)
class HorizonReadiness:
    """Whether a time horizon has enough verified data to be assessed."""

    sufficient: bool
    reason: str | None = None


@dataclass(frozen=True)
class ReportInputContext:
    """Everything deterministic derived for one report generation request."""

    daily: TechnicalAnalysisSnapshot
    weekly: TechnicalAnalysisSnapshot | None
    data_quality: DataQualityReport
    readiness: dict[str, HorizonReadiness]
    generation_config: dict[str, str | None]
    prompt_version: str
    report_schema_version: str
    payload: dict[str, Any]


def build_report_context(
    daily_snapshot: TechnicalAnalysisSnapshot,
    weekly_snapshot: TechnicalAnalysisSnapshot | None = None,
    *,
    model_name: str | None = None,
    provider_name: str | None = None,
    prompt_version: str = PROMPT_VERSION,
    report_schema_version: str = REPORT_SCHEMA_VERSION,
    input_pack_version: str = INPUT_PACK_VERSION,
) -> ReportInputContext:
    """Build the deterministic M4.1 payload and data-quality/freshness block."""
    if daily_snapshot.as_of_bar_date is None:
        raise ValueError("daily snapshot has no completed bars")
    weekly = weekly_snapshot
    if weekly is not None and (weekly.bar_count == 0 or weekly.as_of_bar_date is None):
        weekly = None

    readiness = _readiness(daily_snapshot, weekly)
    data_quality = _data_quality(daily_snapshot, weekly, readiness)
    generation_config = {"provider": provider_name, "model": model_name}
    payload = _build_payload(
        daily_snapshot,
        weekly,
        readiness,
        data_quality,
        generation_config,
        prompt_version=prompt_version,
        report_schema_version=report_schema_version,
        input_pack_version=input_pack_version,
    )
    return ReportInputContext(
        daily=daily_snapshot,
        weekly=weekly,
        data_quality=data_quality,
        readiness=readiness,
        generation_config=generation_config,
        prompt_version=prompt_version,
        report_schema_version=report_schema_version,
        payload=payload,
    )


def enrich_report_content(
    draft: AIReportDraft,
    context: ReportInputContext,
) -> AIReportContent:
    """Attach backend-computed distances/quality to a validated v2 draft."""
    data = draft.model_dump(mode="json")
    current_close = context.daily.last_close
    for side in ("supports", "resistances"):
        for item in data["support_resistance_analysis"][side]:
            item["distance_pct"] = level_distance_pct(item["level"], current_close)
    data["schema_version"] = context.report_schema_version
    data["language"] = "tr"
    data["data_quality"] = context.data_quality.model_copy(
        update={"model_note": draft.data_quality}
    ).model_dump(mode="json")
    return AIReportContent.model_validate(data)


def level_distance_pct(level: float, last_close: float | None) -> float:
    """Signed percentage distance of a level from the last completed close."""
    if last_close is None or last_close <= 0:
        return 0.0
    return round((level - last_close) / last_close * 100.0, 4)


def rsi_zone(value: float | None) -> str | None:
    """Deterministic RSI regime used in the prompt payload."""
    if value is None:
        return None
    if value >= 70:
        return "overbought"
    if value >= 60:
        return "near_overbought"
    if value > 40:
        return "neutral"
    if value > 30:
        return "near_oversold"
    return "oversold"


def allowed_percentage_values(context: ReportInputContext) -> frozenset[float]:
    """All derived percentage values the model may cite in free text."""
    values: set[float] = set()
    for snapshot_key in ("daily_analysis", "weekly_analysis"):
        snapshot_payload = context.payload.get(snapshot_key)
        if not isinstance(snapshot_payload, dict):
            continue
        derived = snapshot_payload.get("derived_metrics") or {}
        for key, value in derived.items():
            if key.endswith("_pct") and isinstance(value, (int, float)):
                values.add(float(value))
        zones = snapshot_payload.get("support_resistance") or {}
        for side in ("supports", "resistances"):
            for zone in zones.get(side, []):
                distance = zone.get("distance_pct")
                if isinstance(distance, (int, float)):
                    values.add(float(distance))
    expanded: set[float] = set()
    for value in values:
        for candidate in (value, abs(value), round(value, 1), round(abs(value), 1)):
            expanded.add(round(candidate, 1))
            expanded.add(round(abs(candidate)))
    return frozenset(expanded)


# --- payload construction --------------------------------------------------


def _build_payload(
    daily: TechnicalAnalysisSnapshot,
    weekly: TechnicalAnalysisSnapshot | None,
    readiness: dict[str, HorizonReadiness],
    data_quality: DataQualityReport,
    generation_config: dict[str, str | None],
    *,
    prompt_version: str,
    report_schema_version: str,
    input_pack_version: str,
) -> dict[str, Any]:
    current_close = daily.last_close
    return {
        "pack_version": input_pack_version,
        "prompt_version": prompt_version,
        "report_schema_version": report_schema_version,
        "instrument_metadata": {
            "symbol": daily.symbol,
            "exchange": daily.exchange,
            "currency": daily.currency,
        },
        "as_of_bar_date": daily.as_of_bar_date.isoformat()
        if daily.as_of_bar_date is not None
        else None,
        "analysis_context": {
            "report_generated_date": data_quality.report_generated_date.isoformat(),
            "daily_timeframe": "1d",
            "weekly_timeframe": "1wk" if weekly is not None else None,
            "model_configuration": dict(generation_config),
            "horizon_readiness": {
                name: {"sufficient": item.sufficient, "reason": item.reason}
                for name, item in readiness.items()
            },
            "data_quality_notes": list(data_quality.notes),
        },
        "data_freshness": {
            "daily_last_bar_date": data_quality.daily_last_bar_date.isoformat()
            if data_quality.daily_last_bar_date is not None
            else None,
            "weekly_last_bar_date": data_quality.weekly_last_bar_date.isoformat()
            if data_quality.weekly_last_bar_date is not None
            else None,
            "daily_data_age_days": data_quality.daily_data_age_days,
            "weekly_data_age_days": data_quality.weekly_data_age_days,
            "daily_stale": data_quality.daily_stale,
            "weekly_stale": data_quality.weekly_stale,
            "stale": data_quality.stale,
            "data_gap_note": data_quality.data_gap_note,
            "incomplete_bars_excluded": data_quality.incomplete_bars_excluded,
            "excluded_daily_incomplete_bars": data_quality.excluded_daily_incomplete_bars,
            "excluded_weekly_incomplete_bars": data_quality.excluded_weekly_incomplete_bars,
            "daily_data_sufficiency": data_quality.daily_data_sufficiency,
            "weekly_data_sufficiency": data_quality.weekly_data_sufficiency,
            "weekly_bar_count": data_quality.weekly_bar_count,
            "daily_bar_count": data_quality.daily_bar_count,
            "weekly_history_sufficient_for_long_term": (
                data_quality.weekly_history_sufficient_for_long_term
            ),
            "warnings": list(data_quality.warnings),
        },
        "daily_analysis": _snapshot_payload(daily, current_close=current_close),
        "weekly_analysis": _snapshot_payload(weekly, current_close=current_close)
        if weekly is not None
        else None,
        "parameters": _parameters_payload(daily),
    }


def _snapshot_payload(
    snapshot: TechnicalAnalysisSnapshot,
    *,
    current_close: float | None,
) -> dict[str, Any]:
    indicators = snapshot.indicators
    context = snapshot.indicator_context
    close = snapshot.last_close
    zone = rsi_zone(indicators.rsi_14)
    return {
        "timeframe": snapshot.timeframe,
        "as_of_bar_date": snapshot.as_of_bar_date.isoformat()
        if snapshot.as_of_bar_date is not None
        else None,
        "first_bar_date": snapshot.first_bar_date.isoformat()
        if snapshot.first_bar_date is not None
        else None,
        "bar_count": snapshot.bar_count,
        "data_sufficiency": snapshot.data_sufficiency,
        "warnings": list(snapshot.warnings),
        "last_close": close,
        "source_provider": snapshot.source_provider,
        "data_delay_note": snapshot.data_delay_note,
        "bar_scope": snapshot.bar_scope,
        "excluded_incomplete_bars": snapshot.excluded_incomplete_bars,
        "last_bar_complete": snapshot.last_bar_complete,
        "indicators": {
            "sma_20": indicators.sma_20,
            "sma_50": indicators.sma_50,
            "sma_200": indicators.sma_200,
            "ema_12": indicators.ema_12,
            "ema_26": indicators.ema_26,
            "ema_50": indicators.ema_50,
            "rsi_14": indicators.rsi_14,
            "macd": {
                "line": indicators.macd.line,
                "signal": indicators.macd.signal,
                "histogram": indicators.macd.histogram,
            },
            "bollinger_bands": {
                "basis": indicators.bollinger_bands.basis,
                "upper": indicators.bollinger_bands.upper,
                "lower": indicators.bollinger_bands.lower,
            },
            "atr_14": indicators.atr_14,
        },
        "derived_metrics": {
            "last_close": close,
            "price_vs_sma_20_pct": _pct_distance(close, indicators.sma_20),
            "price_vs_sma_50_pct": _pct_distance(close, indicators.sma_50),
            "price_vs_sma_200_pct": _pct_distance(close, indicators.sma_200),
            "price_vs_ema_50_pct": _pct_distance(close, indicators.ema_50),
            "ema_12_vs_26_pct": _pct_distance(indicators.ema_12, indicators.ema_26),
            "price_above_sma_20": _above(close, indicators.sma_20),
            "price_above_sma_50": _above(close, indicators.sma_50),
            "price_above_sma_200": _above(close, indicators.sma_200),
            "price_above_ema_50": _above(close, indicators.ema_50),
            "ema_12_above_ema_26": _above(indicators.ema_12, indicators.ema_26),
            "macd_line_above_signal": _above(indicators.macd.line, indicators.macd.signal),
            "macd_histogram_positive": _above(indicators.macd.histogram, 0.0),
            "rsi_zone": zone,
            "rsi_zone_label": RSI_ZONE_LABELS[zone] if zone is not None else None,
            "macd_histogram_previous": context.macd_histogram_previous
            if context is not None
            else None,
            "macd_histogram_change": context.macd_histogram_change if context is not None else None,
            "macd_histogram_direction": _macd_direction(context),
        },
        "support_resistance": {
            "supports": _zones_payload(
                snapshot.support_resistance.supports, current_close=current_close
            ),
            "resistances": _zones_payload(
                snapshot.support_resistance.resistances, current_close=current_close
            ),
        },
    }


def _zones_payload(
    zones: list[PriceLevelZoneSnapshot],
    *,
    current_close: float | None,
) -> list[dict[str, Any]]:
    return [
        {
            "level": zone.level,
            "zone_low": zone.zone_low,
            "zone_high": zone.zone_high,
            "touches": zone.touches,
            "strength": zone.strength,
            "last_touch_date": zone.last_touch_date.isoformat(),
            "distance_pct": level_distance_pct(zone.level, current_close),
        }
        for zone in zones
    ]


def _parameters_payload(snapshot: TechnicalAnalysisSnapshot) -> dict[str, Any]:
    parameters = snapshot.parameters
    return {
        "sma_periods": list(parameters.sma_periods),
        "ema_periods": list(parameters.ema_periods),
        "rsi_period": parameters.rsi_period,
        "macd_fast": parameters.macd_fast,
        "macd_slow": parameters.macd_slow,
        "macd_signal": parameters.macd_signal,
        "bollinger_period": parameters.bollinger_period,
        "bollinger_multiplier": parameters.bollinger_multiplier,
        "atr_period": parameters.atr_period,
        "support_resistance": {
            "pivot_left": parameters.support_resistance.pivot_left,
            "pivot_right": parameters.support_resistance.pivot_right,
            "lookback_bars": parameters.support_resistance.lookback_bars,
            "tolerance_percent": parameters.support_resistance.tolerance_percent,
            "tolerance_atr_factor": parameters.support_resistance.tolerance_atr_factor,
            "max_levels_per_side": parameters.support_resistance.max_levels_per_side,
        },
    }


def _pct_distance(value: float | None, reference: float | None) -> float | None:
    if value is None or reference is None or reference == 0:
        return None
    return round((value - reference) / reference * 100.0, 4)


def _above(value: float | None, reference: float | None) -> bool | None:
    if value is None or reference is None:
        return None
    return value > reference


def _macd_direction(context: Any) -> MacdHistogramDirection:
    if context is None:
        return "unavailable"
    direction = context.macd_histogram_direction
    if direction in ("rising", "falling", "flat", "unavailable"):
        return direction  # type: ignore[return-value]
    return "unavailable"


def _snapshot_for_timeframe(
    context: ReportInputContext, timeframe: str
) -> TechnicalAnalysisSnapshot | None:
    if timeframe == "1wk":
        return context.weekly
    return context.daily


# --- readiness / freshness ------------------------------------------------


def _readiness(
    daily: TechnicalAnalysisSnapshot,
    weekly: TechnicalAnalysisSnapshot | None,
) -> dict[str, HorizonReadiness]:
    ind = daily.indicators
    short_ready = daily.bar_count >= SHORT_TERM_MIN_DAILY_BARS and all(
        value is not None
        for value in (
            ind.ema_12,
            ind.ema_26,
            ind.sma_20,
            ind.sma_50,
            ind.rsi_14,
            ind.macd.line,
            ind.macd.signal,
            ind.macd.histogram,
        )
    )
    short = HorizonReadiness(
        sufficient=short_ready,
        reason=None
        if short_ready
        else "Kısa vadeli teknik görünüm için yeterli günlük veri bulunmuyor.",
    )

    if weekly is None:
        medium = HorizonReadiness(
            sufficient=False,
            reason="Orta vadeli teknik görünüm için yeterli haftalık veri bulunmuyor.",
        )
        long = HorizonReadiness(
            sufficient=False,
            reason=LONG_TERM_INSUFFICIENT_PHRASE,
        )
        return {"short_term": short, "medium_term": medium, "long_term": long}

    wind = weekly.indicators
    medium_ready = weekly.bar_count >= MEDIUM_TERM_MIN_WEEKLY_BARS and all(
        value is not None
        for value in (
            wind.sma_20,
            wind.sma_50,
            wind.rsi_14,
            wind.macd.line,
            wind.macd.signal,
            wind.macd.histogram,
        )
    )
    medium = HorizonReadiness(
        sufficient=medium_ready,
        reason=None
        if medium_ready
        else (
            "Orta vadeli teknik görünüm için yeterli haftalık veri bulunmuyor "
            f"(haftalık bar sayısı: {weekly.bar_count}, gerekli: {MEDIUM_TERM_MIN_WEEKLY_BARS})."
        ),
    )
    long_ready = weekly.bar_count >= LONG_TERM_MIN_WEEKLY_BARS and wind.sma_200 is not None
    long = HorizonReadiness(
        sufficient=long_ready,
        reason=None
        if long_ready
        else (
            f"{LONG_TERM_INSUFFICIENT_PHRASE} (haftalık bar sayısı: {weekly.bar_count}, "
            f"gerekli: {LONG_TERM_MIN_WEEKLY_BARS})."
        ),
    )
    return {"short_term": short, "medium_term": medium, "long_term": long}


def _data_quality(
    daily: TechnicalAnalysisSnapshot,
    weekly: TechnicalAnalysisSnapshot | None,
    readiness: dict[str, HorizonReadiness],
) -> DataQualityReport:
    report_date = daily.generated_at.date()
    daily_date = daily.as_of_bar_date
    weekly_date = weekly.as_of_bar_date if weekly is not None else None
    daily_age = _age_days(report_date, daily_date)
    weekly_age = _age_days(report_date, weekly_date)
    daily_stale = daily_age is not None and daily_age > DAILY_STALE_AFTER_DAYS
    weekly_stale = weekly_age is not None and weekly_age > WEEKLY_STALE_AFTER_DAYS
    excluded_daily = daily.excluded_incomplete_bars
    excluded_weekly = weekly.excluded_incomplete_bars if weekly is not None else 0
    warnings = [f"1d:{item}" for item in daily.warnings]
    if weekly is not None:
        warnings.extend(f"1wk:{item}" for item in weekly.warnings)
    if daily_stale:
        warnings.append("stale_daily_data")
    if weekly_stale:
        warnings.append("stale_weekly_data")
    if excluded_daily + excluded_weekly > 0:
        warnings.append("incomplete_bars_excluded")
    if weekly is None:
        warnings.append("weekly_data_unavailable")
    if not readiness["long_term"].sufficient:
        warnings.append("insufficient_weekly_history_for_long_term")

    notes: list[str] = []
    data_gap_note: str | None = None
    if daily_date is not None and daily_date != report_date:
        data_gap_note = (
            f"Bu rapor {_tr_date(report_date)} tarihinde oluşturulmuştur ancak son "
            f"tamamlanmış günlük piyasa verisi {_tr_date(daily_date)} tarihine aittir. "
            f"{_tr_date(daily_date)} sonrasındaki fiyat hareketleri analize dahil değildir."
        )
        notes.append(data_gap_note)
    if weekly_date is not None:
        notes.append(f"Son tamamlanmış haftalık (1wk) bar {_tr_date(weekly_date)} tarihine aittir.")
    if daily_stale and daily_age is not None:
        notes.append(
            f"Günlük veri gecikmiş görünüyor: son tamamlanmış günlük bar rapor tarihinden "
            f"{daily_age} gün önce. Güncel piyasa hareketleri analize dahil değildir."
        )
    if weekly_stale and weekly_age is not None:
        notes.append(
            f"Haftalık veri gecikmiş görünüyor: son tamamlanmış haftalık bar rapor "
            f"tarihinden {weekly_age} gün önce."
        )
    if excluded_daily + excluded_weekly > 0:
        notes.append(
            "Analizde yalnızca tamamlanmış barlar kullanılmıştır; "
            f"{excluded_daily + excluded_weekly} tamamlanmamış bar dışlanmıştır "
            f"(1d: {excluded_daily}, 1wk: {excluded_weekly})."
        )
    else:
        notes.append(
            "Analizde yalnızca tamamlanmış barlar kullanılmıştır; dışlanan "
            "tamamlanmamış bar bulunmuyor."
        )
    if weekly is None:
        notes.append(
            "Haftalık (1wk) saklı veri bulunmadığı için orta ve uzun vadeli teknik "
            "görünüm değerlendirilemiyor."
        )
    elif not readiness["medium_term"].sufficient and readiness["medium_term"].reason:
        notes.append(readiness["medium_term"].reason)
    if not readiness["long_term"].sufficient and readiness["long_term"].reason:
        notes.append(readiness["long_term"].reason)

    timeframes_used: list[Literal["1d", "1wk"]] = ["1d"]
    if weekly is not None:
        timeframes_used.append("1wk")

    return DataQualityReport(
        last_completed_bar_date=daily_date,  # type: ignore[arg-type]
        report_generated_date=report_date,
        daily_last_bar_date=daily_date,
        weekly_last_bar_date=weekly_date,
        timeframes_used=timeframes_used,
        data_source=daily.source_provider or (weekly.source_provider if weekly else None),
        daily_data_age_days=daily_age,
        weekly_data_age_days=weekly_age,
        daily_data_sufficiency=daily.data_sufficiency,
        weekly_data_sufficiency=weekly.data_sufficiency if weekly is not None else None,
        stale=daily_stale or weekly_stale,
        daily_stale=daily_stale,
        weekly_stale=weekly_stale,
        incomplete_bars_excluded=excluded_daily + excluded_weekly,
        excluded_daily_incomplete_bars=excluded_daily,
        excluded_weekly_incomplete_bars=excluded_weekly,
        weekly_history_sufficient_for_long_term=readiness["long_term"].sufficient,
        weekly_bar_count=weekly.bar_count if weekly is not None else None,
        daily_bar_count=daily.bar_count,
        data_gap_note=data_gap_note,
        warnings=warnings,
        notes=notes,
    )


def _age_days(report_date: date, bar_date: date | None) -> int | None:
    if bar_date is None:
        return None
    return max(0, (report_date - bar_date).days)


def _tr_date(value: date) -> str:
    return f"{value.day} {TURKISH_MONTHS[value.month]} {value.year}"
