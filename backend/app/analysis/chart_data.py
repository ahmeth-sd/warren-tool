"""Read-optimized chart series contract over stored OHLCV bars.

This is a separate, versioned read model from the compact analysis snapshot
(``app.analysis.snapshot``).  It exposes per-bar indicator series for the
frontend chart while keeping the single source of truth in Python: the
frontend never computes indicators or support/resistance zones.

Indicator values are computed over the full stored history and only then
sliced to the requested ``limit`` (a trailing window).  This is required so
that slow indicators such as SMA-200 stay correct at the start of the window.
Every series list is aligned index-by-index with the returned ``bars`` list;
``None`` marks warm-up periods (serialized as JSON ``null``).  Values are
rounded to 6 decimal places here, matching the analysis snapshot.
"""

from __future__ import annotations

from collections.abc import Sequence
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
from app.analysis.snapshot import (
    ATR_PERIOD,
    BOLLINGER_MULTIPLIER,
    BOLLINGER_PERIOD,
    EMA_PERIODS,
    MACD_FAST,
    MACD_SIGNAL,
    MACD_SLOW,
    RSI_PERIOD,
    SMA_PERIODS,
    DataSufficiency,
    InstrumentIdentity,
    SupportResistanceSnapshot,
    nearest_zones,
)
from app.analysis.support_resistance import (
    PivotClusterSupportResistanceDetector,
    SupportResistanceConfig,
    SupportResistanceDetector,
)
from app.providers.base import Timeframe

CHART_SCHEMA_VERSION = "1.0.0"


class ChartBarSnapshot(BaseModel):
    """One OHLCV bar returned for charting (raw prices, D-001).

    ``bar_timestamp`` is set only for intraday provider-native bars and keeps
    the provider-local timezone offset.  ``is_complete`` marks whether the bar
    period has finished at response time.
    """

    bar_date: date
    open: float
    high: float
    low: float
    close: float
    volume: int | None
    bar_timestamp: datetime | None = None
    is_complete: bool = True


class ChartSeriesSnapshot(BaseModel):
    """Indicator series aligned with ``ChartDataSnapshot.bars``."""

    sma_20: list[float | None]
    sma_50: list[float | None]
    sma_200: list[float | None]
    ema_12: list[float | None]
    ema_26: list[float | None]
    ema_50: list[float | None]
    bollinger_upper: list[float | None]
    bollinger_basis: list[float | None]
    bollinger_lower: list[float | None]
    rsi_14: list[float | None]
    macd_line: list[float | None]
    macd_signal: list[float | None]
    macd_histogram: list[float | None]


class ChartDataSnapshot(BaseModel):
    """Versioned chart-data contract consumed by the frontend chart."""

    schema_version: Literal["1.0.0"] = CHART_SCHEMA_VERSION
    instrument_id: int
    symbol: str
    exchange: str
    currency: str
    timeframe: Timeframe
    is_intraday: bool = False
    timezone: str | None = None
    bar_count: int
    history_bar_count: int
    first_bar_date: date | None
    first_bar_timestamp: datetime | None = None
    as_of_bar_date: date | None
    as_of_bar_timestamp: datetime | None = None
    last_close: float | None
    source_provider: str | None
    data_delay_note: str | None
    data_sufficiency: DataSufficiency
    warnings: list[str] = Field(default_factory=list)
    bar_scope: Literal["all_stored_bars"] = "all_stored_bars"
    last_bar_complete: bool | None = None
    incomplete_bar_count: int = 0
    bars: list[ChartBarSnapshot]
    series: ChartSeriesSnapshot
    support_resistance: SupportResistanceSnapshot


def _round6(value: float | None) -> float | None:
    return round(value, 6) if value is not None else None


def _latest(series: Sequence[float | None]) -> float | None:
    return series[-1] if series else None


def build_chart_data(
    identity: InstrumentIdentity,
    bars: Sequence[DailyBar],
    *,
    timeframe: Timeframe,
    limit: int,
    source_provider: str | None,
    data_delay_note: str | None,
    timezone_name: str | None = None,
    is_intraday: bool = False,
    detector: SupportResistanceDetector | None = None,
    support_resistance_config: SupportResistanceConfig | None = None,
) -> ChartDataSnapshot:
    """Build a chart payload from ascending stored bars.

    ``bars`` must already be the stored bars for ``timeframe`` in ascending
    date order.  All indicator and support/resistance calculations use the
    full history; only the trailing ``limit`` bars (and the same slice of each
    series) are returned.  ``data_sufficiency`` therefore describes the full
    history and does not depend on ``limit``.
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

    if limit < 1:
        raise ValueError(f"limit must be >= 1, got {limit!r}")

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
        "sma_20": _latest(sma_series[20]),
        "sma_50": _latest(sma_series[50]),
        "sma_200": _latest(sma_series[200]),
        "ema_12": _latest(ema_series[12]),
        "ema_26": _latest(ema_series[26]),
        "ema_50": _latest(ema_series[50]),
        "rsi_14": _latest(rsi_series),
        "macd_line": _latest(macd_series.line),
        "macd_signal": _latest(macd_series.signal),
        "macd_histogram": _latest(macd_series.histogram),
        "bollinger_basis": _latest(bollinger_series.basis),
        "bollinger_upper": _latest(bollinger_series.upper),
        "bollinger_lower": _latest(bollinger_series.lower),
        "atr_14": _latest(atr_series),
    }
    all_ready = all(value is not None for value in latest.values())
    history_bar_count = len(ordered)
    last_bar = ordered[-1] if ordered else None
    last_close_raw = last_bar.close if last_bar is not None else None

    warnings: list[str] = []
    if history_bar_count == 0:
        sufficiency: DataSufficiency = "insufficient"
        warnings.append("no_bars")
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

    incomplete_bar_count = sum(1 for bar in ordered if not bar.is_complete)
    last_bar_complete = last_bar.is_complete if last_bar is not None else None
    if last_bar is not None and not last_bar.is_complete:
        warnings.append("incomplete_last_bar")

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
    if history_bar_count > 0 and not supports_snapshot and not resistances_snapshot:
        warnings.append("no_support_resistance_levels")

    start = max(0, history_bar_count - limit)
    window = ordered[start:]

    def _slice(series: Sequence[float | None]) -> list[float | None]:
        return [_round6(value) for value in series[start:]]

    return ChartDataSnapshot(
        instrument_id=identity.instrument_id,
        symbol=identity.symbol,
        exchange=identity.exchange,
        currency=identity.currency,
        timeframe=timeframe,
        is_intraday=is_intraday,
        timezone=timezone_name,
        bar_count=len(window),
        history_bar_count=history_bar_count,
        first_bar_date=window[0].bar_date if window else None,
        first_bar_timestamp=window[0].bar_timestamp if window else None,
        as_of_bar_date=last_bar.bar_date if last_bar is not None else None,
        as_of_bar_timestamp=last_bar.bar_timestamp if last_bar is not None else None,
        last_close=_round6(last_close_raw),
        source_provider=source_provider,
        data_delay_note=data_delay_note,
        data_sufficiency=sufficiency,
        warnings=warnings,
        last_bar_complete=last_bar_complete,
        incomplete_bar_count=incomplete_bar_count,
        bars=[
            ChartBarSnapshot(
                bar_date=bar.bar_date,
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
                bar_timestamp=bar.bar_timestamp,
                is_complete=bar.is_complete,
            )
            for bar in window
        ],
        series=ChartSeriesSnapshot(
            sma_20=_slice(sma_series[20]),
            sma_50=_slice(sma_series[50]),
            sma_200=_slice(sma_series[200]),
            ema_12=_slice(ema_series[12]),
            ema_26=_slice(ema_series[26]),
            ema_50=_slice(ema_series[50]),
            bollinger_upper=_slice(bollinger_series.upper),
            bollinger_basis=_slice(bollinger_series.basis),
            bollinger_lower=_slice(bollinger_series.lower),
            rsi_14=_slice(rsi_series),
            macd_line=_slice(macd_series.line),
            macd_signal=_slice(macd_series.signal),
            macd_histogram=_slice(macd_series.histogram),
        ),
        support_resistance=SupportResistanceSnapshot(
            supports=supports_snapshot,
            resistances=resistances_snapshot,
        ),
    )
