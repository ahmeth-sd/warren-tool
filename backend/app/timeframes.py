"""Central, provider-native timeframe registry.

Timeframes are direct provider intervals: no timeframe is resampled or
aggregated from another timeframe.  Every layer (validation, sync, provider,
migration, chart read model, frontend options) derives its allowed timeframe
set and metadata from this module.

The list only contains Yahoo Finance intervals that were verified to return
real historical data for US and European instruments.  ``4h`` is intentionally
absent because the provider does not offer it and MarketScope does not
aggregate bars.
"""

from __future__ import annotations

from calendar import monthrange
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal, get_args
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

Timeframe = Literal[
    "1m",
    "2m",
    "5m",
    "15m",
    "30m",
    "1h",
    "90m",
    "1d",
    "5d",
    "1wk",
    "1mo",
    "3mo",
]

SUPPORTED_TIMEFRAMES: tuple[Timeframe, ...] = get_args(Timeframe)
TIMEFRAME_CHECK_SQL = (
    "timeframe IN (" + ", ".join(f"'{code}'" for code in SUPPORTED_TIMEFRAMES) + ")"
)


@dataclass(frozen=True, slots=True)
class TimeframeSpec:
    """Static metadata for one provider-native timeframe."""

    code: Timeframe
    provider_interval: str
    label: str
    is_intraday: bool
    duration: timedelta | None
    default_period: str
    data_delay_note: str


_EOD_DELAY_NOTE = "End-of-day data may be delayed."
_INTRADAY_DELAY_NOTE = "Intraday data may be delayed and is not a live quote."
_HISTORICAL_DELAY_NOTE = "Historical data may be delayed."


TIMEFRAME_SPECS: tuple[TimeframeSpec, ...] = (
    TimeframeSpec("1m", "1m", "1 dakika", True, timedelta(minutes=1), "max", _INTRADAY_DELAY_NOTE),
    TimeframeSpec("2m", "2m", "2 dakika", True, timedelta(minutes=2), "max", _INTRADAY_DELAY_NOTE),
    TimeframeSpec("5m", "5m", "5 dakika", True, timedelta(minutes=5), "max", _INTRADAY_DELAY_NOTE),
    TimeframeSpec(
        "15m", "15m", "15 dakika", True, timedelta(minutes=15), "max", _INTRADAY_DELAY_NOTE
    ),
    TimeframeSpec(
        "30m", "30m", "30 dakika", True, timedelta(minutes=30), "max", _INTRADAY_DELAY_NOTE
    ),
    TimeframeSpec("1h", "1h", "1 saat", True, timedelta(hours=1), "max", _INTRADAY_DELAY_NOTE),
    TimeframeSpec(
        "90m", "90m", "90 dakika", True, timedelta(minutes=90), "max", _INTRADAY_DELAY_NOTE
    ),
    # Existing daily/weekly defaults are preserved to avoid changing M1 behavior.
    TimeframeSpec("1d", "1d", "Günlük", False, None, "5y", _EOD_DELAY_NOTE),
    TimeframeSpec("5d", "5d", "5 gün", False, None, "max", _HISTORICAL_DELAY_NOTE),
    TimeframeSpec("1wk", "1wk", "Haftalık", False, None, "10y", _EOD_DELAY_NOTE),
    TimeframeSpec("1mo", "1mo", "Aylık", False, None, "max", _HISTORICAL_DELAY_NOTE),
    TimeframeSpec("3mo", "3mo", "3 aylık", False, None, "max", _HISTORICAL_DELAY_NOTE),
)

TIMEFRAME_BY_CODE: Mapping[Timeframe, TimeframeSpec] = {spec.code: spec for spec in TIMEFRAME_SPECS}

INTRADAY_TIMEFRAMES: frozenset[Timeframe] = frozenset(
    spec.code for spec in TIMEFRAME_SPECS if spec.is_intraday
)


def is_supported_timeframe(value: str) -> bool:
    """Return whether ``value`` is a supported provider-native timeframe."""
    return value in TIMEFRAME_BY_CODE


def get_timeframe_spec(value: str) -> TimeframeSpec:
    """Return the registry entry or raise a clear ``ValueError``."""
    try:
        return TIMEFRAME_BY_CODE[value]  # type: ignore[index]
    except KeyError as exc:
        supported = ", ".join(SUPPORTED_TIMEFRAMES)
        raise ValueError(
            f"Unsupported timeframe {value!r}. Supported timeframes: {supported}"
        ) from exc


def is_intraday_timeframe(value: str) -> bool:
    """Return whether the timeframe represents intraday (timestamped) bars."""
    return get_timeframe_spec(value).is_intraday


def bar_storage_key(bar_date: date, bar_timestamp: datetime | None) -> str:
    """Return the stable per-bar storage identity.

    Calendar bars keep the historical ``YYYY-MM-DD`` date key so existing
    ``1d``/``1wk`` rows remain compatible.  Intraday bars use the provider's
    timezone-aware ISO timestamp without any UTC/local conversion.
    """
    if bar_timestamp is not None:
        return bar_timestamp.isoformat()
    return bar_date.isoformat()


def parse_stored_timestamp(value: str | None) -> datetime | None:
    """Parse an intraday storage timestamp, returning ``None`` for date keys."""
    if value is None or "T" not in value:
        return None
    return datetime.fromisoformat(value)


def _resolve_zone(timezone_name: str | None) -> ZoneInfo:
    if timezone_name:
        try:
            return ZoneInfo(timezone_name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return ZoneInfo("UTC")


def _to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


# Regular session close (exchange-local) for the seeded exchanges.  Yahoo's
# final bar of a session is a partial bar (e.g. the 15:30 ``1h`` bar covers
# 15:30-16:00), so completeness is capped at the session close instead of
# one full duration after the bar start.  Calendar bars for the current
# period complete at the close of their last trading day rather than at
# the next calendar rollover.  Unknown zones keep the conservative rules.
_MARKET_CLOSE_BY_ZONE: dict[str, time] = {
    "America/New_York": time(16, 0),
    "Europe/London": time(16, 30),
    "Europe/Berlin": time(17, 30),
}


def _session_close_utc(day: date, zone: ZoneInfo, close_time: time) -> datetime:
    return datetime.combine(day, close_time, tzinfo=zone).astimezone(UTC)


def bar_is_complete(
    timeframe: str,
    bar_date: date,
    bar_timestamp: datetime | str | None,
    *,
    timezone_name: str | None,
    now: datetime,
) -> bool:
    """Determine whether a stored provider bar is complete at ``now``.

    A naive ``now`` is interpreted as UTC (the production clock is
    ``utc_now_naive``); an aware ``now`` is converted to UTC.  Intraday
    completeness compares the provider-native bar start timestamp (with its
    original offset) plus the timeframe duration against the current UTC
    instant, capped at the exchange session close for known zones so the
    final partial bar of a session completes at the close.  Calendar bars
    complete once their period is over: for known zones the current period
    completes at the close of its last trading day (today for ``1d``, the
    ISO-week Friday for ``1wk``, the last calendar day for ``1mo``/``3mo``);
    unknown zones keep the conservative calendar-rollover rule.
    """
    spec = get_timeframe_spec(timeframe)
    zone = _resolve_zone(timezone_name)
    now_utc = _to_utc(now)
    close_time = _MARKET_CLOSE_BY_ZONE.get(timezone_name or "")
    local_now = now_utc.astimezone(zone)

    if spec.is_intraday:
        timestamp = bar_timestamp
        if isinstance(timestamp, str):
            timestamp = datetime.fromisoformat(timestamp)
        if timestamp is None:
            timestamp = datetime.combine(bar_date, time.min)
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=zone)
        duration = spec.duration or timedelta(0)
        start_utc = timestamp.astimezone(UTC)
        bar_end = start_utc + duration
        if close_time is not None:
            session_close = _session_close_utc(start_utc.astimezone(zone).date(), zone, close_time)
            if start_utc < session_close < bar_end:
                bar_end = session_close
        return now_utc >= bar_end

    local_today = local_now.date()
    if spec.code == "1d":
        if bar_date < local_today:
            return True
        if bar_date == local_today and close_time is not None:
            return local_now.time() >= close_time
        return False
    if spec.code == "5d":
        return bar_date < local_today
    if spec.code == "1wk":
        bar_iso = bar_date.isocalendar()
        today_iso = local_today.isocalendar()
        if (bar_iso.year, bar_iso.week) < (today_iso.year, today_iso.week):
            return True
        if close_time is None or local_today < bar_date:
            return False
        friday = (
            bar_date + timedelta(days=4 - bar_date.weekday())
            if bar_date.weekday() <= 4
            else bar_date - timedelta(days=bar_date.weekday() - 4)
        )
        if local_today > friday:
            return True
        return local_today == friday and local_now.time() >= close_time
    if spec.code == "1mo":
        if (bar_date.year, bar_date.month) < (local_today.year, local_today.month):
            return True
        if close_time is None:
            return False
        last_day = date(
            bar_date.year,
            bar_date.month,
            monthrange(bar_date.year, bar_date.month)[1],
        )
        return local_today == last_day and local_now.time() >= close_time
    if spec.code == "3mo":
        bar_quarter = (bar_date.year, (bar_date.month - 1) // 3)
        today_quarter = (local_today.year, (local_today.month - 1) // 3)
        if bar_quarter < today_quarter:
            return True
        if close_time is None:
            return False
        quarter_end_month = (bar_quarter[1] + 1) * 3
        last_day = date(
            bar_date.year,
            quarter_end_month,
            monthrange(bar_date.year, quarter_end_month)[1],
        )
        return local_today == last_day and local_now.time() >= close_time
    return bar_date < local_today


__all__ = [
    "INTRADAY_TIMEFRAMES",
    "SUPPORTED_TIMEFRAMES",
    "TIMEFRAME_BY_CODE",
    "TIMEFRAME_CHECK_SQL",
    "TIMEFRAME_SPECS",
    "Timeframe",
    "TimeframeSpec",
    "bar_is_complete",
    "bar_storage_key",
    "get_timeframe_spec",
    "is_intraday_timeframe",
    "is_supported_timeframe",
    "parse_stored_timestamp",
]
