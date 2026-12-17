"""OHLCV validation and normalization before persistence."""

import logging
import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from app.providers.base import ProviderBar
from app.timeframes import bar_storage_key

logger = logging.getLogger(__name__)

# Yahoo occasionally returns a small number of historical rows whose High/Low
# does not contain Open/Close (for example by a cent, or an isolated bad
# weekly print).  A full sync rejects the response when more than this many
# bars are malformed; up to this many are skipped and reported so invalid
# values are never persisted or silently accepted.
MAX_SKIPPED_INVALID_BARS = 25


class BarNormalizationError(ValueError):
    """Raised when provider bars violate required OHLCV invariants."""


@dataclass(frozen=True, slots=True)
class NormalizationReport:
    """Normalized bars plus labels of malformed bars that were skipped."""

    bars: list[ProviderBar]
    skipped: list[str]


def normalize_bars(bars: Iterable[ProviderBar]) -> list[ProviderBar]:
    """Validate bars, drop duplicate bar identities keeping the last, and sort ascending.

    Calendar bars are deduplicated by date; intraday bars by their provider
    timestamp (preserving the original offset).  No value is aggregated or
    resampled here, and every malformed bar is rejected.
    """
    return normalize_bars_report(bars).bars


def normalize_bars_report(
    bars: Iterable[ProviderBar],
    *,
    max_invalid: int = 0,
) -> NormalizationReport:
    """Normalize bars, optionally skipping a bounded number of malformed rows.

    With the default ``max_invalid=0`` any invalid bar fails the whole batch
    (used for mapping verification and strict callers).  Sync passes a small
    bound so isolated provider defects do not block an otherwise valid
    history, while the skipped identities are logged and surfaced in the
    sync note instead of being accepted as valid OHLCV.
    """
    by_key: dict[str, tuple[float | int, ProviderBar]] = {}
    problems: list[str] = []

    for bar in bars:
        label = _bar_label(bar)
        problem = _validate_bar(bar)
        if problem is not None:
            problems.append(f"{label}: {problem}")
        else:
            key = bar_storage_key(bar.bar_date, bar.bar_timestamp)
            by_key[key] = (_sort_key(bar), bar)

    if len(problems) > max_invalid:
        detail = "; ".join(problems[:5])
        if len(problems) > 5:
            detail += f"; ... ({len(problems)} invalid bars)"
        raise BarNormalizationError(f"Invalid OHLCV bars: {detail}")

    if problems:
        logger.warning(
            "Skipping %d malformed provider OHLCV bar(s): %s",
            len(problems),
            "; ".join(problems[:5]),
        )

    if not by_key:
        raise BarNormalizationError("Provider returned no usable OHLCV bars")

    ordered_keys = sorted(by_key, key=lambda item: by_key[item][0])
    return NormalizationReport(
        bars=[by_key[key][1] for key in ordered_keys],
        skipped=problems,
    )


def _bar_label(bar: ProviderBar) -> str:
    if bar.bar_timestamp is not None:
        return bar.bar_timestamp.isoformat()
    return bar.bar_date.isoformat()


def _sort_key(bar: ProviderBar) -> float | int:
    if bar.bar_timestamp is not None:
        timestamp = bar.bar_timestamp
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=UTC)
        return timestamp.astimezone(UTC).timestamp()
    return bar.bar_date.toordinal()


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

    if bar.bar_timestamp is not None:
        if not isinstance(bar.bar_timestamp, datetime):
            return "bar_timestamp must be a datetime"
        if bar.bar_timestamp.tzinfo is None or bar.bar_timestamp.utcoffset() is None:
            return "bar_timestamp must be timezone-aware"
        if bar.bar_timestamp.date() != bar.bar_date:
            return "bar_timestamp date must match bar_date (no timezone date shift)"

    if bar.high < max(bar.open, bar.close):
        return "high must be >= open and close"
    if bar.low > min(bar.open, bar.close):
        return "low must be <= open and close"
    if bar.high < bar.low:
        return "high must be >= low"
    return None
