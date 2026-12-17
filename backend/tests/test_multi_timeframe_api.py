"""M6 API tests: timeframe availability, intraday chart and incomplete bars."""

from collections.abc import Generator
from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.time import utc_now_naive
from app.db.models import Instrument, OHLCVBar
from app.main import create_app
from app.services.analysis import TechnicalAnalysisService
from app.services.instruments import seed_initial_instruments
from tests.support import FakeProvider

NEW_YORK = timezone(timedelta(hours=-5))


@pytest.fixture()
def api_context(
    migrated_database: tuple[sessionmaker[Session], str],
) -> Generator[tuple[TestClient, sessionmaker[Session], dict[str, int]], None, None]:
    """Yield client + factory + symbol->id map over an isolated migrated DB."""
    factory, url = migrated_database
    with factory() as session:
        seed_initial_instruments(session)
        ids = {
            instrument.symbol: instrument.id
            for instrument in session.scalars(select(Instrument)).all()
        }

    settings = Settings(
        _env_file=None,
        app_env="test",
        log_level="INFO",
        database_url=url,
        gemini_api_key=None,
    )
    app = create_app(settings=settings, market_data_provider=FakeProvider(bars=[]))
    with TestClient(app) as client:
        yield client, factory, ids


def _insert_bar(
    session: Session,
    instrument_id: int,
    timeframe: str,
    bar_date_value: date,
    bar_timestamp: str,
    *,
    close: float = 100.0,
) -> None:
    session.add(
        OHLCVBar(
            instrument_id=instrument_id,
            timeframe=timeframe,
            bar_date=bar_date_value,
            bar_timestamp=bar_timestamp,
            open=close,
            high=close + 1.0,
            low=close - 1.0,
            close=close,
            adj_close=close,
            volume=1_000_000,
            source_provider="yfinance",
            fetched_at=utc_now_naive(),
        )
    )


def test_timeframes_endpoint_lists_only_stored_timeframes_with_metadata(
    api_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
) -> None:
    client, factory, ids = api_context
    aapl_id = ids["AAPL"]
    with factory() as session:
        for i in range(3):
            day = date(2024, 1, 1) + timedelta(days=i)
            _insert_bar(session, aapl_id, "1d", day, day.isoformat(), close=100.0 + i)
        start = datetime(2024, 1, 2, 9, 30, tzinfo=NEW_YORK)
        for i in range(2):
            ts = start + timedelta(hours=i)
            _insert_bar(session, aapl_id, "1h", ts.date(), ts.isoformat(), close=200.0 + i)
        session.commit()

    response = client.get(f"/api/instruments/{aapl_id}/timeframes")

    assert response.status_code == 200
    body = response.json()
    assert [item["timeframe"] for item in body] == ["1h", "1d"]

    hourly = body[0]
    assert hourly["label"] == "1 saat"
    assert hourly["is_intraday"] is True
    assert hourly["bar_count"] == 2
    assert hourly["first_bar_date"] == "2024-01-02"
    assert hourly["first_bar_timestamp"] == "2024-01-02T09:30:00-05:00"
    assert hourly["as_of_bar_timestamp"] == "2024-01-02T10:30:00-05:00"
    assert hourly["last_bar_complete"] is True
    assert hourly["incomplete_bar_count"] == 0
    assert hourly["timezone"] == "America/New_York"
    assert "Intraday" in hourly["data_delay_note"]

    daily = body[1]
    assert daily["label"] == "Günlük"
    assert daily["is_intraday"] is False
    assert daily["bar_count"] == 3
    assert daily["first_bar_timestamp"] is None
    assert daily["as_of_bar_date"] == "2024-01-03"


def test_timeframes_endpoint_empty_and_unknown_instrument(
    api_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, ids = api_context

    empty = client.get(f"/api/instruments/{ids['SMH']}/timeframes")
    assert empty.status_code == 200
    assert empty.json() == []

    missing = client.get("/api/instruments/99999/timeframes")
    assert missing.status_code == 404


def test_intraday_chart_preserves_provider_timestamps_and_uses_own_bars(
    api_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
) -> None:
    client, factory, ids = api_context
    aapl_id = ids["AAPL"]
    with factory() as session:
        start = datetime(2024, 1, 2, 9, 30, tzinfo=NEW_YORK)
        for i in range(250):
            ts = start + timedelta(hours=i)
            _insert_bar(session, aapl_id, "1h", ts.date(), ts.isoformat(), close=100.0 + i)
        # Daily bars with clearly different closes must not affect the 1h chart.
        for i in range(3):
            day = date(2024, 1, 1) + timedelta(days=i)
            _insert_bar(session, aapl_id, "1d", day, day.isoformat(), close=900.0 + i)
        session.commit()

    body = client.get(f"/api/instruments/{aapl_id}/chart-data?timeframe=1h&limit=5").json()

    assert body["timeframe"] == "1h"
    assert body["is_intraday"] is True
    assert body["timezone"] == "America/New_York"
    assert body["bar_count"] == 5
    assert body["history_bar_count"] == 250
    assert body["last_close"] == 349.0
    assert body["first_bar_timestamp"] == "2024-01-12T14:30:00-05:00"
    assert body["as_of_bar_timestamp"] == "2024-01-12T18:30:00-05:00"
    assert body["last_bar_complete"] is True
    assert body["incomplete_bar_count"] == 0
    assert body["bar_scope"] == "all_stored_bars"
    assert body["bars"][0]["bar_timestamp"] == "2024-01-12T14:30:00-05:00"
    assert body["bars"][0]["is_complete"] is True
    assert body["bars"][0]["close"] == 345.0
    # Warm-up uses the selected timeframe's own bars, so SMA-20 exists after
    # 250 hourly bars even though only 5 bars are returned.
    assert body["series"]["sma_20"][0] is not None
    assert body["data_sufficiency"] == "sufficient"


def test_chart_includes_incomplete_last_bar_but_daily_snapshot_excludes_it(
    api_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
) -> None:
    _, factory, ids = api_context
    aapl_id = ids["AAPL"]
    fixed_now = datetime(2024, 1, 3, 15, 0, tzinfo=UTC)
    service = TechnicalAnalysisService(now=lambda: fixed_now.replace(tzinfo=None))

    with factory() as session:
        # 216 complete daily bars ending Jan 2, plus an in-progress Jan 3 bar
        # with a sentinel close that must not enter the daily snapshot.
        for i in range(216):
            day = date(2023, 6, 1) + timedelta(days=i)
            _insert_bar(session, aapl_id, "1d", day, day.isoformat(), close=100.0)
        _insert_bar(
            session,
            aapl_id,
            "1d",
            date(2024, 1, 3),
            "2024-01-03",
            close=999.0,
        )
        session.commit()

    with factory() as session:
        snapshot = service.snapshot_for_instrument(session, aapl_id)
        chart = service.chart_data_for_instrument(session, aapl_id, "1d", limit=500)

    assert snapshot.bar_count == 216
    assert snapshot.as_of_bar_date == date(2024, 1, 2)
    assert snapshot.last_close == 100.0
    assert snapshot.bar_scope == "complete_bars_only"
    assert snapshot.excluded_incomplete_bars == 1
    assert snapshot.last_bar_complete is False
    assert "incomplete_last_bar_excluded" in snapshot.warnings

    # Chart scope deliberately differs: all stored bars are shown and flagged.
    assert chart.history_bar_count == 217
    assert chart.bars[-1].close == 999.0
    assert chart.bars[-1].is_complete is False
    assert chart.last_bar_complete is False
    assert chart.incomplete_bar_count == 1
    assert "incomplete_last_bar" in chart.warnings


def test_intraday_incomplete_last_bar_is_flagged_in_chart_and_timeframes(
    api_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
) -> None:
    _, factory, ids = api_context
    aapl_id = ids["AAPL"]
    # 15:00 UTC == 10:00 New York: the 09:30-10:30 hourly bar is still forming.
    fixed_now = datetime(2024, 1, 3, 15, 0)
    service = TechnicalAnalysisService(now=lambda: fixed_now)

    with factory() as session:
        start = datetime(2024, 1, 2, 9, 30, tzinfo=NEW_YORK)
        for i in range(25):
            ts = start + timedelta(hours=i)
            _insert_bar(session, aapl_id, "1h", ts.date(), ts.isoformat(), close=100.0 + i)
        session.commit()

    with factory() as session:
        chart = service.chart_data_for_instrument(session, aapl_id, "1h", limit=500)
        available = service.available_timeframes_for_instrument(session, aapl_id)

    assert chart.last_bar_complete is False
    assert chart.incomplete_bar_count == 1
    assert chart.bars[-1].is_complete is False
    assert available[0].timeframe == "1h"
    assert available[0].last_bar_complete is False
    assert available[0].incomplete_bar_count == 1


def test_analysis_uses_exchange_local_today_for_daily_completeness(
    api_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
) -> None:
    _, factory, ids = api_context
    aapl_id = ids["AAPL"]
    # 2024-01-02 15:00 UTC == 10:00 New York: Jan 2 is still the
    # exchange-local day and its daily bar is still forming (pre-close).
    fixed_now = datetime(2024, 1, 2, 15, 0)
    service = TechnicalAnalysisService(now=lambda: fixed_now)

    with factory() as session:
        for i in range(210):
            day = date(2023, 6, 1) + timedelta(days=i)
            _insert_bar(session, aapl_id, "1d", day, day.isoformat(), close=100.0)
        _insert_bar(session, aapl_id, "1d", date(2024, 1, 2), "2024-01-02", close=555.0)
        session.commit()

    with factory() as session:
        snapshot = service.snapshot_for_instrument(session, aapl_id)

    assert snapshot.excluded_incomplete_bars == 1
    assert snapshot.last_close == 100.0
    assert snapshot.as_of_bar_date == date(2023, 12, 27)


def test_bars_route_returns_bar_timestamp_for_intraday_rows(
    api_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
) -> None:
    client, factory, ids = api_context
    aapl_id = ids["AAPL"]
    with factory() as session:
        ts = datetime(2024, 1, 2, 9, 30, tzinfo=NEW_YORK)
        _insert_bar(session, aapl_id, "1h", ts.date(), ts.isoformat(), close=100.0)
        session.commit()

    body = client.get(f"/api/instruments/{aapl_id}/bars?timeframe=1h").json()

    assert body["bars"][0]["bar_timestamp"] == "2024-01-02T09:30:00-05:00"
    assert body["bars"][0]["bar_date"] == "2024-01-02"
