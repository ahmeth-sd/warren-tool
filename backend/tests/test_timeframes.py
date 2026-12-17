"""Tests for the central provider-native timeframe registry and bar helpers."""

from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from app.timeframes import (
    INTRADAY_TIMEFRAMES,
    SUPPORTED_TIMEFRAMES,
    TIMEFRAME_SPECS,
    bar_is_complete,
    bar_storage_key,
    get_timeframe_spec,
    is_intraday_timeframe,
    is_supported_timeframe,
    parse_stored_timestamp,
)


def test_registry_contains_exactly_provider_native_intervals_and_no_4h() -> None:
    assert SUPPORTED_TIMEFRAMES == (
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
    )
    assert "4h" not in SUPPORTED_TIMEFRAMES
    assert is_supported_timeframe("1h") is True
    assert is_supported_timeframe("4h") is False
    with pytest.raises(ValueError, match="Unsupported timeframe"):
        get_timeframe_spec("4h")


def test_every_timeframe_maps_directly_to_same_provider_interval() -> None:
    for spec in TIMEFRAME_SPECS:
        assert spec.provider_interval == spec.code
        assert spec.label


def test_intraday_registry_and_legacy_default_periods_are_preserved() -> None:
    assert {"1m", "2m", "5m", "15m", "30m", "1h", "90m"} == INTRADAY_TIMEFRAMES
    assert is_intraday_timeframe("1h") is True
    assert is_intraday_timeframe("1d") is False
    assert get_timeframe_spec("1d").default_period == "5y"
    assert get_timeframe_spec("1wk").default_period == "10y"
    assert get_timeframe_spec("1h").default_period == "max"
    assert "Intraday" in (get_timeframe_spec("1h").data_delay_note or "")
    assert "End-of-day" in (get_timeframe_spec("1d").data_delay_note or "")


def test_storage_key_preserves_provider_offset_and_legacy_date_keys() -> None:
    calendar_key = bar_storage_key(date(2024, 1, 2), None)
    assert calendar_key == "2024-01-02"
    assert parse_stored_timestamp(calendar_key) is None

    new_york = timezone(timedelta(hours=-5))
    timestamp = datetime(2024, 1, 2, 9, 30, tzinfo=new_york)
    key = bar_storage_key(date(2024, 1, 2), timestamp)
    assert key == "2024-01-02T09:30:00-05:00"
    parsed = parse_stored_timestamp(key)
    assert parsed == timestamp
    assert parsed is not None
    assert parsed.utcoffset() == timedelta(hours=-5)


def test_intraday_bar_completion_uses_provider_timestamp_plus_duration() -> None:
    # Morning bar: 09:30 at -05:00 (14:30 UTC) completes one hour later.
    morning = datetime(2024, 1, 2, 9, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert (
        bar_is_complete(
            "1h",
            date(2024, 1, 2),
            morning,
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 15, 29, tzinfo=UTC),
        )
        is False
    )
    assert (
        bar_is_complete(
            "1h",
            date(2024, 1, 2),
            morning,
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 15, 30, tzinfo=UTC),
        )
        is True
    )
    # Final session bar: Yahoo's 15:30 at -05:00 ``1h`` bar covers
    # 15:30-16:00, so it completes at the 16:00 EST close (21:00 UTC),
    # not one full hour after its start (21:30 UTC).
    final = datetime(2024, 1, 2, 15, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert (
        bar_is_complete(
            "1h",
            date(2024, 1, 2),
            final,
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 20, 59, tzinfo=UTC),
        )
        is False
    )
    assert (
        bar_is_complete(
            "1h",
            date(2024, 1, 2),
            final,
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 21, 0, tzinfo=UTC),
        )
        is True
    )
    start = final
    # Stored ISO string form must be handled identically.
    assert (
        bar_is_complete(
            "30m",
            date(2024, 1, 2),
            start.isoformat(),
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 20, 59, 59, tzinfo=UTC),
        )
        is False
    )
    assert (
        bar_is_complete(
            "30m",
            date(2024, 1, 2),
            start.isoformat(),
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 21, 0, 0, tzinfo=UTC),
        )
        is True
    )


def test_calendar_completion_uses_exchange_local_calendar_periods() -> None:
    # Jan 2 at 10:00 New York is still forming (before the 16:00 close).
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 15, 0, tzinfo=UTC),
        )
        is False
    )
    # 02:00 UTC is still Jan 2 in New York (21:00 EST), but after the close
    # the Jan 2 daily bar is complete the same evening.
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 3, 2, 0, tzinfo=UTC),
        )
        is True
    )
    # 05:30 UTC is Jan 3 in New York: Jan 2 is complete, Jan 3 is in progress.
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 3, 5, 30, tzinfo=UTC),
        )
        is True
    )
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 3),
            "2024-01-03",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 3, 5, 30, tzinfo=UTC),
        )
        is False
    )
    # Weekly bar dated Friday is still incomplete during that same ISO week.
    assert (
        bar_is_complete(
            "1wk",
            date(2024, 1, 5),
            "2024-01-05",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 5, 15, 0, tzinfo=UTC),
        )
        is False
    )
    assert (
        bar_is_complete(
            "1wk",
            date(2024, 1, 5),
            "2024-01-05",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 8, 14, 0, tzinfo=UTC),
        )
        is True
    )


def test_calendar_completion_at_session_close_of_last_trading_day() -> None:
    # 1d: forming at 15:59 EST, complete at the 16:00 EST close (21:00 UTC).
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 20, 59, tzinfo=UTC),
        )
        is False
    )
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 21, 0, tzinfo=UTC),
        )
        is True
    )
    # 1wk dated Friday Jan 5: complete Friday after the close and on
    # Saturday, without waiting for the next ISO week.
    assert (
        bar_is_complete(
            "1wk",
            date(2024, 1, 5),
            "2024-01-05",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 5, 22, 0, tzinfo=UTC),
        )
        is True
    )
    assert (
        bar_is_complete(
            "1wk",
            date(2024, 1, 5),
            "2024-01-05",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 6, 15, 0, tzinfo=UTC),
        )
        is True
    )
    # 1mo: a mid-month evening is still forming; the last day completes at
    # the close (Jan 31 17:00 EST == 22:00 UTC).
    assert (
        bar_is_complete(
            "1mo",
            date(2024, 1, 1),
            "2024-01-01",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 15, 22, 0, tzinfo=UTC),
        )
        is False
    )
    assert (
        bar_is_complete(
            "1mo",
            date(2024, 1, 1),
            "2024-01-01",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 31, 15, 0, tzinfo=UTC),
        )
        is False
    )
    assert (
        bar_is_complete(
            "1mo",
            date(2024, 1, 1),
            "2024-01-01",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 31, 22, 0, tzinfo=UTC),
        )
        is True
    )
    # Naive ``now`` is interpreted as UTC (the production clock contract).
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 21, 0),
        )
        is True
    )


def test_calendar_completion_falls_back_conservatively_for_unknown_zone() -> None:
    # No known session close: today's daily bar completes only at rollover.
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="Nowhere/Special",
            now=datetime(2024, 1, 2, 21, 0, tzinfo=UTC),
        )
        is False
    )
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="Nowhere/Special",
            now=datetime(2024, 1, 3, 0, 0, tzinfo=UTC),
        )
        is True
    )


def test_completion_across_dst_transitions() -> None:
    # Fall back on 2026-11-01: Friday Oct 30 bars carry -04:00 (EDT) and the
    # final 1h bar completes at the 16:00 EDT close (20:00 UTC).
    friday_final = datetime(2026, 10, 30, 15, 30, tzinfo=timezone(timedelta(hours=-4)))
    assert (
        bar_is_complete(
            "1h",
            date(2026, 10, 30),
            friday_final,
            timezone_name="America/New_York",
            now=datetime(2026, 10, 30, 19, 59, tzinfo=UTC),
        )
        is False
    )
    assert (
        bar_is_complete(
            "1h",
            date(2026, 10, 30),
            friday_final,
            timezone_name="America/New_York",
            now=datetime(2026, 10, 30, 20, 0, tzinfo=UTC),
        )
        is True
    )
    # Monday Nov 2 bars carry -05:00 (EST); the 09:30 bar ends 15:30 UTC.
    monday_open = datetime(2026, 11, 2, 9, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert (
        bar_is_complete(
            "1h",
            date(2026, 11, 2),
            monday_open,
            timezone_name="America/New_York",
            now=datetime(2026, 11, 2, 15, 29, tzinfo=UTC),
        )
        is False
    )
    assert (
        bar_is_complete(
            "1h",
            date(2026, 11, 2),
            monday_open,
            timezone_name="America/New_York",
            now=datetime(2026, 11, 2, 15, 30, tzinfo=UTC),
        )
        is True
    )
    # Spring forward on 2026-03-08: Monday Mar 9 daily bar completes at the
    # 16:00 EDT close, i.e. 20:00 UTC (not 21:00 UTC as in EST).
    assert (
        bar_is_complete(
            "1d",
            date(2026, 3, 9),
            "2026-03-09",
            timezone_name="America/New_York",
            now=datetime(2026, 3, 9, 19, 59, tzinfo=UTC),
        )
        is False
    )
    assert (
        bar_is_complete(
            "1d",
            date(2026, 3, 9),
            "2026-03-09",
            timezone_name="America/New_York",
            now=datetime(2026, 3, 9, 20, 0, tzinfo=UTC),
        )
        is True
    )
