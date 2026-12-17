"""Tests for OHLCV normalization and validation."""

from datetime import date, datetime, timedelta, timezone

import pytest

from app.services.normalization import (
    BarNormalizationError,
    normalize_bars,
    normalize_bars_report,
)
from tests.support import make_bar


def test_normalize_sorts_and_deduplicates_keeping_last() -> None:
    first = make_bar(date(2024, 1, 3), close=103.0)
    duplicate = make_bar(date(2024, 1, 3), close=106.0, high=107.0)
    earliest = make_bar(date(2024, 1, 2))

    bars = normalize_bars([first, earliest, duplicate])

    assert [bar.bar_date for bar in bars] == [date(2024, 1, 2), date(2024, 1, 3)]
    assert bars[-1].close == 106.0


def test_normalize_rejects_empty_input() -> None:
    with pytest.raises(BarNormalizationError, match="no usable"):
        normalize_bars([])


@pytest.mark.parametrize(
    "bar",
    [
        make_bar(open=0.0, high=0.0),
        make_bar(close=-1.0),
        make_bar(volume=-1),
        make_bar(adj_close=0.0),
        make_bar(adj_close=float("nan")),
        make_bar(high=103.0, low=101.0, open=102.0, close=104.0),
        make_bar(high=110.0, low=99.0, close=98.0),
        make_bar(open=float("inf")),
    ],
)
def test_normalize_rejects_invalid_bars(bar: object) -> None:
    with pytest.raises(BarNormalizationError):
        normalize_bars([bar])  # type: ignore[list-item]


def test_normalize_orders_and_deduplicates_intraday_bars_by_provider_timestamp() -> None:
    new_york = timezone(timedelta(hours=-5))
    later = make_bar(
        date(2024, 1, 2),
        close=101.0,
        bar_timestamp=datetime(2024, 1, 2, 10, 30, tzinfo=new_york),
    )
    earlier = make_bar(
        date(2024, 1, 2),
        close=100.0,
        bar_timestamp=datetime(2024, 1, 2, 9, 30, tzinfo=new_york),
    )
    duplicate_later = make_bar(
        date(2024, 1, 2),
        close=105.0,
        high=106.0,
        bar_timestamp=datetime(2024, 1, 2, 10, 30, tzinfo=new_york),
    )

    bars = normalize_bars([later, earlier, duplicate_later])

    assert len(bars) == 2
    assert [bar.bar_timestamp for bar in bars] == [
        earlier.bar_timestamp,
        later.bar_timestamp,
    ]
    assert bars[1].close == 105.0


def test_normalize_rejects_naive_intraday_timestamp() -> None:
    naive = make_bar(
        date(2024, 1, 2),
        bar_timestamp=datetime(2024, 1, 2, 9, 30),
    )

    with pytest.raises(BarNormalizationError, match="timezone-aware"):
        normalize_bars([naive])


def test_normalize_rejects_intraday_timestamp_whose_date_does_not_match_bar_date() -> None:
    new_york = timezone(timedelta(hours=-5))
    bad = make_bar(
        date(2024, 1, 3),
        bar_timestamp=datetime(2024, 1, 2, 23, 30, tzinfo=new_york),
    )

    with pytest.raises(BarNormalizationError, match="date must match"):
        normalize_bars([bad])


def test_normalize_report_skips_bounded_malformed_bars() -> None:
    valid = make_bar(date(2024, 1, 2))
    malformed = make_bar(date(2024, 1, 3), high=90.0, low=100.0)

    with pytest.raises(BarNormalizationError):
        normalize_bars([valid, malformed])

    report = normalize_bars_report([valid, malformed], max_invalid=1)
    assert [bar.bar_date for bar in report.bars] == [date(2024, 1, 2)]
    assert len(report.skipped) == 1
    assert "2024-01-03" in report.skipped[0]

    with pytest.raises(BarNormalizationError):
        normalize_bars_report(
            [valid, malformed, make_bar(date(2024, 1, 4), high=90.0, low=100.0)],
            max_invalid=1,
        )
