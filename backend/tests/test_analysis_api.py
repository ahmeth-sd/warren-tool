"""API tests for GET /api/instruments/{id}/analysis (stored 1d bars only)."""

import math
from collections.abc import Generator
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.time import utc_now_naive
from app.db.models import Instrument, OHLCVBar, SyncState
from app.main import create_app
from app.services.instruments import seed_initial_instruments
from tests.support import FakeProvider

START = date(2024, 1, 1)


@pytest.fixture()
def api_context(
    migrated_database: tuple[sessionmaker[Session], str],
) -> Generator[tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]], None, None]:
    """Yield client + factory + symbol->id map over an isolated migrated DB."""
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


def insert_bars(
    factory: sessionmaker[Session],
    instrument_id: int,
    count: int,
    *,
    timeframe: str = "1d",
    adj_close_factor: float = 1.0,
    close: float = 100.0,
) -> None:
    with factory() as session:
        for i in range(count):
            session.add(
                OHLCVBar(
                    instrument_id=instrument_id,
                    timeframe=timeframe,
                    bar_date=START + timedelta(days=i),
                    bar_timestamp=(START + timedelta(days=i)).isoformat(),
                    open=close,
                    high=close + 1.0,
                    low=close - 1.0,
                    close=close,
                    adj_close=close * adj_close_factor,
                    volume=1_000_000,
                    source_provider="yfinance",
                    fetched_at=utc_now_naive(),
                )
            )
        session.commit()


def test_unknown_instrument_returns_404(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, _, _ = api_context
    response = client.get("/api/instruments/99999/analysis")
    assert response.status_code == 404


def test_no_bars_returns_200_insufficient(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, _, ids = api_context
    response = client.get(f"/api/instruments/{ids['SMH']}/analysis")
    assert response.status_code == 200
    body = response.json()
    assert body["data_sufficiency"] == "insufficient"
    assert body["bar_count"] == 0
    assert body["as_of_bar_date"] is None
    assert body["last_close"] is None
    assert body["indicators"]["sma_200"] is None
    assert body["source_provider"] is None
    assert "no_daily_bars" in body["warnings"]


def test_only_weekly_bars_returns_insufficient_daily_snapshot(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, factory, ids = api_context
    insert_bars(factory, ids["VWCE"], 250, timeframe="1wk")

    body = client.get(f"/api/instruments/{ids['VWCE']}/analysis").json()

    assert body["data_sufficiency"] == "insufficient"
    assert body["bar_count"] == 0
    assert body["timeframe"] == "1d"


def test_full_snapshot_with_200_daily_bars_and_metadata(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, factory, ids = api_context
    aapl_id = ids["AAPL"]
    insert_bars(factory, aapl_id, 200)
    with factory() as session:
        session.add(
            SyncState(
                instrument_id=aapl_id,
                timeframe="1d",
                last_status="success",
                last_fetched_at=utc_now_naive(),
                last_bar_date=START + timedelta(days=199),
                data_delay_note="End-of-day data may be delayed.",
            )
        )
        session.commit()

    response = client.get(f"/api/instruments/{aapl_id}/analysis")

    assert response.status_code == 200
    body = response.json()
    assert body["schema_version"] == "1.0.0"
    assert body["symbol"] == "AAPL"
    assert body["exchange"] == "NASDAQ"
    assert body["currency"] == "USD"
    assert body["timeframe"] == "1d"
    assert body["price_basis"] == "raw_ohlc"
    assert body["source_provider"] == "yfinance"
    assert body["data_delay_note"] == "End-of-day data may be delayed."
    assert body["bar_count"] == 200
    assert body["data_sufficiency"] == "sufficient"
    assert body["last_close"] == 100.0
    assert body["indicators"]["sma_200"] == 100.0
    assert body["indicators"]["ema_50"] == 100.0
    assert body["indicators"]["macd"]["signal"] == 0.0
    assert body["indicators"]["bollinger_bands"]["upper"] == 100.0
    assert body["indicators"]["atr_14"] == 2.0
    assert body["methods"]["rsi_smoothing"] == "wilder"


def test_partial_snapshot_at_199_bars(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, factory, ids = api_context
    insert_bars(factory, ids["MSFT"], 199)

    body = client.get(f"/api/instruments/{ids['MSFT']}/analysis").json()

    assert body["data_sufficiency"] == "partial"
    assert body["bar_count"] == 199
    assert body["indicators"]["sma_200"] is None
    assert "insufficient_bars_for_sma_200" in body["warnings"]


def test_adj_close_change_does_not_affect_snapshot(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, factory, ids = api_context
    aapl_id = ids["AAPL"]
    insert_bars(factory, aapl_id, 200, adj_close_factor=1.0)

    first = client.get(f"/api/instruments/{aapl_id}/analysis").json()
    first.pop("generated_at")

    with factory() as session:
        session.execute(
            update(OHLCVBar)
            .where(OHLCVBar.instrument_id == aapl_id)
            .values(adj_close=OHLCVBar.close * 0.5)
        )
        session.commit()

    second = client.get(f"/api/instruments/{aapl_id}/analysis").json()
    second.pop("generated_at")
    assert second == first


def test_analysis_never_calls_provider_or_sync(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, provider, factory, ids = api_context
    insert_bars(factory, ids["AAPL"], 200)
    # Replace both collaborators with tripwires: any use must fail loudly.
    provider.bar_error = AssertionError("provider must not be called")
    provider.metadata_error = AssertionError("provider must not be called")
    client.app.state.sync_service = object()  # type: ignore[attr-defined]

    response = client.get(f"/api/instruments/{ids['AAPL']}/analysis")

    assert response.status_code == 200
    assert provider.bar_requests == []
    assert provider.metadata_requests == []


def test_corrupt_stored_bar_never_produces_snapshot(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, factory, ids = api_context
    insert_bars(factory, ids["AAPL"], 200)
    # Simulate corruption bypassing ingestion: +inf passes SQLite CHECK
    # constraints, so the analysis-layer guard is the last line of defense.
    with factory() as session:
        session.execute(
            update(OHLCVBar).where(OHLCVBar.instrument_id == ids["AAPL"]).values(high=math.inf)
        )
        session.commit()

    response = client.get(f"/api/instruments/{ids['AAPL']}/analysis")

    assert response.status_code == 500
    assert "Invalid stored daily bar" in response.json()["detail"]


def test_inactive_instrument_analysis_matches_bars_behaviour(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, factory, ids = api_context
    nvda_id = ids["NVDA"]
    insert_bars(factory, nvda_id, 200)
    with factory() as session:
        instrument = session.get(Instrument, nvda_id)
        assert instrument is not None
        instrument.is_active = False
        session.commit()

    # /bars only requires existence; analysis (read-only) behaves the same.
    assert client.get(f"/api/instruments/{nvda_id}/bars").status_code == 200
    response = client.get(f"/api/instruments/{nvda_id}/analysis")
    assert response.status_code == 200
    assert response.json()["data_sufficiency"] == "sufficient"
