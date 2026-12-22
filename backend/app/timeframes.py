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
from functools import lru_cache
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

# End-of-day updates can lag the closing bell slightly.  The daily bar is
# treated as complete only after the regular session close plus this grace
# period, which is still far shorter than waiting for the next calendar day.
DAILY_CLOSE_GRACE = timedelta(minutes=30)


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


class _HolidayKind:
    """Holiday rule identifiers for the supported exchanges."""

    US = "us"
    UK = "uk"
    DE = "de"


@dataclass(frozen=True, slots=True)
class ExchangeSession:
    """Regular trading session and holiday rules for one exchange family."""

    name: str
    timezone_name: str
    open_time: time
    close_time: time
    holiday_kind: str

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.timezone_name)

    def is_trading_day(self, day: date) -> bool:
        if day.weekday() >= 5:
            return False
        return day not in _holidays(self.holiday_kind, day.year)

    def open_utc(self, day: date) -> datetime:
        return datetime.combine(day, self.open_time, tzinfo=self.zone).astimezone(UTC)

    def close_utc(self, day: date) -> datetime:
        return datetime.combine(day, self.close_time, tzinfo=self.zone).astimezone(UTC)

    def is_open(self, now: datetime) -> bool:
        """Return whether ``now`` falls inside a regular trading session."""
        local_now = _to_utc(now).astimezone(self.zone)
        if not self.is_trading_day(local_now.date()):
            return False
        return self.open_time <= local_now.time() < self.close_time


_US_SESSION = ExchangeSession(
    "US equities", "America/New_York", time(9, 30), time(16, 0), _HolidayKind.US
)
_LSE_SESSION = ExchangeSession("LSE", "Europe/London", time(8, 0), time(16, 30), _HolidayKind.UK)
_XETRA_SESSION = ExchangeSession(
    "XETRA", "Europe/Berlin", time(9, 0), time(17, 30), _HolidayKind.DE
)


def _normalize_exchange(value: str) -> str:
    return "".join(character for character in value.upper() if character.isalnum())


_SESSION_BY_EXCHANGE: dict[str, ExchangeSession] = {
    _normalize_exchange(key): _US_SESSION
    for key in (
        "NASDAQ",
        "NMS",
        "NGM",
        "NCM",
        "NASDAQGS",
        "NASDAQGM",
        "NASDAQCM",
        "NYSE",
        "NYQ",
        "NYB",
        "NYSEARCA",
        "PCX",
        "ARCA",
    )
}
_SESSION_BY_EXCHANGE.update(
    {_normalize_exchange(key): _LSE_SESSION for key in ("LSE", "LONDON", "LONDONSTOCKEXCHANGE")}
)
_SESSION_BY_EXCHANGE.update(
    {_normalize_exchange(key): _XETRA_SESSION for key in ("XETRA", "XETR", "GER", "DEUTSCHEBOERSE")}
)


def resolve_exchange_session(exchange: str | None) -> ExchangeSession | None:
    """Resolve the regular session calendar for an instrument.

    Only a known exchange identifies an exchange session.  A timezone alone
    cannot distinguish exchanges with different session hours or holiday
    calendars, so a missing/unknown exchange returns ``None`` and callers fall
    back to the conservative calendar-rollover rules.
    """
    if not exchange:
        return None
    return _SESSION_BY_EXCHANGE.get(_normalize_exchange(exchange))


def _easter_sunday(year: int) -> date:
    """Return Gregorian Easter Sunday (Anonymous Gregorian algorithm)."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    month = (h + el - 7 * m + 114) // 31
    day = ((h + el - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    last_day = date(year, month, monthrange(year, month)[1])
    offset = (last_day.weekday() - weekday) % 7
    return last_day - timedelta(days=offset)


def _observed_us(day: date) -> date:
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


def _next_free_weekday(day: date, used: set[date]) -> date:
    candidate = day
    while candidate.weekday() >= 5 or candidate in used:
        candidate += timedelta(days=1)
    return candidate


def _nominal_holidays(kind: str, year: int) -> set[date]:
    easter = _easter_sunday(year)
    if kind == _HolidayKind.US:
        dates = {
            _observed_us(date(year, 1, 1)),
            _nth_weekday(year, 1, 0, 3),  # MLK Day
            _nth_weekday(year, 2, 0, 3),  # Presidents' Day
            easter - timedelta(days=2),  # Good Friday
            _last_weekday(year, 5, 0),  # Memorial Day
            _observed_us(date(year, 7, 4)),
            _nth_weekday(year, 9, 0, 1),  # Labor Day
            _nth_weekday(year, 11, 3, 4),  # Thanksgiving
            _observed_us(date(year, 12, 25)),
        }
        if year >= 2022:
            dates.add(_observed_us(date(year, 6, 19)))  # Juneteenth
        return dates
    if kind == _HolidayKind.UK:
        used: set[date] = set()
        new_year = _next_free_weekday(date(year, 1, 1), used)
        used.add(new_year)
        christmas = _next_free_weekday(date(year, 12, 25), used)
        used.add(christmas)
        boxing_day = _next_free_weekday(date(year, 12, 26), used)
        return {
            new_year,
            easter - timedelta(days=2),
            easter + timedelta(days=1),
            _nth_weekday(year, 5, 0, 1),  # Early May bank holiday
            _last_weekday(year, 5, 0),  # Spring bank holiday
            _last_weekday(year, 8, 0),  # Summer bank holiday
            christmas,
            boxing_day,
        }
    if kind == _HolidayKind.DE:
        return {
            date(year, 1, 1),
            easter - timedelta(days=2),
            easter + timedelta(days=1),
            date(year, 5, 1),
            date(year, 12, 24),
            date(year, 12, 25),
            date(year, 12, 26),
            date(year, 12, 31),
        }
    raise ValueError(f"Unknown holiday kind {kind!r}")


@lru_cache(maxsize=64)
def _holidays(kind: str, year: int) -> frozenset[date]:
    # Include adjacent nominal years so observed dates that cross a year
    # boundary (for example New Year's Day observed on Dec 31) resolve too.
    resolved: set[date] = set()
    for nominal_year in (year - 1, year, year + 1):
        resolved.update(day for day in _nominal_holidays(kind, nominal_year) if day.year == year)
    return frozenset(resolved)


def bar_is_complete(
    timeframe: str,
    bar_date: date,
    bar_timestamp: datetime | str | None,
    *,
    timezone_name: str | None,
    now: datetime,
    exchange: str | None = None,
) -> bool:
    """Determine whether a stored provider bar is complete at ``now``.

    A naive ``now`` is interpreted as UTC (the production clock is
    ``utc_now_naive``); an aware ``now`` is converted to UTC.

    Intraday completeness compares the provider-native bar start timestamp
    (with its original offset) plus the timeframe duration against the current
    UTC instant, capped at the exchange session close for known exchanges so
    the final partial bar of a session completes at the close.  Unknown
    exchanges keep the plain duration rule.

    Daily (``1d``) bars complete at their exchange's regular session close plus
    ``DAILY_CLOSE_GRACE`` on trading days; weekends and exchange holidays are
    not treated as trading days, and the previous trading day's bar stays
    complete across them.  Weekly/monthly/quarterly calendar completion keeps
    its existing close-of-period behavior, and unknown exchanges/timezones
    fall back to the conservative exchange-local calendar rollover.
    """
    spec = get_timeframe_spec(timeframe)
    session = resolve_exchange_session(exchange)
    zone = session.zone if session is not None else _resolve_zone(timezone_name)
    now_utc = _to_utc(now)
    close_time = session.close_time if session is not None else None
    local_now = now_utc.astimezone(zone)
    local_today = local_now.date()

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
        if session is not None:
            local_start_date = start_utc.astimezone(session.zone).date()
            if session.is_trading_day(local_start_date):
                session_close = session.close_utc(local_start_date)
                if start_utc < session_close < bar_end:
                    bar_end = session_close
        return now_utc >= bar_end

    if spec.code == "1d":
        if session is None:
            return bar_date < local_today
        if not session.is_trading_day(bar_date):
            return bar_date < local_today
        return now_utc >= session.close_utc(bar_date) + DAILY_CLOSE_GRACE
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
    "DAILY_CLOSE_GRACE",
    "INTRADAY_TIMEFRAMES",
    "SUPPORTED_TIMEFRAMES",
    "TIMEFRAME_BY_CODE",
    "TIMEFRAME_CHECK_SQL",
    "TIMEFRAME_SPECS",
    "ExchangeSession",
    "Timeframe",
    "TimeframeSpec",
    "bar_is_complete",
    "bar_storage_key",
    "get_timeframe_spec",
    "is_intraday_timeframe",
    "is_supported_timeframe",
    "parse_stored_timestamp",
    "resolve_exchange_session",
]
