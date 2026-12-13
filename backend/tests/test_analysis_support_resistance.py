"""Tests for pivot/cluster support-resistance detection (5/5, 250 lookback)."""

from __future__ import annotations

from datetime import date, timedelta

from app.analysis.indicators import DailyBar
from app.analysis.support_resistance import (
    PivotClusterSupportResistanceDetector,
    SupportResistanceConfig,
)

START = date(2024, 1, 1)


def make_bars(
    n: int,
    *,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
    close: float = 95.0,
) -> list[DailyBar]:
    bars: list[DailyBar] = []
    for i in range(n):
        high = highs[i] if highs is not None else 100.0
        low = lows[i] if lows is not None else 90.0
        bars.append(
            DailyBar(
                bar_date=START + timedelta(days=i),
                open=close,
                high=high,
                low=low,
                close=close,
            )
        )
    return bars


def with_values(base: list[float], changes: dict[int, float]) -> list[float]:
    values = list(base)
    for index, value in changes.items():
        values[index] = value
    return values


def test_clear_swing_high_and_low_become_single_zones() -> None:
    n = 21
    highs = with_values([100.0] * n, {10: 110.0})
    lows = with_values([90.0] * n, {10: 80.0})
    result = PivotClusterSupportResistanceDetector().detect(
        make_bars(n, highs=highs, lows=lows), last_close=95.0, atr14=None
    )
    assert len(result.resistances) == 1
    resistance = result.resistances[0]
    assert resistance.level == 110.0
    assert resistance.zone_low == resistance.zone_high == 110.0
    assert resistance.touches == resistance.strength == 1
    assert resistance.last_touch_date == START + timedelta(days=10)

    assert len(result.supports) == 1
    assert result.supports[0].level == 80.0


def test_pivot_needs_five_right_bars_confirmation() -> None:
    n = 21
    # idx15 has exactly 5 bars after it (16..20) -> confirmed.
    highs = with_values([100.0] * n, {15: 110.0})
    confirmed = PivotClusterSupportResistanceDetector().detect(
        make_bars(n, highs=highs), last_close=95.0, atr14=None
    )
    assert [zone.level for zone in confirmed.resistances] == [110.0]

    # idx16 has only 4 bars after it -> not yet confirmed/appears nowhere.
    highs = with_values([100.0] * n, {16: 110.0})
    unconfirmed = PivotClusterSupportResistanceDetector().detect(
        make_bars(n, highs=highs), last_close=95.0, atr14=None
    )
    assert unconfirmed.resistances == ()

    # Final pivot 3 bars from the end must never appear (no look-ahead).
    highs = with_values([100.0] * n, {18: 130.0})
    tail = PivotClusterSupportResistanceDetector().detect(
        make_bars(n, highs=highs), last_close=95.0, atr14=None
    )
    assert tail.resistances == ()


def test_plateau_equal_neighbours_are_not_pivots() -> None:
    n = 21
    highs = with_values([100.0] * n, {10: 110.0, 11: 110.0})
    result = PivotClusterSupportResistanceDetector().detect(
        make_bars(n, highs=highs), last_close=95.0, atr14=None
    )
    assert result.resistances == ()


def test_clustering_within_percent_tolerance_merges() -> None:
    n = 31
    # 110 and 111: percent tolerance at 111 is 1.11 -> same cluster.
    highs = with_values([100.0] * n, {5: 110.0, 15: 111.0})
    result = PivotClusterSupportResistanceDetector().detect(
        make_bars(n, highs=highs), last_close=95.0, atr14=None
    )
    assert len(result.resistances) == 1
    zone = result.resistances[0]
    assert zone.touches == 2
    assert zone.strength == 2
    assert zone.level == 110.5
    assert zone.zone_low == 110.0
    assert zone.zone_high == 111.0


def test_clustering_outside_tolerance_stays_separate() -> None:
    n = 31
    highs = with_values([100.0] * n, {5: 110.0, 15: 113.0})
    result = PivotClusterSupportResistanceDetector().detect(
        make_bars(n, highs=highs), last_close=95.0, atr14=None
    )
    assert sorted(zone.level for zone in result.resistances) == [110.0, 113.0]


def test_atr_tolerance_widens_cluster() -> None:
    n = 31
    highs = with_values([100.0] * n, {5: 110.0, 15: 114.0})
    bars = make_bars(n, highs=highs)
    # Percent-only tolerance (~1.1) keeps them apart ...
    percent_only = PivotClusterSupportResistanceDetector().detect(bars, last_close=95.0, atr14=None)
    assert len(percent_only.resistances) == 2
    # ... but ATR tolerance 10 * 0.5 = 5 merges 110/114 (dist to mean 110 is 4).
    with_atr = PivotClusterSupportResistanceDetector().detect(bars, last_close=95.0, atr14=10.0)
    assert len(with_atr.resistances) == 1
    assert with_atr.resistances[0].touches == 2


def test_zone_containing_last_close_is_excluded_from_both_sides() -> None:
    n = 31
    # Support cluster 80..84 straddles last_close=82 -> excluded entirely.
    lows = with_values([90.0] * n, {5: 80.0, 15: 84.0})
    bars = make_bars(n, lows=lows)
    detector = PivotClusterSupportResistanceDetector()
    straddling = detector.detect(bars, last_close=82.0, atr14=10.0)
    assert straddling.supports == ()
    assert straddling.resistances == ()

    below = detector.detect(bars, last_close=95.0, atr14=10.0)
    assert [zone.level for zone in below.supports] == [82.0]


def test_importance_ordering_touches_then_recency() -> None:
    n = 41
    # dips: 80@5, 80@15 (cluster, touches=2), 85@25, 70@35 (touches=1 each)
    lows = with_values([90.0] * n, {5: 80.0, 15: 80.0, 25: 85.0, 35: 70.0})
    result = PivotClusterSupportResistanceDetector().detect(
        make_bars(n, lows=lows), last_close=95.0, atr14=None
    )
    # touches first (80), then more recent last touch wins (70@35 before 85@25).
    assert [zone.level for zone in result.supports] == [80.0, 70.0, 85.0]
    assert result.supports[0].touches == 2


def test_lookback_limits_to_last_250_bars() -> None:
    n = 260
    highs = with_values([100.0] * n, {5: 120.0, 250: 105.0})
    result = PivotClusterSupportResistanceDetector().detect(
        make_bars(n, highs=highs), last_close=95.0, atr14=None
    )
    assert [zone.level for zone in result.resistances] == [105.0]


def test_too_few_bars_yield_no_zones() -> None:
    result = PivotClusterSupportResistanceDetector().detect(
        make_bars(10), last_close=95.0, atr14=None
    )
    assert result.supports == ()
    assert result.resistances == ()


def test_empty_input_and_no_last_close() -> None:
    detector = PivotClusterSupportResistanceDetector()
    assert detector.detect([], last_close=None, atr14=None).supports == ()
    assert detector.detect(make_bars(21), last_close=None, atr14=None).resistances == ()


def test_custom_config_is_honored() -> None:
    n = 13
    # With 2/2 pivots idx6 (2 bars each side) is a pivot; default 5/5 needs 11+.
    highs = with_values([100.0] * n, {6: 110.0})
    detector = PivotClusterSupportResistanceDetector(
        SupportResistanceConfig(pivot_left=2, pivot_right=2)
    )
    result = detector.detect(make_bars(n, highs=highs), last_close=95.0, atr14=None)
    assert [zone.level for zone in result.resistances] == [110.0]
