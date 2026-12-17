"""Deterministic, causal technical indicator calculations on raw OHLC series.

All functions operate on plain sequences (no pandas/NumPy), never round their
results, and return a list aligned with the input where not-yet-valid entries
are ``None``.  Entry ``i`` only depends on inputs ``0..i`` (no look-ahead).
``adj_close`` is deliberately not part of the input model (see D-001).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime


def _require_finite(name: str, value: float) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be finite, got {value!r}")


def _validate_finite_sequence(values: Sequence[float], name: str) -> None:
    for index, value in enumerate(values):
        _require_finite(f"{name}[{index}]", value)


def _validate_daily_bar_values(
    *,
    open: float,
    high: float,
    low: float,
    close: float,
    volume: int | None,
    adj_close: float | None,
) -> None:
    """Reject non-finite/non-positive OHLC and inconsistent bar values."""
    prices = {"open": open, "high": high, "low": low, "close": close}
    for name, value in prices.items():
        _require_finite(name, value)
        if value <= 0:
            raise ValueError(f"{name} must be positive, got {value!r}")
    if high < max(open, close):
        raise ValueError("high must be >= open and close")
    if low > min(open, close):
        raise ValueError("low must be <= open and close")
    if high < low:
        raise ValueError("high must be >= low")
    if volume is not None and (
        isinstance(volume, bool) or not isinstance(volume, int) or volume < 0
    ):
        raise ValueError(f"volume must be a finite non-negative integer, got {volume!r}")
    if adj_close is not None:
        _require_finite("adj_close", adj_close)
        if adj_close <= 0:
            raise ValueError(f"adj_close must be positive, got {adj_close!r}")


@dataclass(frozen=True, slots=True)
class DailyBar:
    """One raw daily OHLCV bar used as analysis input.

    ``adj_close``/``volume`` are validated when present but never used by the
    indicators (D-001).  Invalid values raise ``ValueError`` at construction,
    so an invalid bar can never reach snapshot construction.
    """

    bar_date: date
    open: float
    high: float
    low: float
    close: float
    volume: int | None = None
    adj_close: float | None = None
    # Optional provider metadata used by multi-timeframe chart/analysis
    # read models; indicators never use these fields in their formulas.
    bar_timestamp: datetime | None = None
    is_complete: bool = True

    def __post_init__(self) -> None:
        _validate_daily_bar_values(
            open=self.open,
            high=self.high,
            low=self.low,
            close=self.close,
            volume=self.volume,
            adj_close=self.adj_close,
        )


def validate_daily_bar(bar: DailyBar) -> None:
    """Validate a bar-like object (used as a second guard in snapshot building)."""
    _validate_daily_bar_values(
        open=bar.open,
        high=bar.high,
        low=bar.low,
        close=bar.close,
        volume=getattr(bar, "volume", None),
        adj_close=getattr(bar, "adj_close", None),
    )


@dataclass(frozen=True, slots=True)
class MacdSeries:
    """MACD line, signal line, and histogram aligned with the close series."""

    line: list[float | None]
    signal: list[float | None]
    histogram: list[float | None]


@dataclass(frozen=True, slots=True)
class BollingerBandsSeries:
    """Bollinger basis (middle) and bands aligned with the close series."""

    basis: list[float | None]
    upper: list[float | None]
    lower: list[float | None]


def _validate_period(period: int, name: str = "period") -> None:
    if isinstance(period, bool) or not isinstance(period, int) or period < 1:
        raise ValueError(f"{name} must be a positive integer, got {period!r}")


def sma(values: Sequence[float], period: int) -> list[float | None]:
    """Simple moving average; first valid value at index ``period - 1``."""
    _validate_period(period)
    _validate_finite_sequence(values, "values")
    result: list[float | None] = [None] * len(values)
    if len(values) < period:
        return result
    window_sum = math.fsum(values[:period])
    result[period - 1] = window_sum / period
    for i in range(period, len(values)):
        window_sum += values[i] - values[i - period]
        result[i] = window_sum / period
    return result


def ema(values: Sequence[float], period: int) -> list[float | None]:
    """Exponential moving average seeded with the SMA of the first ``period``
    values; then ``k = 2 / (period + 1)`` recursion."""
    _validate_period(period)
    _validate_finite_sequence(values, "values")
    result: list[float | None] = [None] * len(values)
    if len(values) < period:
        return result
    current = math.fsum(values[:period]) / period
    result[period - 1] = current
    k = 2.0 / (period + 1)
    for i in range(period, len(values)):
        current = values[i] * k + current * (1.0 - k)
        result[i] = current
    return result


def _rsi_from_averages(avg_gain: float, avg_loss: float) -> float:
    if avg_loss == 0.0:
        return 100.0 if avg_gain > 0.0 else 50.0
    if avg_gain == 0.0:
        return 0.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def rsi(closes: Sequence[float], period: int = 14) -> list[float | None]:
    """RSI with Wilder smoothing.

    First averages are the mean gain/loss of the first ``period`` deltas, so
    the first valid value is at index ``period`` (``period + 1`` closes).
    Later averages use Wilder's ``(prev * (period - 1) + current) / period``.
    """
    _validate_period(period)
    _validate_finite_sequence(closes, "closes")
    result: list[float | None] = [None] * len(closes)
    if len(closes) <= period:
        return result

    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, period + 1):
        delta = closes[i] - closes[i - 1]
        gains.append(delta if delta > 0.0 else 0.0)
        losses.append(-delta if delta < 0.0 else 0.0)
    avg_gain = math.fsum(gains) / period
    avg_loss = math.fsum(losses) / period
    result[period] = _rsi_from_averages(avg_gain, avg_loss)

    for i in range(period + 1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gain = delta if delta > 0.0 else 0.0
        loss = -delta if delta < 0.0 else 0.0
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        result[i] = _rsi_from_averages(avg_gain, avg_loss)
    return result


def macd(
    closes: Sequence[float],
    fast_period: int = 12,
    slow_period: int = 26,
    signal_period: int = 9,
) -> MacdSeries:
    """MACD line = EMA(fast) - EMA(slow); signal = SMA-seeded EMA of the line.

    The line first becomes valid at index ``slow_period - 1``; the signal and
    histogram first become valid ``signal_period - 1`` valid line values later.
    """
    _validate_period(fast_period, "fast_period")
    _validate_period(slow_period, "slow_period")
    _validate_period(signal_period, "signal_period")
    if fast_period >= slow_period:
        raise ValueError(
            f"fast_period must be smaller than slow_period, got {fast_period} >= {slow_period}"
        )
    _validate_finite_sequence(closes, "closes")

    n = len(closes)
    line: list[float | None] = [None] * n
    signal: list[float | None] = [None] * n
    histogram: list[float | None] = [None] * n

    fast_ema = ema(closes, fast_period)
    slow_ema = ema(closes, slow_period)
    # Valid line values form a contiguous suffix starting at slow_period - 1.
    valid_line = [
        fast_value - slow_value
        for fast_value, slow_value in zip(fast_ema, slow_ema, strict=True)
        if fast_value is not None and slow_value is not None
    ]
    offset = slow_period - 1
    if not valid_line:
        return MacdSeries(line=line, signal=signal, histogram=histogram)
    for j, value in enumerate(valid_line):
        line[j + offset] = value

    signal_compact = ema(valid_line, signal_period)
    for j, signal_value in enumerate(signal_compact):
        if signal_value is not None:
            idx = j + offset
            signal[idx] = signal_value
            histogram[idx] = line[idx] - signal_value  # type: ignore[operator]
    return MacdSeries(line=line, signal=signal, histogram=histogram)


def bollinger_bands(
    closes: Sequence[float],
    period: int = 20,
    multiplier: float = 2.0,
) -> BollingerBandsSeries:
    """Bollinger Bands: basis = SMA(period); bands = basis +/- multiplier *
    population standard deviation of the same window."""
    _validate_period(period)
    if isinstance(multiplier, bool) or not math.isfinite(multiplier) or multiplier < 0:
        raise ValueError(f"multiplier must be a finite non-negative number, got {multiplier!r}")
    _validate_finite_sequence(closes, "closes")
    n = len(closes)
    basis: list[float | None] = [None] * n
    upper: list[float | None] = [None] * n
    lower: list[float | None] = [None] * n
    if n < period:
        return BollingerBandsSeries(basis=basis, upper=upper, lower=lower)

    for i in range(period - 1, n):
        window = closes[i - period + 1 : i + 1]
        mean = math.fsum(window) / period
        variance = math.fsum((value - mean) ** 2 for value in window) / period
        deviation = multiplier * math.sqrt(variance)
        basis[i] = mean
        upper[i] = mean + deviation
        lower[i] = mean - deviation
    return BollingerBandsSeries(basis=basis, upper=upper, lower=lower)


def true_ranges(
    highs: Sequence[float], lows: Sequence[float], closes: Sequence[float]
) -> list[float | None]:
    """True Range per bar; index 0 is ``None`` because it needs a prior close."""
    if not (len(highs) == len(lows) == len(closes)):
        raise ValueError("highs, lows, and closes must have the same length")
    _validate_finite_sequence(highs, "highs")
    _validate_finite_sequence(lows, "lows")
    _validate_finite_sequence(closes, "closes")
    result: list[float | None] = [None] * len(closes)
    for i in range(1, len(closes)):
        result[i] = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
    return result


def atr(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 14,
) -> list[float | None]:
    """Average True Range with Wilder smoothing.

    True Range starts at the second bar (index 1); the first ATR is the mean
    of the first ``period`` true ranges, at index ``period``.
    """
    _validate_period(period)
    ranges = true_ranges(highs, lows, closes)
    result: list[float | None] = [None] * len(closes)
    if len(closes) <= period:
        return result
    first = [value for value in ranges[1 : period + 1] if value is not None]
    current = math.fsum(first) / period
    result[period] = current
    for i in range(period + 1, len(closes)):
        current_range = ranges[i]
        assert current_range is not None  # i >= 1 always has a true range
        current = (current * (period - 1) + current_range) / period
        result[i] = current
    return result
