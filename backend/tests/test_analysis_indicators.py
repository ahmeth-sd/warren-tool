"""Golden-value tests for deterministic indicator calculations.

Expected values below are derived by hand from the documented formulas
(not by re-running the implementation under test).
"""

from __future__ import annotations

import math
from datetime import date

import pytest

from app.analysis.indicators import (
    DailyBar,
    atr,
    bollinger_bands,
    ema,
    macd,
    rsi,
    sma,
    true_ranges,
)


def assert_series(actual: list[float | None], expected: list[float | None]) -> None:
    assert len(actual) == len(expected)
    for got, want in zip(actual, expected, strict=True):
        if want is None:
            assert got is None
        else:
            assert got == pytest.approx(want, abs=1e-9)


# ---------------------------------------------------------------- SMA / EMA


def test_sma_ramp_and_warmup() -> None:
    values = [float(i) for i in range(1, 21)]  # 1..20
    result = sma(values, 20)
    assert result[:19] == [None] * 19
    assert result[19] == pytest.approx(sum(values) / 20)  # 10.5


def test_sma_constant_series() -> None:
    result = sma([100.0] * 60, 50)
    assert result[48] is None
    assert result[49] == pytest.approx(100.0)
    assert result[-1] == pytest.approx(100.0)


def test_ema_seeded_with_sma_hand_computed() -> None:
    # Seed at idx2: (1+2+3)/3 = 2; k=0.5 -> 4*.5+2*.5=3; 5*.5+3*.5=4; 6*.5+4*.5=5
    assert_series(ema([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], 3), [None, None, 2.0, 3.0, 4.0, 5.0])


def test_ema_seed_is_sma_not_first_value() -> None:
    # Seed idx2: (10+11+13)/3 = 34/3; k=.5 -> 12*.5+34/3*.5 = 35/3; 15*.5+35/3*.5 = 40/3
    result = ema([10.0, 11.0, 13.0, 12.0, 15.0], 3)
    assert_series(result, [None, None, 34 / 3, 35 / 3, 40 / 3])


def test_ema_warmup_boundary() -> None:
    result = ema([1.0] * 12, 12)
    assert result[:11] == [None] * 11
    assert result[11] == pytest.approx(1.0)


# --------------------------------------------------------------------- RSI


def test_rsi_warmup_boundary_default_period() -> None:
    closes = [float(i) for i in range(1, 16)]  # 15 closes, strictly increasing
    result = rsi(closes, 14)
    assert result[:14] == [None] * 14
    assert result[14] == pytest.approx(100.0)  # no losses


def test_rsi_extremes_and_flat() -> None:
    assert rsi([float(i) for i in range(20, 0, -1)], 14)[14] == pytest.approx(0.0)
    assert rsi([100.0] * 20, 14)[14:] == pytest.approx([50.0] * 6)


def test_rsi_wilder_hand_computed() -> None:
    # closes 10,11,10,11,10,11 ; deltas +1,-1,+1,-1,+1 ; period 3
    # idx3: avg_gain=2/3, avg_loss=1/3 -> RS=2   -> 100-100/3
    # idx4: avg_gain=4/9, avg_loss=5/9 -> RS=0.8 -> 100-100/1.8
    # idx5: avg_gain=17/27, avg_loss=10/27 -> RS=1.7 -> 100-100/2.7
    result = rsi([10.0, 11.0, 10.0, 11.0, 10.0, 11.0], 3)
    assert_series(
        result,
        [None, None, None, 100 - 100 / 3, 100 - 100 / 1.8, 100 - 100 / 2.7],
    )


# -------------------------------------------------------------------- MACD


def test_macd_warmup_indices_default() -> None:
    closes = [100.0] * 40
    result = macd(closes)  # 12, 26, 9
    assert result.line[:25] == [None] * 25
    assert result.line[25:] == pytest.approx([0.0] * 15)
    assert result.signal[:33] == [None] * 33
    assert result.signal[33:] == pytest.approx([0.0] * 7)
    assert result.histogram[:33] == [None] * 33
    assert result.histogram[33:] == pytest.approx([0.0] * 7)


def test_macd_on_linear_ramp_hand_derived() -> None:
    # On x=t+1, a seeded EMA_n lags by (n-1)/2: EMA12(t)=x_t-5.5, EMA26(t)=x_t-12.5
    # so the MACD line is a constant 7.0 once valid at idx25. The signal is the
    # SMA-seed EMA of that constant line: 7.0 from idx33; histogram 0.
    closes = [float(i) for i in range(1, 41)]
    result = macd(closes)
    assert result.line[25] == pytest.approx(7.0)
    assert result.line[26] == pytest.approx(7.0)
    assert result.line[32] == pytest.approx(7.0)
    assert result.signal[32] is None
    assert result.signal[33] == pytest.approx(7.0)
    assert result.histogram[33] == pytest.approx(0.0)


def test_macd_short_series_all_none() -> None:
    result = macd([1.0, 2.0, 3.0])
    assert result.line == [None, None, None]
    assert result.signal == [None, None, None]
    assert result.histogram == [None, None, None]


# ------------------------------------------------------------------ Bollinger


def test_bollinger_population_stddev_hand_computed() -> None:
    # Window [1,2,3]: mean 2, population variance (1+0+1)/3 = 2/3.
    # (Sample stddev would be 1.0, so this distinguishes the convention.)
    result = bollinger_bands([1.0, 2.0, 3.0], 3, 2.0)
    sd = math.sqrt(2 / 3)
    assert_series(result.basis, [None, None, 2.0])
    assert_series(result.upper, [None, None, 2.0 + 2 * sd])
    assert_series(result.lower, [None, None, 2.0 - 2 * sd])


def test_bollinger_warmup_and_constant_series() -> None:
    result = bollinger_bands([100.0] * 20, 20, 2.0)
    assert result.basis[:19] == [None] * 19
    assert result.basis[19] == pytest.approx(100.0)
    assert result.upper[19] == pytest.approx(100.0)
    assert result.lower[19] == pytest.approx(100.0)


# --------------------------------------------------------------------- ATR


def test_true_range_and_atr_hand_computed() -> None:
    highs = [100.0, 102.0, 103.0, 107.0, 104.0, 100.0]
    lows = [99.0, 100.0, 101.0, 102.0, 98.0, 97.0]
    closes = [100.0, 101.0, 102.0, 106.0, 99.0, 98.0]
    # TR: -, 2, 2, 5, max(6,2,8)=8, 3 ; period 3
    # ATR idx3 = (2+2+5)/3 = 3 ; idx4 = (3*2+8)/3 = 14/3 ; idx5 = (14/3*2+3)/3 = 37/9
    assert_series(true_ranges(highs, lows, closes), [None, 2.0, 2.0, 5.0, 8.0, 3.0])
    assert_series(atr(highs, lows, closes, 3), [None, None, None, 3.0, 14 / 3, 37 / 9])


def test_atr_warmup_boundary_default_period() -> None:
    highs = [101.0] * 15
    lows = [99.0] * 15
    closes = [100.0] * 15
    result = atr(highs, lows, closes, 14)
    assert result[:14] == [None] * 14
    assert result[14] == pytest.approx(2.0)  # every TR is exactly H-L = 2


def test_atr_flat_zero_range_is_zero() -> None:
    result = atr([100.0] * 20, [100.0] * 20, [100.0] * 20, 14)
    assert result[14] == pytest.approx(0.0)
    assert result[-1] == pytest.approx(0.0)


# --------------------------------------------------------- validation / causal


@pytest.mark.parametrize("bad_period", [0, -1, -5, True, 2.5])  # type: ignore[arg-type]
def test_invalid_period_raises_value_error(bad_period: object) -> None:
    with pytest.raises(ValueError):
        sma([1.0, 2.0], bad_period)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        ema([1.0, 2.0], bad_period)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        rsi([1.0, 2.0], bad_period)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        atr([1.0], [1.0], [1.0], bad_period)  # type: ignore[arg-type]


def test_macd_invalid_periods_raise() -> None:
    with pytest.raises(ValueError):
        macd([1.0] * 30, fast_period=26, slow_period=12)
    with pytest.raises(ValueError):
        macd([1.0] * 30, fast_period=12, slow_period=12)
    with pytest.raises(ValueError):
        macd([1.0] * 30, fast_period=0)
    with pytest.raises(ValueError):
        macd([1.0] * 30, signal_period=0)


def test_bollinger_invalid_multiplier_raises() -> None:
    with pytest.raises(ValueError):
        bollinger_bands([1.0] * 20, 20, -1.0)


def test_atr_mismatched_lengths_raise() -> None:
    with pytest.raises(ValueError):
        atr([1.0, 2.0], [1.0], [1.0, 2.0], 14)


def test_empty_and_short_series_do_not_raise() -> None:
    assert sma([], 20) == []
    assert sma([5.0], 20) == [None]
    assert ema([], 12) == []
    assert rsi([1.0, 2.0], 14) == [None, None]
    assert atr([], [], [], 14) == []


def _deterministic_closes(n: int) -> list[float]:
    return [100.0 + ((i * 7) % 13) - 6 + i * 0.1 for i in range(n)]


def test_prefix_invariance_no_lookahead() -> None:
    """Values for the first k bars must not change when future bars are added."""
    closes = _deterministic_closes(120)
    k = 80
    prefix = closes[:k]

    full_sma = sma(closes, 20)
    pref_sma = sma(prefix, 20)
    assert pref_sma == full_sma[:k]

    full_ema = ema(closes, 12)
    assert ema(prefix, 12) == full_ema[:k]

    full_rsi = rsi(closes, 14)
    assert rsi(prefix, 14) == full_rsi[:k]

    full_macd = macd(closes)
    pref_macd = macd(prefix)
    assert pref_macd.line == full_macd.line[:k]
    assert pref_macd.signal == full_macd.signal[:k]
    assert pref_macd.histogram == full_macd.histogram[:k]

    full_bb = bollinger_bands(closes, 20, 2.0)
    pref_bb = bollinger_bands(prefix, 20, 2.0)
    assert pref_bb.basis == full_bb.basis[:k]
    assert pref_bb.upper == full_bb.upper[:k]
    assert pref_bb.lower == full_bb.lower[:k]

    highs = [c + 1.0 for c in closes]
    lows = [c - 1.0 for c in closes]
    assert atr(highs[:k], lows[:k], prefix, 14) == atr(highs, lows, closes, 14)[:k]


# ------------------------------------------------- finite / OHLCV validation


def _valid_bar_kwargs() -> dict[str, object]:
    return {
        "bar_date": date(2024, 1, 2),
        "open": 100.0,
        "high": 101.0,
        "low": 99.0,
        "close": 100.0,
        "volume": 1_000_000,
        "adj_close": 100.0,
    }


@pytest.mark.parametrize("bad_value", [math.nan, math.inf, -math.inf])
def test_indicator_functions_reject_nonfinite_values(bad_value: float) -> None:
    closes = [100.0] * 19 + [bad_value]
    with pytest.raises(ValueError):
        sma(closes, 20)
    with pytest.raises(ValueError):
        ema(closes, 20)
    with pytest.raises(ValueError):
        rsi(closes, 14)
    with pytest.raises(ValueError):
        macd(closes)
    with pytest.raises(ValueError):
        bollinger_bands(closes, 20, 2.0)
    with pytest.raises(ValueError):
        atr([101.0] * 20, [99.0] * 20, closes, 14)
    with pytest.raises(ValueError):
        true_ranges([101.0] * 19 + [bad_value], [99.0] * 20, closes)


@pytest.mark.parametrize(
    "override",
    [
        {"open": math.nan},
        {"high": math.inf},
        {"low": -math.inf},
        {"close": math.nan},
        {"open": 0.0},
        {"close": -1.0},
        {"high": 99.0},  # high < close
        {"low": 101.0},  # low > close
        {"open": 102.0, "high": 101.0},  # high < open
        {"adj_close": math.nan},
        {"adj_close": math.inf},
        {"adj_close": 0.0},
        {"adj_close": -5.0},
    ],
)
def test_daily_bar_rejects_invalid_ohlc_and_adj_close(override: dict[str, object]) -> None:
    kwargs = {**_valid_bar_kwargs(), **override}
    with pytest.raises(ValueError):
        DailyBar(**kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad_volume", [math.nan, math.inf, -math.inf, -1, 1.5, True])
def test_daily_bar_rejects_invalid_volume(bad_volume: object) -> None:
    kwargs = {**_valid_bar_kwargs(), "volume": bad_volume}
    with pytest.raises(ValueError):
        DailyBar(**kwargs)  # type: ignore[arg-type]


def test_daily_bar_accepts_valid_ohlcv() -> None:
    bar = DailyBar(**_valid_bar_kwargs())  # type: ignore[arg-type]
    assert bar.volume == 1_000_000
    assert bar.adj_close == pytest.approx(100.0)
    # Volume/adj_close are optional for pure OHLC callers.
    minimal = DailyBar(bar_date=date(2024, 1, 2), open=100.0, high=101.0, low=99.0, close=100.0)
    assert minimal.volume is None
    assert minimal.adj_close is None
