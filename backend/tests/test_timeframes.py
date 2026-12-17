"""Tests for the central provider-native timeframe registry and bar helpers."""

from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from app.timeframes import (
    DAILY_CLOSE_GRACE,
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
    assert timedelta(minutes=30) == DAILY_CLOSE_GRACE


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
            exchange="NASDAQ",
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
            exchange="NASDAQ",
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
            exchange="NASDAQ",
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
            exchange="NASDAQ",
        )
        is True
    )
    # Stored ISO string form must be handled identically.
    assert (
        bar_is_complete(
            "30m",
            date(2024, 1, 2),
            final.isoformat(),
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 20, 59, 59, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is False
    )
    assert (
        bar_is_complete(
            "30m",
            date(2024, 1, 2),
            final.isoformat(),
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 21, 0, 0, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is True
    )


def test_last_session_90m_and_lse_hourly_bars_complete_at_session_close() -> None:
    # A 90m bar starting 15:30 EST would nominally end at 17:00, but the
    # session closes at 16:00 EST (21:00 UTC).
    final_90m = datetime(2024, 1, 2, 15, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert (
        bar_is_complete(
            "90m",
            date(2024, 1, 2),
            final_90m,
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 20, 59, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is False
    )
    assert (
        bar_is_complete(
            "90m",
            date(2024, 1, 2),
            final_90m,
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 21, 0, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is True
    )
    # A mid-session 90m bar still uses its full nominal duration.
    mid_90m = datetime(2024, 1, 2, 12, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert (
        bar_is_complete(
            "90m",
            date(2024, 1, 2),
            mid_90m,
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 18, 59, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is False
    )
    assert (
        bar_is_complete(
            "90m",
            date(2024, 1, 2),
            mid_90m,
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 19, 0, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is True
    )
    # LSE final hourly bar starts 16:00 UTC (GMT) and closes at 16:30 UTC.
    lse_final = datetime(2024, 1, 2, 16, 0, tzinfo=UTC)
    assert (
        bar_is_complete(
            "1h",
            date(2024, 1, 2),
            lse_final,
            timezone_name="Europe/London",
            now=datetime(2024, 1, 2, 16, 29, tzinfo=UTC),
            exchange="LSE",
        )
        is False
    )
    assert (
        bar_is_complete(
            "1h",
            date(2024, 1, 2),
            lse_final,
            timezone_name="Europe/London",
            now=datetime(2024, 1, 2, 16, 30, tzinfo=UTC),
            exchange="LSE",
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
            exchange="NASDAQ",
        )
        is False
    )
    # 02:00 UTC is still Jan 2 in New York, after the close + grace period.
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 3, 2, 0, tzinfo=UTC),
            exchange="NASDAQ",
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
            exchange="NASDAQ",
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
            exchange="NASDAQ",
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
            exchange="NASDAQ",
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
            exchange="NASDAQ",
        )
        is True
    )


def test_daily_completion_waits_for_session_close_plus_grace_period() -> None:
    # Normal US trading day Jan 2: pre-session, session, close and grace.
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 13, 0, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is False
    )
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 18, 0, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is False
    )
    # Immediately after the 16:00 EST close (21:00 UTC) still inside grace.
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 21, 0, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is False
    )
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 21, 29, 59, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is False
    )
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 21, 30, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is True
    )


def test_calendar_completion_at_session_close_of_last_trading_day() -> None:
    # Daily Jan 2 completes at the 16:00 EST close + 30m grace (21:30 UTC).
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 20, 59, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is False
    )
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 21, 30, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is True
    )
    # 1wk dated Friday Jan 5: existing completion at Friday close is preserved
    # (no daily grace applied to calendar timeframes).
    assert (
        bar_is_complete(
            "1wk",
            date(2024, 1, 5),
            "2024-01-05",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 5, 22, 0, tzinfo=UTC),
            exchange="NASDAQ",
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
            exchange="NASDAQ",
        )
        is True
    )
    # 1mo: a mid-month evening is still forming; the last day completes at
    # the close (Jan 31 16:00 EST == 21:00 UTC) as before.
    assert (
        bar_is_complete(
            "1mo",
            date(2024, 1, 1),
            "2024-01-01",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 15, 22, 0, tzinfo=UTC),
            exchange="NASDAQ",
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
            exchange="NASDAQ",
        )
        is False
    )
    assert (
        bar_is_complete(
            "1mo",
            date(2024, 1, 1),
            "2024-01-01",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 31, 21, 0, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is True
    )
    # 3mo preserved: Q1 ends Mar 31 16:00 EDT == 20:00 UTC.
    assert (
        bar_is_complete(
            "3mo",
            date(2024, 1, 1),
            "2024-01-01",
            timezone_name="America/New_York",
            now=datetime(2024, 3, 31, 19, 59, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is False
    )
    assert (
        bar_is_complete(
            "3mo",
            date(2024, 1, 1),
            "2024-01-01",
            timezone_name="America/New_York",
            now=datetime(2024, 3, 31, 20, 0, tzinfo=UTC),
            exchange="NASDAQ",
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
            now=datetime(2024, 1, 2, 21, 30),
            exchange="NASDAQ",
        )
        is True
    )


def test_daily_weekend_and_exchange_holidays_do_not_break_previous_session() -> None:
    # Friday Jan 12 2024 bar is complete after Friday close + grace and stays
    # complete through the weekend and the MLK holiday (Monday Jan 15).
    for now in (
        datetime(2024, 1, 12, 21, 30, tzinfo=UTC),
        datetime(2024, 1, 13, 12, 0, tzinfo=UTC),  # Saturday
        datetime(2024, 1, 14, 12, 0, tzinfo=UTC),  # Sunday
        datetime(2024, 1, 15, 12, 0, tzinfo=UTC),  # MLK holiday Monday
        datetime(2024, 1, 16, 13, 0, tzinfo=UTC),  # Tuesday pre-session
    ):
        assert (
            bar_is_complete(
                "1d",
                date(2024, 1, 12),
                "2024-01-12",
                timezone_name="America/New_York",
                now=now,
                exchange="NASDAQ",
            )
            is True
        )
    # A hypothetical bar dated on the holiday itself is not completed during
    # the holiday; there is no regular trading session that day.
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 15),
            "2024-01-15",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 15, 23, 0, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is False
    )
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 15),
            "2024-01-15",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 16, 13, 0, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is True
    )
    # Good Friday 2024-03-29 is a US holiday; Thursday's bar stays complete.
    assert (
        bar_is_complete(
            "1d",
            date(2024, 3, 28),
            "2024-03-28",
            timezone_name="America/New_York",
            now=datetime(2024, 3, 29, 22, 0, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is True
    )
    assert (
        bar_is_complete(
            "1d",
            date(2024, 3, 29),
            "2024-03-29",
            timezone_name="America/New_York",
            now=datetime(2024, 3, 29, 22, 0, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is False
    )
    # XETRA Christmas Eve and Boxing Day closures.
    assert (
        bar_is_complete(
            "1d",
            date(2024, 12, 23),
            "2024-12-23",
            timezone_name="Europe/Berlin",
            now=datetime(2024, 12, 24, 18, 0, tzinfo=UTC),
            exchange="XETRA",
        )
        is True
    )
    assert (
        bar_is_complete(
            "1d",
            date(2024, 12, 24),
            "2024-12-24",
            timezone_name="Europe/Berlin",
            now=datetime(2024, 12, 24, 18, 0, tzinfo=UTC),
            exchange="XETRA",
        )
        is False
    )


def test_daily_completion_uses_different_exchange_session_closes() -> None:
    # LSE closes 16:30 local (16:30 UTC in January) + 30m grace = 17:00 UTC.
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="Europe/London",
            now=datetime(2024, 1, 2, 16, 59, tzinfo=UTC),
            exchange="LSE",
        )
        is False
    )
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="Europe/London",
            now=datetime(2024, 1, 2, 17, 0, tzinfo=UTC),
            exchange="LSE",
        )
        is True
    )
    # XETRA closes 17:30 CET (16:30 UTC) + 30m grace = 17:00 UTC.
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="Europe/Berlin",
            now=datetime(2024, 1, 2, 16, 59, tzinfo=UTC),
            exchange="XETRA",
        )
        is False
    )
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="Europe/Berlin",
            now=datetime(2024, 1, 2, 17, 0, tzinfo=UTC),
            exchange="XETRA",
        )
        is True
    )
    # US exchanges close 16:00 local (21:00 UTC in January) + 30m = 21:30 UTC.
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 21, 29, tzinfo=UTC),
            exchange="NYSE Arca",
        )
        is False
    )
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 21, 30, tzinfo=UTC),
            exchange="NYSE Arca",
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


def test_unknown_exchange_uses_conservative_fallback_without_guessing_close() -> None:
    # Unknown exchange with a known timezone must not borrow the US close.
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 22, 0, tzinfo=UTC),
            exchange="Nowhere Exchange",
        )
        is False
    )
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 3, 5, 0, tzinfo=UTC),
            exchange="Nowhere Exchange",
        )
        is True
    )
    # A missing exchange must not infer the session from the timezone alone.
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 22, 0, tzinfo=UTC),
        )
        is False
    )
    assert (
        bar_is_complete(
            "1d",
            date(2024, 1, 2),
            "2024-01-02",
            timezone_name="America/New_York",
            now=datetime(2024, 1, 3, 5, 0, tzinfo=UTC),
        )
        is True
    )
    # Intraday keeps the plain nominal duration when the session is unknown.
    final = datetime(2024, 1, 2, 15, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert (
        bar_is_complete(
            "1h",
            date(2024, 1, 2),
            final,
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 21, 0, tzinfo=UTC),
            exchange="Nowhere Exchange",
        )
        is False
    )
    assert (
        bar_is_complete(
            "1h",
            date(2024, 1, 2),
            final,
            timezone_name="America/New_York",
            now=datetime(2024, 1, 2, 21, 30, tzinfo=UTC),
            exchange="Nowhere Exchange",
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
            exchange="NASDAQ",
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
            exchange="NASDAQ",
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
            exchange="NASDAQ",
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
            exchange="NASDAQ",
        )
        is True
    )
    # Spring forward on 2026-03-08: Monday Mar 9 daily bar completes at the
    # 16:00 EDT close + 30m grace = 20:30 UTC (not 21:30 UTC as in EST).
    assert (
        bar_is_complete(
            "1d",
            date(2026, 3, 9),
            "2026-03-09",
            timezone_name="America/New_York",
            now=datetime(2026, 3, 9, 20, 29, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is False
    )
    assert (
        bar_is_complete(
            "1d",
            date(2026, 3, 9),
            "2026-03-09",
            timezone_name="America/New_York",
            now=datetime(2026, 3, 9, 20, 30, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is True
    )
    # After fall back (Nov 2, EST) the daily bar completes at 21:30 UTC.
    assert (
        bar_is_complete(
            "1d",
            date(2026, 11, 2),
            "2026-11-02",
            timezone_name="America/New_York",
            now=datetime(2026, 11, 2, 21, 29, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is False
    )
    assert (
        bar_is_complete(
            "1d",
            date(2026, 11, 2),
            "2026-11-02",
            timezone_name="America/New_York",
            now=datetime(2026, 11, 2, 21, 30, tzinfo=UTC),
            exchange="NASDAQ",
        )
        is True
    )
    # London summer time (BST, UTC+1): 16:30 local close + 30m = 16:00 UTC.
    assert (
        bar_is_complete(
            "1d",
            date(2024, 7, 1),
            "2024-07-01",
            timezone_name="Europe/London",
            now=datetime(2024, 7, 1, 15, 59, tzinfo=UTC),
            exchange="LSE",
        )
        is False
    )
    assert (
        bar_is_complete(
            "1d",
            date(2024, 7, 1),
            "2024-07-01",
            timezone_name="Europe/London",
            now=datetime(2024, 7, 1, 16, 0, tzinfo=UTC),
            exchange="LSE",
        )
        is True
    )
    # Berlin summer time (CEST, UTC+2): 17:30 local close + 30m = 16:00 UTC.
    assert (
        bar_is_complete(
            "1d",
            date(2024, 7, 1),
            "2024-07-01",
            timezone_name="Europe/Berlin",
            now=datetime(2024, 7, 1, 15, 59, tzinfo=UTC),
            exchange="XETRA",
        )
        is False
    )
    assert (
        bar_is_complete(
            "1d",
            date(2024, 7, 1),
            "2024-07-01",
            timezone_name="Europe/Berlin",
            now=datetime(2024, 7, 1, 16, 0, tzinfo=UTC),
            exchange="XETRA",
        )
        is True
    )
