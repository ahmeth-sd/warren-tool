"""OHLCV validation and normalization before persistence."""

import math
from collections.abc import Iterable
from datetime import date

from app.providers.base import ProviderBar


class BarNormalizationError(ValueError):
    """Raised when provider bars violate required OHLCV invariants."""


def normalize_bars(bars: Iterable[ProviderBar]) -> list[ProviderBar]:
    """Validate bars, drop duplicate dates keeping the last row, and sort ascending."""
    by_date: dict[date, ProviderBar] = {}
    problems: list[str] = []

    for bar in bars:
        problem = _validate_bar(bar)
        if problem is not None:
            problems.append(f"{bar.bar_date.isoformat()}: {problem}")
        else:
            by_date[bar.bar_date] = bar

    if problems:
        detail = "; ".join(problems[:5])
        if len(problems) > 5:
            detail += f"; ... ({len(problems)} invalid bars)"
        raise BarNormalizationError(f"Invalid OHLCV bars: {detail}")

    if not by_date:
        raise BarNormalizationError("Provider returned no usable OHLCV bars")

    return [by_date[bar_date] for bar_date in sorted(by_date)]


def _validate_bar(bar: ProviderBar) -> str | None:
    prices = {
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
    }
    for name, value in prices.items():
        if not math.isfinite(value):
            return f"{name} is not finite"
        if value <= 0:
            return f"{name} must be positive"

    if bar.adj_close is not None:
        if not math.isfinite(bar.adj_close):
            return "adj_close is not finite"
        if bar.adj_close <= 0:
            return "adj_close must be positive"

    if not isinstance(bar.volume, int) or bar.volume < 0:
        return "volume must be a non-negative integer"

    if bar.high < max(bar.open, bar.close):
        return "high must be >= open and close"
    if bar.low > min(bar.open, bar.close):
        return "low must be <= open and close"
    if bar.high < bar.low:
        return "high must be >= low"
    return None
