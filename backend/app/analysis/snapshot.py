"""Canonical, versioned analysis snapshot (API contract and AI input).

The snapshot is built from one timeframe's stored raw OHLC bars only (``1d``
for the public analysis endpoint, ``1d`` or ``1wk`` for the M4.1 AI report
context).  Internal calculations are unrounded; values are rounded to 6
decimal places only here, at snapshot construction.  ``adj_close`` is never an
input (D-001).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.analysis.indicators import (
    DailyBar,
    atr,
    bollinger_bands,
    ema,
    macd,
    rsi,
    sma,
    validate_daily_bar,
)
from app.analysis.support_resistance import (
    PivotClusterSupportResistanceDetector,
    PriceLevelZone,
    SupportResistanceConfig,
    SupportResistanceDetector,
)

SCHEMA_VERSION = "1.0.0"
SMA_PERIODS = (20, 50, 200)
EMA_PERIODS = (12, 26, 50)
RSI_PERIOD = 14
MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9
BOLLINGER_PERIOD = 20
BOLLINGER_MULTIPLIER = 2.0
ATR_PERIOD = 14
MAX_LEVELS_PER_SIDE = 3

DataSufficiency = Literal["sufficient", "partial", "insufficient"]
SnapshotTimeframe = Literal["1d", "1wk"]
MacdHistogramDirection = Literal["rising", "falling", "flat", "unavailable"]


@dataclass(frozen=True, slots=True)
class InstrumentIdentity:
    """Canonical instrument metadata carried by every snapshot."""

    instrument_id: int
    symbol: str
    exchange: str
    currency: str


class PriceLevelZoneSnapshot(BaseModel):
    """One snapshot support/resistance zone (rounded at construction)."""

    zone_low: float
    zone_high: float
    level: float
    touches: int
    strength: int
    last_touch_date: date


class MacdSnapshot(BaseModel):
    line: float | None
    signal: float | None
    histogram: float | None


class BollingerBandsSnapshot(BaseModel):
    basis: float | None
    upper: float | None
    lower: float | None


class IndicatorsSnapshot(BaseModel):
    sma_20: float | None
    sma_50: float | None
    sma_200: float | None
    ema_12: float | None
    ema_26: float | None
    ema_50: float | None
    rsi_14: float | None
    macd: MacdSnapshot
    bollinger_bands: BollingerBandsSnapshot
    atr_14: float | None


class IndicatorContextSnapshot(BaseModel):
    """Additive M4.1 deterministic context computed from the same series.

    The MACD histogram change requires the previous value, which is not part
    of the compact indicator block.  Computing it here keeps the formula in
    one place (the indicator engine's own series) instead of re-deriving it
    in the AI layer.
    """

    macd_histogram_previous: float | None = None
    macd_histogram_change: float | None = None
    macd_histogram_direction: MacdHistogramDirection = "unavailable"


class SupportResistanceSnapshot(BaseModel):
    supports: list[PriceLevelZoneSnapshot]
    resistances: list[PriceLevelZoneSnapshot]


class MethodsSnapshot(BaseModel):
    """Fixed method choices, recorded for reproducibility."""

    ema_seed: Literal["sma"] = "sma"
    rsi_smoothing: Literal["wilder"] = "wilder"
    atr_smoothing: Literal["wilder"] = "wilder"
    bollinger_stddev: Literal["population"] = "population"
    support_resistance_method: Literal["pivot_cluster_v1"] = "pivot_cluster_v1"


class SupportResistanceParametersSnapshot(BaseModel):
    pivot_left: int
    pivot_right: int
    lookback_bars: int
    tolerance_percent: float
    tolerance_atr_factor: float
    max_levels_per_side: int


class ParametersSnapshot(BaseModel):
    sma_periods: list[int]
    ema_periods: list[int]
    rsi_period: int
    macd_fast: int
    macd_slow: int
    macd_signal: int
    bollinger_period: int
    bollinger_multiplier: float
    atr_period: int
    support_resistance: SupportResistanceParametersSnapshot


class TechnicalAnalysisSnapshot(BaseModel):
    """Versioned snapshot contract shared by the API and future AI reports."""

    schema_version: Literal["1.0.0"] = SCHEMA_VERSION
    instrument_id: int
    symbol: str
    exchange: str
    currency: str
    timeframe: SnapshotTimeframe = "1d"
    as_of_bar_date: date | None
    last_close: float | None
    price_basis: Literal["raw_ohlc"] = "raw_ohlc"
    source_provider: str | None
    data_delay_note: str | None
    bar_count: int
    first_bar_date: date | None
    data_sufficiency: DataSufficiency
    warnings: list[str] = Field(default_factory=list)
    # Additive M6 metadata: which stored bars entered the calculations.
    bar_scope: Literal["complete_bars_only"] = "complete_bars_only"
    excluded_incomplete_bars: int = 0
    last_bar_complete: bool | None = None
    indicators: IndicatorsSnapshot
    indicator_context: IndicatorContextSnapshot | None = None
    support_resistance: SupportResistanceSnapshot
    methods: MethodsSnapshot
    parameters: ParametersSnapshot
    generated_at: datetime


def _round6(value: float | None) -> float | None:
    return round(value, 6) if value is not None else None


def _last(series: Sequence[float | None]) -> float | None:
    return series[-1] if series else None


def zone_snapshot(zone: PriceLevelZone) -> PriceLevelZoneSnapshot:
    if not all(math.isfinite(value) for value in (zone.zone_low, zone.zone_high, zone.level)):
        raise ValueError("support/resistance zone values must be finite")
    return PriceLevelZoneSnapshot(
        zone_low=round(zone.zone_low, 6),
        zone_high=round(zone.zone_high, 6),
        level=round(zone.level, 6),
        touches=zone.touches,
        strength=zone.strength,
        last_touch_date=zone.last_touch_date,
    )


def nearest_zones(
    zones: Sequence[PriceLevelZone], last_close: float
) -> list[PriceLevelZoneSnapshot]:
    """Return the snapshot-form zones closest to ``last_close`` (shared helper)."""
    ordered = sorted(
        zones,
        key=lambda zone: (
            abs(zone.level - last_close),
            zone.level,
            -zone.last_touch_date.toordinal(),
        ),
    )
    return [zone_snapshot(zone) for zone in ordered[:MAX_LEVELS_PER_SIDE]]


def build_snapshot(
    identity: InstrumentIdentity,
    bars: Sequence[DailyBar],
    *,
    source_provider: str | None,
    data_delay_note: str | None,
    generated_at: datetime,
    detector: SupportResistanceDetector | None = None,
    support_resistance_config: SupportResistanceConfig | None = None,
    bar_scope: Literal["complete_bars_only"] = "complete_bars_only",
    excluded_incomplete_bars: int = 0,
    last_bar_complete: bool | None = None,
    timeframe: SnapshotTimeframe = "1d",
) -> TechnicalAnalysisSnapshot:
    """Build a snapshot from bars sorted ascending by ``bar_date``.

    ``bars`` must already be the stored daily bars in ascending date order
    (the service layer guarantees this).  Indicator values are computed over
    the full provided history; support/resistance uses the detector's own
    lookback window.  Only snapshot values are rounded (6 decimal places).
    """
    if support_resistance_config is not None:
        config = support_resistance_config
    elif isinstance(detector, PivotClusterSupportResistanceDetector):
        config = detector.config
    else:
        config = SupportResistanceConfig()
    active_detector: SupportResistanceDetector = detector or (
        PivotClusterSupportResistanceDetector(config)
    )

    ordered = list(bars)
    for bar in ordered:
        validate_daily_bar(bar)
    closes = [bar.close for bar in ordered]
    highs = [bar.high for bar in ordered]
    lows = [bar.low for bar in ordered]

    sma_series = {period: sma(closes, period) for period in SMA_PERIODS}
    ema_series = {period: ema(closes, period) for period in EMA_PERIODS}
    rsi_series = rsi(closes, RSI_PERIOD)
    macd_series = macd(closes, MACD_FAST, MACD_SLOW, MACD_SIGNAL)
    bollinger_series = bollinger_bands(closes, BOLLINGER_PERIOD, BOLLINGER_MULTIPLIER)
    atr_series = atr(highs, lows, closes, ATR_PERIOD)

    latest: dict[str, float | None] = {
        "sma_20": _last(sma_series[20]),
        "sma_50": _last(sma_series[50]),
        "sma_200": _last(sma_series[200]),
        "ema_12": _last(ema_series[12]),
        "ema_26": _last(ema_series[26]),
        "ema_50": _last(ema_series[50]),
        "rsi_14": _last(rsi_series),
        "macd_line": _last(macd_series.line),
        "macd_signal": _last(macd_series.signal),
        "macd_histogram": _last(macd_series.histogram),
        "bollinger_basis": _last(bollinger_series.basis),
        "bollinger_upper": _last(bollinger_series.upper),
        "bollinger_lower": _last(bollinger_series.lower),
        "atr_14": _last(atr_series),
    }
    histogram_series = macd_series.histogram
    histogram_previous = histogram_series[-2] if len(histogram_series) >= 2 else None
    histogram_latest = latest["macd_histogram"]
    if histogram_latest is None or histogram_previous is None:
        histogram_change = None
        histogram_direction: MacdHistogramDirection = "unavailable"
    else:
        histogram_change = histogram_latest - histogram_previous
        if histogram_change > 1e-12:
            histogram_direction = "rising"
        elif histogram_change < -1e-12:
            histogram_direction = "falling"
        else:
            histogram_direction = "flat"

    all_ready = all(value is not None for value in latest.values())
    bar_count = len(ordered)
    last_bar = ordered[-1] if ordered else None
    last_close_raw = last_bar.close if last_bar is not None else None

    warnings: list[str] = []
    if bar_count == 0:
        sufficiency: DataSufficiency = "insufficient"
        warnings.append("no_daily_bars")
    elif all_ready:
        sufficiency = "sufficient"
    else:
        sufficiency = "partial"
        for key in (
            "sma_20",
            "sma_50",
            "sma_200",
            "ema_12",
            "ema_26",
            "ema_50",
            "rsi_14",
            "macd_line",
            "macd_signal",
            "bollinger_basis",
            "atr_14",
        ):
            if latest[key] is None:
                warnings.append(f"insufficient_bars_for_{key}")

    zones_result = active_detector.detect(
        ordered,
        last_close=last_close_raw,
        atr14=latest["atr_14"],
    )
    if last_close_raw is not None:
        supports_snapshot = nearest_zones(zones_result.supports, last_close_raw)
        resistances_snapshot = nearest_zones(zones_result.resistances, last_close_raw)
    else:
        supports_snapshot = []
        resistances_snapshot = []
    if bar_count > 0 and not supports_snapshot and not resistances_snapshot:
        warnings.append("no_support_resistance_levels")
    if excluded_incomplete_bars > 0:
        warnings.append("incomplete_last_bar_excluded")

    return TechnicalAnalysisSnapshot(
        instrument_id=identity.instrument_id,
        symbol=identity.symbol,
        exchange=identity.exchange,
        currency=identity.currency,
        timeframe=timeframe,
        as_of_bar_date=last_bar.bar_date if last_bar is not None else None,
        last_close=_round6(last_close_raw),
        source_provider=source_provider,
        data_delay_note=data_delay_note,
        bar_count=bar_count,
        first_bar_date=ordered[0].bar_date if ordered else None,
        data_sufficiency=sufficiency,
        warnings=warnings,
        bar_scope=bar_scope,
        excluded_incomplete_bars=excluded_incomplete_bars,
        last_bar_complete=last_bar_complete,
        indicators=IndicatorsSnapshot(
            sma_20=_round6(latest["sma_20"]),
            sma_50=_round6(latest["sma_50"]),
            sma_200=_round6(latest["sma_200"]),
            ema_12=_round6(latest["ema_12"]),
            ema_26=_round6(latest["ema_26"]),
            ema_50=_round6(latest["ema_50"]),
            rsi_14=_round6(latest["rsi_14"]),
            macd=MacdSnapshot(
                line=_round6(latest["macd_line"]),
                signal=_round6(latest["macd_signal"]),
                histogram=_round6(latest["macd_histogram"]),
            ),
            bollinger_bands=BollingerBandsSnapshot(
                basis=_round6(latest["bollinger_basis"]),
                upper=_round6(latest["bollinger_upper"]),
                lower=_round6(latest["bollinger_lower"]),
            ),
            atr_14=_round6(latest["atr_14"]),
        ),
        indicator_context=IndicatorContextSnapshot(
            macd_histogram_previous=_round6(histogram_previous),
            macd_histogram_change=_round6(histogram_change),
            macd_histogram_direction=histogram_direction,
        ),
        support_resistance=SupportResistanceSnapshot(
            supports=supports_snapshot,
            resistances=resistances_snapshot,
        ),
        methods=MethodsSnapshot(),
        parameters=ParametersSnapshot(
            sma_periods=list(SMA_PERIODS),
            ema_periods=list(EMA_PERIODS),
            rsi_period=RSI_PERIOD,
            macd_fast=MACD_FAST,
            macd_slow=MACD_SLOW,
            macd_signal=MACD_SIGNAL,
            bollinger_period=BOLLINGER_PERIOD,
            bollinger_multiplier=BOLLINGER_MULTIPLIER,
            atr_period=ATR_PERIOD,
            support_resistance=SupportResistanceParametersSnapshot(
                pivot_left=config.pivot_left,
                pivot_right=config.pivot_right,
                lookback_bars=config.lookback_bars,
                tolerance_percent=config.tolerance_percent,
                tolerance_atr_factor=config.tolerance_atr_factor,
                max_levels_per_side=MAX_LEVELS_PER_SIDE,
            ),
        ),
        generated_at=generated_at,
    )
