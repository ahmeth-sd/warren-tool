"""Deterministic pivot/cluster support and resistance zones.

A swing high must be strictly greater than the ``pivot_left`` highs before it
and the ``pivot_right`` highs after it (and symmetrically for swing lows), so
plateau/equal neighbours never form a pivot and a pivot is only emitted once
its right-hand bars exist (confirmed, no look-ahead).  Near prices are then
clustered into zones.  ``SupportResistanceDetector`` is the protocol behind
which alternative detectors can be swapped; the bundled implementation is
``PivotClusterSupportResistanceDetector``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Protocol

from app.analysis.indicators import DailyBar


@dataclass(frozen=True, slots=True)
class SupportResistanceConfig:
    """Deterministic parameters for the pivot/cluster detector."""

    pivot_left: int = 5
    pivot_right: int = 5
    lookback_bars: int = 250
    tolerance_percent: float = 0.01
    tolerance_atr_factor: float = 0.5

    def __post_init__(self) -> None:
        if self.pivot_left < 1 or self.pivot_right < 1:
            raise ValueError("pivot_left and pivot_right must be >= 1")
        if self.lookback_bars < 1:
            raise ValueError("lookback_bars must be >= 1")
        if self.tolerance_percent < 0 or self.tolerance_atr_factor < 0:
            raise ValueError("tolerances must be non-negative")


@dataclass(frozen=True, slots=True)
class PriceLevelZone:
    """One clustered support/resistance zone (never a single invented line)."""

    zone_low: float
    zone_high: float
    level: float
    touches: int
    strength: int
    last_touch_date: date


@dataclass(frozen=True, slots=True)
class SupportResistanceResult:
    """Zones below/above the last close, each sorted by importance."""

    supports: tuple[PriceLevelZone, ...]
    resistances: tuple[PriceLevelZone, ...]


class SupportResistanceDetector(Protocol):
    """Interface for support/resistance detection implementations."""

    def detect(
        self,
        bars: list[DailyBar],
        *,
        last_close: float | None,
        atr14: float | None,
    ) -> SupportResistanceResult:
        """Return importance-sorted support/resistance zones for ``bars``."""
        ...


def _importance_key(zone: PriceLevelZone, last_close: float) -> tuple[int, int, float, float]:
    return (
        -zone.touches,
        -zone.last_touch_date.toordinal(),
        abs(zone.level - last_close),
        zone.level,
    )


@dataclass(frozen=True, slots=True)
class PivotClusterSupportResistanceDetector:
    """Pivot detection plus tolerance clustering into price zones."""

    config: SupportResistanceConfig = SupportResistanceConfig()

    def detect(
        self,
        bars: list[DailyBar],
        *,
        last_close: float | None,
        atr14: float | None,
    ) -> SupportResistanceResult:
        """Detect zones from the last ``lookback_bars`` bars.

        Importance order: touches descending, last touch descending, distance
        of ``level`` from ``last_close`` ascending, then ``level`` ascending.
        """
        if atr14 is not None and atr14 < 0:
            raise ValueError(f"atr14 must be non-negative, got {atr14!r}")
        if last_close is None or not bars:
            return SupportResistanceResult(supports=(), resistances=())

        config = self.config
        window = bars[-config.lookback_bars :]
        swing_highs = self._swing_highs(window)
        swing_lows = self._swing_lows(window)

        supports: list[PriceLevelZone] = []
        resistances: list[PriceLevelZone] = []
        for zone in self._cluster(swing_highs, atr14):
            if zone.zone_low > last_close:
                resistances.append(zone)
        for zone in self._cluster(swing_lows, atr14):
            if zone.zone_high < last_close:
                supports.append(zone)

        supports.sort(key=lambda zone: _importance_key(zone, last_close))
        resistances.sort(key=lambda zone: _importance_key(zone, last_close))
        return SupportResistanceResult(
            supports=tuple(supports),
            resistances=tuple(resistances),
        )

    def _swing_highs(self, bars: list[DailyBar]) -> list[tuple[date, float]]:
        left, right = self.config.pivot_left, self.config.pivot_right
        swings: list[tuple[date, float]] = []
        for i in range(left, len(bars) - right):
            price = bars[i].high
            if all(bars[j].high < price for j in range(i - left, i + right + 1) if j != i):
                swings.append((bars[i].bar_date, price))
        return swings

    def _swing_lows(self, bars: list[DailyBar]) -> list[tuple[date, float]]:
        left, right = self.config.pivot_left, self.config.pivot_right
        swings: list[tuple[date, float]] = []
        for i in range(left, len(bars) - right):
            price = bars[i].low
            if all(bars[j].low > price for j in range(i - left, i + right + 1) if j != i):
                swings.append((bars[i].bar_date, price))
        return swings

    def _cluster(
        self,
        swings: list[tuple[date, float]],
        atr14: float | None,
    ) -> list[PriceLevelZone]:
        if not swings:
            return []
        ordered = sorted(swings, key=lambda swing: (swing[1], swing[0]))
        clusters: list[list[tuple[date, float]]] = [[ordered[0]]]
        for swing in ordered[1:]:
            price = swing[1]
            tolerance = price * self.config.tolerance_percent
            if atr14 is not None:
                tolerance = max(tolerance, atr14 * self.config.tolerance_atr_factor)
            mean = sum(p for _, p in clusters[-1]) / len(clusters[-1])
            if abs(price - mean) <= tolerance:
                clusters[-1].append(swing)
            else:
                clusters.append([swing])

        zones: list[PriceLevelZone] = []
        for cluster in clusters:
            prices = [p for _, p in cluster]
            zones.append(
                PriceLevelZone(
                    zone_low=min(prices),
                    zone_high=max(prices),
                    level=sum(prices) / len(prices),
                    touches=len(prices),
                    strength=len(prices),
                    last_touch_date=max(d for d, _ in cluster),
                )
            )
        return zones
