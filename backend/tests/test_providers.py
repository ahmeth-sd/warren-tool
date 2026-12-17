"""Tests for the yfinance provider adapter without real network calls."""

from datetime import date

import pandas as pd
import pytest

from app.providers.base import (
    EmptyProviderDataError,
    InvalidProviderDataError,
    ProviderUnavailableError,
    SymbolNotFoundError,
)
from app.providers.yahoo_finance import YahooFinanceProvider
from app.services.normalization import normalize_bars
from app.timeframes import SUPPORTED_TIMEFRAMES, TIMEFRAME_SPECS


class StubTicker:
    """Stand-in for yfinance.Ticker with a deterministic history frame."""

    def __init__(
        self,
        frame: pd.DataFrame,
        metadata: dict[str, object] | None = None,
        error: Exception | None = None,
        metadata_error: Exception | None = None,
        frames_by_interval: dict[str, pd.DataFrame] | None = None,
    ) -> None:
        self._frame = frame
        self._metadata = metadata or {}
        self._error = error
        self._metadata_error = metadata_error
        self._frames_by_interval = frames_by_interval or {}
        self.history_requests: list[dict[str, object]] = []

    @property
    def history_metadata(self) -> dict[str, object]:
        if self._metadata_error is not None:
            raise self._metadata_error
        return self._metadata

    def history(self, **kwargs: object) -> pd.DataFrame:
        self.history_requests.append(kwargs)
        if self._error is not None:
            raise self._error
        interval = str(kwargs.get("interval", ""))
        return self._frames_by_interval.get(interval, self._frame)


def _frame(dates: list[str], *, adj_close: bool = True) -> pd.DataFrame:
    columns: dict[str, list[object]] = {
        "Open": [100.0 for _ in dates],
        "High": [105.0 for _ in dates],
        "Low": [99.0 for _ in dates],
        "Close": [104.0 for _ in dates],
        "Volume": [1_000_000 for _ in dates],
    }
    if adj_close:
        columns["Adj Close"] = [103.5 for _ in dates]
    return pd.DataFrame(columns, index=pd.DatetimeIndex(dates))


def _patch_ticker(monkeypatch: pytest.MonkeyPatch, stub: StubTicker) -> None:
    monkeypatch.setattr("app.providers.yahoo_finance.yf.Ticker", lambda _symbol: stub)


def test_fetch_daily_bars_keeps_adjusted_close_separate(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = StubTicker(_frame(["2024-01-02", "2024-01-03"]))
    _patch_ticker(monkeypatch, stub)

    bars = YahooFinanceProvider().fetch_bars("AAPL", "1d")

    assert [bar.bar_date for bar in bars] == [date(2024, 1, 2), date(2024, 1, 3)]
    assert bars[0].open == 100.0
    assert bars[0].close == 104.0
    assert bars[0].adj_close == 103.5
    assert bars[0].volume == 1_000_000
    assert stub.history_requests[0]["auto_adjust"] is False
    assert stub.history_requests[0]["interval"] == "1d"
    assert stub.history_requests[0]["period"] == "5y"


def test_fetch_bars_uses_explicit_start_without_period(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = StubTicker(_frame(["2024-01-03"]))
    _patch_ticker(monkeypatch, stub)

    YahooFinanceProvider().fetch_bars("AAPL", "1d", start=date(2024, 1, 3))

    request = stub.history_requests[0]
    assert request["start"] == "2024-01-03"
    assert "period" not in request


def _daily_frame(rows: list[tuple[str, float, float, float, float, int]]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Open": [row[1] for row in rows],
            "High": [row[2] for row in rows],
            "Low": [row[3] for row in rows],
            "Close": [row[4] for row in rows],
            "Adj Close": [row[4] for row in rows],
            "Volume": [row[5] for row in rows],
        },
        index=pd.DatetimeIndex([row[0] for row in rows]),
    )


def test_monday_labelled_weekly_bar_uses_friday_and_preserves_yahoo_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    weekly = _daily_frame([("2024-01-01", 100.0, 110.0, 99.0, 109.0, 5_000)])
    daily = _daily_frame(
        [
            ("2024-01-01", 101.0, 103.0, 100.0, 102.0, 1_000),
            ("2024-01-02", 102.0, 104.0, 101.0, 103.0, 1_000),
            ("2024-01-03", 103.0, 105.0, 102.0, 104.0, 1_000),
            ("2024-01-04", 104.0, 106.0, 103.0, 105.0, 1_000),
            ("2024-01-05", 105.0, 107.0, 104.0, 106.0, 1_000),
        ]
    )
    stub = StubTicker(
        daily,
        frames_by_interval={"1wk": weekly, "1d": daily},
    )
    _patch_ticker(monkeypatch, stub)

    bars = YahooFinanceProvider().fetch_bars("AAPL", "1wk")

    assert len(bars) == 1
    assert bars[0].bar_date == date(2024, 1, 5)
    assert bars[0].open == 100.0
    assert bars[0].high == 110.0
    assert bars[0].low == 99.0
    assert bars[0].close == 109.0
    assert bars[0].adj_close == 109.0
    assert bars[0].volume == 5_000
    assert [request["interval"] for request in stub.history_requests] == ["1wk", "1d"]
    assert all(request["period"] == "10y" for request in stub.history_requests)


def test_weekly_bars_are_dated_on_last_trading_day_of_holiday_week(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Good Friday 2024-03-29 is a market holiday, so the week ends on Thursday.
    weekly = _daily_frame([("2024-03-25", 100.0, 107.0, 98.0, 102.0, 9_999)])
    daily = _daily_frame(
        [
            ("2024-03-25", 100.0, 103.0, 99.0, 101.0, 1_000),
            ("2024-03-26", 101.0, 106.0, 100.0, 105.0, 2_000),
            ("2024-03-27", 105.0, 107.0, 102.0, 103.0, 3_000),
            ("2024-03-28", 103.0, 104.0, 98.0, 102.0, 4_000),
        ]
    )
    stub = StubTicker(daily, frames_by_interval={"1wk": weekly, "1d": daily})
    _patch_ticker(monkeypatch, stub)

    bars = YahooFinanceProvider().fetch_bars("AAPL", "1wk")

    assert len(bars) == 1
    assert bars[0].bar_date == date(2024, 3, 28)
    assert bars[0].open == 100.0
    assert bars[0].high == 107.0
    assert bars[0].low == 98.0
    assert bars[0].close == 102.0
    assert bars[0].adj_close == 102.0
    assert bars[0].volume == 9_999


def test_weekly_fetch_extends_incremental_start_to_week_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stub = StubTicker(
        _frame(["2024-01-05"]),
        frames_by_interval={
            "1wk": _frame(["2024-01-01"]),
            "1d": _frame(["2024-01-05"]),
        },
    )
    _patch_ticker(monkeypatch, stub)

    YahooFinanceProvider().fetch_bars("AAPL", "1wk", start=date(2024, 1, 5))

    assert [request["interval"] for request in stub.history_requests] == ["1wk", "1d"]
    assert all(request["start"] == "2024-01-01" for request in stub.history_requests)
    assert all("period" not in request for request in stub.history_requests)


def test_weekly_bars_group_by_iso_week_across_year_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    weekly = _daily_frame(
        [
            ("2024-12-23", 90.0, 95.0, 89.0, 94.0, 111),
            ("2024-12-30", 100.0, 105.0, 99.0, 104.0, 222),
        ]
    )
    daily = _daily_frame(
        [
            ("2024-12-27", 100.0, 101.0, 99.0, 100.0, 1_000),
            ("2024-12-30", 101.0, 102.0, 100.0, 101.0, 2_000),
            ("2024-12-31", 101.0, 103.0, 100.0, 102.0, 3_000),
            ("2025-01-02", 102.0, 104.0, 101.0, 103.0, 4_000),
            ("2025-01-03", 103.0, 105.0, 102.0, 104.0, 5_000),
        ]
    )
    _patch_ticker(
        monkeypatch,
        StubTicker(daily, frames_by_interval={"1wk": weekly, "1d": daily}),
    )

    bars = YahooFinanceProvider().fetch_bars("AAPL", "1wk")

    assert [bar.bar_date for bar in bars] == [date(2024, 12, 27), date(2025, 1, 3)]
    assert bars[0].volume == 111
    assert bars[1].open == 100.0
    assert bars[1].close == 104.0
    assert bars[1].volume == 222


def test_duplicate_weekly_labels_in_same_week_collapse_after_normalization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    weekly = _daily_frame(
        [
            ("2024-01-01", 100.0, 110.0, 99.0, 108.0, 5_000),
            ("2024-01-02", 101.0, 111.0, 100.0, 109.0, 6_000),
        ]
    )
    daily = _daily_frame(
        [
            ("2024-01-01", 101.0, 103.0, 100.0, 102.0, 1_000),
            ("2024-01-05", 105.0, 107.0, 104.0, 106.0, 1_000),
        ]
    )
    _patch_ticker(
        monkeypatch,
        StubTicker(daily, frames_by_interval={"1wk": weekly, "1d": daily}),
    )

    raw_bars = YahooFinanceProvider().fetch_bars("AAPL", "1wk")
    bars = normalize_bars(raw_bars)

    assert [bar.bar_date for bar in raw_bars] == [date(2024, 1, 5), date(2024, 1, 5)]
    assert len(bars) == 1
    assert bars[0].close == 109.0
    assert bars[0].volume == 6_000


def test_weekly_bar_without_daily_coverage_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stub = StubTicker(
        _frame(["2024-01-08"]),
        frames_by_interval={
            "1wk": _frame(["2024-01-01"]),
            "1d": _frame(["2024-01-08"]),
        },
    )
    _patch_ticker(monkeypatch, stub)

    with pytest.raises(InvalidProviderDataError, match="does not cover"):
        YahooFinanceProvider().fetch_bars("AAPL", "1wk")


def test_missing_adj_close_becomes_none(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = StubTicker(_frame(["2024-01-02"], adj_close=False))
    _patch_ticker(monkeypatch, stub)

    bars = YahooFinanceProvider().fetch_bars("AAPL", "1d")

    assert bars[0].adj_close is None


def test_empty_provider_response_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_ticker(monkeypatch, StubTicker(pd.DataFrame()))

    with pytest.raises(EmptyProviderDataError):
        YahooFinanceProvider().fetch_bars("AAPL", "1d")


def test_missing_required_column_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    frame = _frame(["2024-01-02"]).drop(columns=["Volume"])
    _patch_ticker(monkeypatch, StubTicker(frame))

    with pytest.raises(InvalidProviderDataError, match="Volume"):
        YahooFinanceProvider().fetch_bars("AAPL", "1d")


def test_nan_price_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    frame = _frame(["2024-01-02"])
    frame.loc[pd.Timestamp("2024-01-02"), "Close"] = float("nan")
    _patch_ticker(monkeypatch, StubTicker(frame))

    with pytest.raises(InvalidProviderDataError, match="missing OHLCV"):
        YahooFinanceProvider().fetch_bars("AAPL", "1d")


def test_provider_exception_becomes_application_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_ticker(monkeypatch, StubTicker(_frame([]), error=RuntimeError("rate limited")))

    with pytest.raises(ProviderUnavailableError, match="rate limited"):
        YahooFinanceProvider().fetch_bars("AAPL", "1d")


def test_fetch_metadata_extracts_identity_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    metadata = {
        "currency": "USD",
        "exchangeName": "NMS",
        "fullExchangeName": "NasdaqGS",
        "exchangeTimezoneName": "America/New_York",
        "longName": "Apple Inc.",
        "regularMarketPrice": 190.5,
    }
    _patch_ticker(monkeypatch, StubTicker(_frame(["2024-01-02"]), metadata=metadata))

    result = YahooFinanceProvider().fetch_metadata("AAPL")

    assert result.currency == "USD"
    assert result.exchange == "NMS"
    assert result.exchange_name == "NasdaqGS"
    assert result.timezone == "America/New_York"
    assert result.name == "Apple Inc."
    assert result.last_price == 190.5


def test_unknown_symbol_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_ticker(monkeypatch, StubTicker(pd.DataFrame(), metadata={}))

    with pytest.raises(SymbolNotFoundError):
        YahooFinanceProvider().fetch_metadata("NOPE")


def test_unknown_symbol_with_broken_metadata_raises_symbol_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_ticker(
        monkeypatch,
        StubTicker(pd.DataFrame(), metadata_error=KeyError("tradingPeriods")),
    )

    with pytest.raises(SymbolNotFoundError):
        YahooFinanceProvider().fetch_metadata("NOPE")


@pytest.mark.parametrize("timeframe", SUPPORTED_TIMEFRAMES)
def test_supported_timeframes_request_the_same_provider_interval_without_resampling(
    monkeypatch: pytest.MonkeyPatch,
    timeframe: str,
) -> None:
    frame = _frame(["2024-01-02"])
    stub = StubTicker(frame, frames_by_interval={timeframe: frame, "1d": frame, "1wk": frame})
    _patch_ticker(monkeypatch, stub)

    YahooFinanceProvider().fetch_bars("AAPL", timeframe)  # type: ignore[arg-type]

    requested_intervals = [request["interval"] for request in stub.history_requests]
    if timeframe == "1wk":
        assert requested_intervals == ["1wk", "1d"]
    else:
        assert requested_intervals == [timeframe]
    spec = next(item for item in TIMEFRAME_SPECS if item.code == timeframe)
    assert all(request["period"] == spec.default_period for request in stub.history_requests)
    assert all("start" not in request for request in stub.history_requests)


def test_unsupported_4h_timeframe_is_rejected_before_calling_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stub = StubTicker(_frame(["2024-01-02"]))
    _patch_ticker(monkeypatch, stub)

    with pytest.raises(ValueError, match="Unsupported timeframe"):
        YahooFinanceProvider().fetch_bars("AAPL", "4h")  # type: ignore[arg-type]

    assert stub.history_requests == []


def test_intraday_fetch_preserves_provider_local_timestamps_and_same_day_bars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame = _frame(["2024-01-02 09:30", "2024-01-02 10:30", "2024-01-02 10:30"])
    frame.index = frame.index.tz_localize("America/New_York")
    frame.loc[pd.Timestamp("2024-01-02 10:30", tz="America/New_York"), "Close"] = 106.0
    stub = StubTicker(frame, frames_by_interval={"1h": frame})
    _patch_ticker(monkeypatch, stub)

    bars = YahooFinanceProvider().fetch_bars("AAPL", "1h")

    # Duplicate provider timestamp keeps the last row, and both same-day bars
    # remain distinct (no aggregation into a daily bar).
    assert len(bars) == 2
    assert bars[0].bar_date == date(2024, 1, 2)
    assert bars[1].bar_date == date(2024, 1, 2)
    assert bars[0].bar_timestamp is not None
    assert bars[0].bar_timestamp.isoformat() == "2024-01-02T09:30:00-05:00"
    assert bars[1].bar_timestamp is not None
    assert bars[1].bar_timestamp.isoformat() == "2024-01-02T10:30:00-05:00"
    assert bars[1].close == 106.0
    request = stub.history_requests[0]
    assert request["interval"] == "1h"
    assert request["period"] == "max"


def test_empty_incremental_intraday_start_falls_back_to_provider_period(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame = _frame(["2024-01-02 09:30"])
    frame.index = frame.index.tz_localize("America/New_York")

    class FallbackTicker(StubTicker):
        def history(self, **kwargs: object) -> pd.DataFrame:
            self.history_requests.append(kwargs)
            if "start" in kwargs:
                return pd.DataFrame()
            return frame

    stub = FallbackTicker(frame)
    _patch_ticker(monkeypatch, stub)

    bars = YahooFinanceProvider().fetch_bars("AAPL", "1h", start=date(2024, 1, 1))

    assert len(bars) == 1
    assert [request.get("interval") for request in stub.history_requests] == ["1h", "1h"]
    assert stub.history_requests[0]["start"] == "2024-01-01"
    assert "start" not in stub.history_requests[1]
    assert stub.history_requests[1]["period"] == "max"
