"""Tests for the M7 dashboard bulk endpoint, dashboard service, and bulk sync."""

from collections.abc import Generator
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session, sessionmaker

from app.api.schemas.dashboard import BulkSyncRequest
from app.core.config import Settings
from app.core.time import utc_now_naive
from app.db.models import (
    AIReport,
    Instrument,
    InstrumentProviderMapping,
    OHLCVBar,
    WatchlistItem,
)
from app.main import create_app
from app.services.dashboard import build_dashboard, classify_trend
from app.services.instruments import seed_initial_instruments
from tests.support import FakeProvider, make_bar

FIXED_NOW = datetime(2026, 6, 4, 14, 0, 0)


@pytest.fixture()
def dashboard_context(
    migrated_database: tuple[sessionmaker[Session], str],
) -> Generator[tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]], None, None]:
    """Yield an isolated API client, provider, session factory, and symbol->id map."""
    factory, url = migrated_database
    with factory() as session:
        seed_initial_instruments(session)
        ids = {
            instrument.symbol: instrument.id
            for instrument in session.scalars(select(Instrument)).all()
        }

    provider = FakeProvider(bars=[])
    settings = Settings(
        _env_file=None,
        app_env="test",
        log_level="INFO",
        database_url=url,
        gemini_api_key=None,
    )
    app = create_app(settings=settings, market_data_provider=provider)
    with TestClient(app) as client:
        yield client, provider, factory, ids


def verify_mapping(factory: sessionmaker[Session], symbol: str) -> None:
    with factory() as session:
        instrument = session.scalar(select(Instrument).where(Instrument.symbol == symbol))
        assert instrument is not None
        mapping = session.scalar(
            select(InstrumentProviderMapping).where(
                InstrumentProviderMapping.instrument_id == instrument.id
            )
        )
        assert mapping is not None
        mapping.is_verified = True
        mapping.verified_at = utc_now_naive()
        session.commit()


def add_watchlist(factory: sessionmaker[Session], instrument_ids: list[int]) -> None:
    with factory() as session:
        for order, instrument_id in enumerate(instrument_ids):
            session.add(WatchlistItem(instrument_id=instrument_id, sort_order=order))
        session.commit()


def insert_bars(
    factory: sessionmaker[Session],
    instrument_id: int,
    *,
    count: int,
    timeframe: str = "1d",
    end_date: date = date(2026, 6, 3),
    start_close: float = 100.0,
    daily_change: float = 0.5,
) -> None:
    """Insert ascending bars ending at ``end_date`` with a deterministic trend."""
    with factory() as session:
        step = timedelta(days=1 if timeframe == "1d" else 7)
        first_date = end_date - step * (count - 1)
        for index in range(count):
            bar_date = first_date + step * index
            close = start_close + daily_change * index
            session.add(
                OHLCVBar(
                    instrument_id=instrument_id,
                    timeframe=timeframe,
                    bar_date=bar_date,
                    bar_timestamp=bar_date.isoformat(),
                    open=close - 0.25,
                    high=close + 1.0,
                    low=close - 1.0,
                    close=close,
                    adj_close=close,
                    volume=1_000_000,
                    source_provider="yfinance",
                    fetched_at=FIXED_NOW,
                )
            )
        session.commit()


def add_report(
    factory: sessionmaker[Session],
    instrument_id: int,
    *,
    headline: str,
    schema_version: str = "2.0.0",
    created_at: datetime,
) -> int:
    with factory() as session:
        report = AIReport(
            instrument_id=instrument_id,
            timeframe="1d",
            as_of_bar_date=created_at.date(),
            currency="USD",
            data_source="yfinance",
            data_delay_note=None,
            provider_name="gemini",
            model_name="test-model",
            prompt_version="test",
            input_snapshot_json={},
            report_json={"schema_version": schema_version, "headline": headline},
            report_markdown=f"# {headline}",
            created_at=created_at,
        )
        session.add(report)
        session.commit()
        return report.id


# --- Read-only dashboard endpoint -----------------------------------------


def test_dashboard_empty_watchlist(dashboard_context) -> None:
    client, provider, _factory, _ids = dashboard_context

    response = client.get("/api/dashboard")

    assert response.status_code == 200
    body = response.json()
    assert body["instruments"] == []
    assert body["summary"]["total_instruments"] == 0
    assert body["summary"]["daily_positive"] == 0
    assert body["summary"]["stale_or_missing_count"] == 0
    assert body["summary"]["latest_ai_report"] is None
    assert body["generated_at"]
    assert provider.bar_requests == []


def test_dashboard_returns_watchlist_identity_and_missing_status(dashboard_context) -> None:
    client, provider, factory, ids = dashboard_context
    add_watchlist(factory, [ids["AAPL"], ids["MSFT"]])

    response = client.get("/api/dashboard")

    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["total_instruments"] == 2
    assert body["summary"]["stale_or_missing_count"] == 2
    assert [item["symbol"] for item in body["instruments"]] == ["AAPL", "MSFT"]
    first = body["instruments"][0]
    assert first["instrument_id"] == ids["AAPL"]
    assert first["name"] == "Apple Inc."
    assert first["currency"] == "USD"
    assert first["last_close"] is None
    assert first["daily_trend"] == "insufficient_data"
    assert first["daily_data_status"] == "missing"
    assert first["weekly_data_status"] == "missing"
    assert [state["timeframe"] for state in first["sync_states"]] == ["1d", "1wk"]
    assert first["latest_ai_report"] is None
    # Dashboard read must never trigger a provider call.
    assert provider.bar_requests == []


def test_dashboard_includes_latest_ai_report_metadata(dashboard_context) -> None:
    client, _provider, factory, ids = dashboard_context
    add_watchlist(factory, [ids["AAPL"], ids["MSFT"]])
    older = add_report(
        factory,
        ids["AAPL"],
        headline="AAPL eski rapor",
        schema_version="1.0.0",
        created_at=datetime(2026, 6, 1, 9, 0),
    )
    newer = add_report(
        factory,
        ids["AAPL"],
        headline="AAPL yeni rapor",
        created_at=datetime(2026, 6, 2, 9, 0),
    )
    other = add_report(
        factory,
        ids["MSFT"],
        headline="MSFT raporu",
        created_at=datetime(2026, 6, 1, 12, 0),
    )

    body = client.get("/api/dashboard").json()

    aapl = next(item for item in body["instruments"] if item["symbol"] == "AAPL")
    assert aapl["latest_ai_report"]["id"] == newer
    assert aapl["latest_ai_report"]["headline"] == "AAPL yeni rapor"
    assert aapl["latest_ai_report"]["is_legacy"] is False
    assert aapl["latest_ai_report"]["schema_version"] == "2.0.0"
    assert aapl["latest_ai_report"]["model_name"] == "test-model"

    # The overall latest report must be the globally newest one, not the
    # newest of whichever instrument happens to be last in watchlist order.
    overall = body["summary"]["latest_ai_report"]
    assert overall["id"] == newer
    assert overall["symbol"] == "AAPL"
    assert overall["instrument_id"] == ids["AAPL"]
    assert overall["headline"] == "AAPL yeni rapor"
    assert older != newer and other != newer


def test_dashboard_legacy_report_is_marked(dashboard_context) -> None:
    _client, _provider, factory, ids = dashboard_context
    add_watchlist(factory, [ids["AAPL"]])
    legacy_id = add_report(
        factory,
        ids["AAPL"],
        headline="Eski",
        schema_version="1.0.0",
        created_at=datetime(2026, 6, 2, 9, 0),
    )

    with factory() as session:
        body = build_dashboard(session, now=FIXED_NOW)

    report = body["instruments"][0]["latest_ai_report"]
    assert report["id"] == legacy_id
    assert report["is_legacy"] is True
    assert report["schema_version"] == "1.0.0"


# --- Service-level trend, freshness, and completeness behavior ------------


def test_dashboard_current_data_and_trend_summary(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _url = migrated_database
    with factory() as session:
        seed_initial_instruments(session)
        ids = {
            instrument.symbol: instrument.id
            for instrument in session.scalars(select(Instrument)).all()
        }
    add_watchlist(factory, [ids["AAPL"], ids["MSFT"], ids["NVDA"]])
    # Rising daily + weekly -> positive, current.
    insert_bars(
        factory,
        ids["AAPL"],
        count=220,
        timeframe="1d",
        end_date=date(2026, 6, 3),
        daily_change=0.5,
    )
    insert_bars(
        factory,
        ids["AAPL"],
        count=220,
        timeframe="1wk",
        end_date=date(2026, 5, 25),
        daily_change=0.5,
    )
    # Falling daily -> negative; weekly missing.
    insert_bars(
        factory,
        ids["MSFT"],
        count=220,
        timeframe="1d",
        end_date=date(2026, 6, 3),
        start_close=300.0,
        daily_change=-0.5,
    )
    # No bars -> missing / insufficient_data.

    with factory() as session:
        body = build_dashboard(session, now=FIXED_NOW)

    items = {item["symbol"]: item for item in body["instruments"]}
    aapl = items["AAPL"]
    assert aapl["last_close"] is not None
    assert aapl["last_close_date"] == date(2026, 6, 3)
    assert aapl["daily_data_status"] == "current"
    assert aapl["weekly_data_status"] == "current"
    assert aapl["daily_trend"] == "positive"
    assert aapl["weekly_trend"] == "positive"
    assert aapl["daily_data_age_days"] == 1
    assert aapl["data_source"] == "yfinance"
    assert aapl["daily_snapshot"].last_close == aapl["last_close"]
    assert aapl["daily_snapshot"].indicators.rsi_14 is not None
    assert aapl["daily_snapshot"].indicators.sma_200 is not None
    assert aapl["daily_snapshot"].support_resistance.resistances is not None

    msft = items["MSFT"]
    assert msft["daily_data_status"] == "current"
    assert msft["weekly_data_status"] == "missing"
    assert msft["daily_trend"] == "negative"
    assert msft["weekly_trend"] == "insufficient_data"

    nvda = items["NVDA"]
    assert nvda["daily_data_status"] == "missing"
    assert nvda["daily_trend"] == "insufficient_data"
    assert nvda["last_close"] is None

    summary = body["summary"]
    assert summary["total_instruments"] == 3
    assert summary["daily_positive"] == 1
    assert summary["daily_negative"] == 1
    assert summary["daily_insufficient"] == 1
    assert summary["weekly_positive"] == 1
    assert summary["weekly_insufficient"] == 2
    assert summary["stale_or_missing_count"] == 2  # MSFT weekly + NVDA
    assert summary["data_issues_count"] == 2
    assert body["generated_at"] == FIXED_NOW


def test_dashboard_partial_stale_error_and_incomplete_bar_handling(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _url = migrated_database
    with factory() as session:
        seed_initial_instruments(session)
        ids = {
            instrument.symbol: instrument.id
            for instrument in session.scalars(select(Instrument)).all()
        }
    add_watchlist(factory, [ids["AAPL"], ids["MSFT"], ids["NVDA"], ids["SPY"]])
    # Partial: only 10 recent daily bars; 10 recent weekly bars.
    insert_bars(
        factory,
        ids["AAPL"],
        count=10,
        timeframe="1d",
        end_date=date(2026, 6, 3),
    )
    insert_bars(
        factory,
        ids["AAPL"],
        count=10,
        timeframe="1wk",
        end_date=date(2026, 5, 25),
    )
    # Stale: complete dataset but last completed bar is old.
    insert_bars(
        factory,
        ids["MSFT"],
        count=220,
        timeframe="1d",
        end_date=date(2026, 5, 1),
    )
    # Error: invalid stored adj_close (not enforced by DB) triggers a snapshot error.
    with factory() as session:
        session.add(
            OHLCVBar(
                instrument_id=ids["NVDA"],
                timeframe="1d",
                bar_date=date(2026, 6, 3),
                bar_timestamp=date(2026, 6, 3).isoformat(),
                open=100.0,
                high=105.0,
                low=99.0,
                close=100.0,
                adj_close=-5.0,
                volume=1_000_000,
                source_provider="yfinance",
                fetched_at=FIXED_NOW,
            )
        )
        session.commit()
    # Incomplete current-day bar must be excluded from close/analysis.
    insert_bars(
        factory,
        ids["SPY"],
        count=220,
        timeframe="1d",
        end_date=date(2026, 6, 3),
        start_close=100.0,
        daily_change=0.1,
    )
    with factory() as session:
        session.add(
            OHLCVBar(
                instrument_id=ids["SPY"],
                timeframe="1d",
                bar_date=date(2026, 6, 4),
                bar_timestamp=date(2026, 6, 4).isoformat(),
                open=500.0,
                high=1001.0,
                low=499.0,
                close=999.0,
                adj_close=999.0,
                volume=1_000_000,
                source_provider="yfinance",
                fetched_at=FIXED_NOW,
            )
        )
        session.commit()

    with factory() as session:
        body = build_dashboard(session, now=FIXED_NOW)

    items = {item["symbol"]: item for item in body["instruments"]}
    assert items["AAPL"]["daily_data_status"] == "partial"
    assert items["AAPL"]["weekly_data_status"] == "partial"
    assert items["MSFT"]["daily_data_status"] == "stale"
    assert items["MSFT"]["weekly_data_status"] == "missing"
    assert items["NVDA"]["daily_data_status"] == "error"
    assert "invalid_daily_data" in items["NVDA"]["warnings"]
    spy = items["SPY"]
    assert spy["daily_data_status"] == "current"
    assert spy["last_close_date"] == date(2026, 6, 3)
    assert spy["last_close"] is not None and spy["last_close"] < 500.0
    assert spy["daily_snapshot"].excluded_incomplete_bars == 1
    assert spy["daily_snapshot"].last_bar_complete is False
    assert "incomplete_daily_bars_excluded" in spy["warnings"]

    summary = body["summary"]
    # AAPL partial is a data issue but not stale/missing; MSFT is stale +
    # missing weekly; NVDA errors + missing weekly; SPY has an excluded
    # incomplete bar + missing weekly.
    assert summary["stale_or_missing_count"] == 3
    assert summary["data_issues_count"] == 4


def test_classify_trend_cases() -> None:
    def snapshot(*, last_close: float, sma50, sma200, histogram, rsi):
        return SimpleNamespace(
            bar_count=1,
            last_close=last_close,
            data_sufficiency="sufficient",
            indicators=SimpleNamespace(
                sma_50=sma50,
                sma_200=sma200,
                macd=SimpleNamespace(histogram=histogram),
                rsi_14=rsi,
            ),
        )

    assert classify_trend(None) == "insufficient_data"
    assert (
        classify_trend(snapshot(last_close=100, sma50=None, sma200=None, histogram=None, rsi=None))
        == "insufficient_data"
    )
    assert (
        classify_trend(snapshot(last_close=110, sma50=100, sma200=105, histogram=1.0, rsi=60))
        == "positive"
    )
    assert (
        classify_trend(snapshot(last_close=90, sma50=100, sma200=95, histogram=-1.0, rsi=40))
        == "negative"
    )
    assert (
        classify_trend(snapshot(last_close=110, sma50=100, sma200=120, histogram=0.0, rsi=50))
        == "neutral"
    )


def test_dashboard_query_count_is_constant(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _url = migrated_database
    with factory() as session:
        seed_initial_instruments(session)
        ids = [
            instrument.id
            for instrument in session.scalars(select(Instrument).order_by(Instrument.id))
        ]
    engine = factory.kw["bind"]
    statements: list[str] = []

    def _record(_conn, _cursor, statement, _parameters, _context, _executemany) -> None:
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _record)
    try:
        add_watchlist(factory, [ids[0]])
        insert_bars(factory, ids[0], count=5, end_date=date(2026, 6, 3))
        with factory() as session:
            statements.clear()
            build_dashboard(session, now=FIXED_NOW)
            one_count = len(
                [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
            )  # noqa: E501

        with factory() as session:
            for order, instrument_id in enumerate(ids[1:5], start=1):
                session.add(WatchlistItem(instrument_id=instrument_id, sort_order=order))
            session.commit()
        for instrument_id in ids[1:5]:
            insert_bars(factory, instrument_id, count=5, end_date=date(2026, 6, 3))

        with factory() as session:
            statements.clear()
            build_dashboard(session, now=FIXED_NOW)
            five_count = len(
                [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
            )
    finally:
        event.remove(engine, "before_cursor_execute", _record)

    assert one_count == five_count
    assert one_count <= 7


# --- Bulk sync endpoint ----------------------------------------------------


def test_bulk_sync_watchlist_success_and_manual_refresh(dashboard_context) -> None:
    client, provider, factory, ids = dashboard_context
    for symbol in ("AAPL", "MSFT"):
        verify_mapping(factory, symbol)
        assert client.post("/api/watchlist", json={"instrument_id": ids[symbol]}).status_code == 201
    provider.bars_by_timeframe = {
        "1d": [make_bar(date(2024, 1, 2), close=101.0), make_bar(date(2024, 1, 3), close=102.0)],
        "1wk": [make_bar(date(2024, 1, 1), close=100.0)],
    }

    response = client.post("/api/dashboard/sync", json={"timeframe": "1d"})

    assert response.status_code == 200
    body = response.json()
    assert body["timeframe"] == "1d"
    assert [item["symbol"] for item in body["results"]] == ["AAPL", "MSFT"]
    for item in body["results"]:
        assert item["success"] is True
        assert item["inserted"] == 2
        assert item["updated"] == 0
        assert item["last_bar_date"] == "2024-01-03"
        assert item["fetched_at"] is not None
        assert item["data_delay_note"]
        assert item["error"] is None
    assert provider.bar_requests == [("AAPL", "1d", None), ("MSFT", "1d", None)]

    # Manual dashboard sync always refreshes (never serves cache silently).
    second = client.post("/api/dashboard/sync", json={"timeframe": "1d"}).json()
    assert all(item["success"] and item["cache_hit"] is False for item in second["results"])
    assert all(item["inserted"] == 0 and item["updated"] == 2 for item in second["results"])
    assert len(provider.bar_requests) == 4

    # Dashboard now exposes data source, last sync, and sync states.
    dashboard = client.get("/api/dashboard").json()
    aapl = next(item for item in dashboard["instruments"] if item["symbol"] == "AAPL")
    assert aapl["data_source"] == "yfinance"
    assert aapl["last_sync_status"] == "success"
    assert aapl["last_sync_at"] is not None
    assert aapl["last_close"] == 102.0
    assert aapl["daily_data_status"] == "stale"
    daily_state = next(state for state in aapl["sync_states"] if state["timeframe"] == "1d")
    assert daily_state["last_status"] == "success"
    assert daily_state["last_bar_date"] == "2024-01-03"
    assert daily_state["last_bar_complete"] is True
    assert dashboard["summary"]["last_successful_sync"] is not None


def test_bulk_sync_isolates_unverified_mapping_and_missing_ids(dashboard_context) -> None:
    client, provider, factory, ids = dashboard_context
    verify_mapping(factory, "AAPL")
    add_watchlist(factory, [ids["AAPL"], ids["MSFT"]])
    provider.bars = [make_bar(date(2024, 1, 2))]

    response = client.post(
        "/api/dashboard/sync",
        json={"timeframe": "1d", "instrument_ids": [ids["AAPL"], 99999, ids["MSFT"], ids["AAPL"]]},
    )

    assert response.status_code == 200
    results = response.json()["results"]
    # Duplicate IDs are deduplicated while preserving order.
    assert [item["instrument_id"] for item in results] == [
        ids["AAPL"],
        99999,
        ids["MSFT"],
    ]
    assert results[0]["success"] is True
    assert results[1]["success"] is False
    assert "not found" in results[1]["error"].lower()
    assert results[2]["success"] is False
    assert "verified" in results[2]["error"].lower()
    # Only the valid, verified instrument reached the provider.
    assert provider.bar_requests == [("AAPL", "1d", None)]


def test_bulk_sync_timeframe_and_body_validation(dashboard_context) -> None:
    client, provider, _factory, _ids = dashboard_context

    assert client.post("/api/dashboard/sync", json={"timeframe": "4h"}).status_code == 422
    assert client.post("/api/dashboard/sync", json={"instrument_ids": []}).status_code == 200
    assert provider.bar_requests == []


def test_bulk_sync_request_defaults() -> None:
    request = BulkSyncRequest()
    assert request.timeframe == "1d"
    assert request.instrument_ids is None
