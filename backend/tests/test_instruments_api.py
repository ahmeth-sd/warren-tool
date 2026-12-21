"""API tests for instrument, OHLCV, sync, and mapping verification endpoints."""

from collections.abc import Generator
from dataclasses import replace
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.time import utc_now_naive
from app.db.models import Instrument, InstrumentProviderMapping
from app.main import create_app
from app.providers.base import EmptyProviderDataError
from app.services.instruments import seed_initial_instruments
from tests.support import FakeProvider, make_bar


@pytest.fixture()
def api_context(
    migrated_database: tuple[sessionmaker[Session], str],
) -> Generator[tuple[TestClient, FakeProvider, sessionmaker[Session], int, int], None, None]:
    """Yield an API client with seeded data and a verified AAPL mapping."""
    factory, url = migrated_database
    with factory() as session:
        seed_initial_instruments(session)
        aapl = session.scalar(select(Instrument).where(Instrument.symbol == "AAPL"))
        msft = session.scalar(select(Instrument).where(Instrument.symbol == "MSFT"))
        assert aapl is not None and msft is not None
        mapping = session.scalar(
            select(InstrumentProviderMapping).where(
                InstrumentProviderMapping.instrument_id == aapl.id
            )
        )
        assert mapping is not None
        mapping.is_verified = True
        mapping.verified_at = utc_now_naive()
        session.commit()
        aapl_id, msft_id = aapl.id, msft.id

    provider = FakeProvider(bars=[make_bar(date(2024, 1, 2)), make_bar(date(2024, 1, 3))])
    settings = Settings(
        _env_file=None,
        app_env="test",
        log_level="INFO",
        database_url=url,
        gemini_api_key=None,
    )
    app = create_app(settings=settings, market_data_provider=provider)
    with TestClient(app) as client:
        yield client, provider, factory, aapl_id, msft_id


def test_list_instruments_reports_mapping_status(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], int, int],
) -> None:
    client, _, _, _, _ = api_context

    response = client.get("/api/instruments")

    assert response.status_code == 200
    payload = response.json()
    assert len(payload) == 13
    by_symbol = {item["symbol"]: item for item in payload}
    aapl_mapping = by_symbol["AAPL"]["provider_mappings"][0]
    vwce_mapping = by_symbol["VWCE"]["provider_mappings"][0]
    assert aapl_mapping["is_verified"] is True
    assert aapl_mapping["is_sync_eligible"] is True
    assert vwce_mapping["is_verified"] is False
    assert vwce_mapping["is_sync_eligible"] is False
    assert by_symbol["VWCE"]["currency"] == "EUR"


def test_sync_then_read_bars_and_state(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], int, int],
) -> None:
    client, provider, _, aapl_id, _ = api_context

    sync_response = client.post(f"/api/instruments/{aapl_id}/sync?timeframe=1d")

    assert sync_response.status_code == 200
    assert sync_response.json()["inserted"] == 2
    assert sync_response.json()["cache_hit"] is False
    assert provider.bar_requests == [("AAPL", "1d", None)]

    bars_response = client.get(f"/api/instruments/{aapl_id}/bars?timeframe=1d")
    assert bars_response.status_code == 200
    body = bars_response.json()
    assert body["count"] == 2
    assert [bar["bar_date"] for bar in body["bars"]] == ["2024-01-02", "2024-01-03"]

    state_response = client.get(f"/api/instruments/{aapl_id}/sync-state?timeframe=1d")
    assert state_response.status_code == 200
    state = state_response.json()
    assert state["last_status"] == "success"
    assert state["cache_valid"] is True
    assert state["last_bar_date"] == "2024-01-03"


def test_second_sync_serves_cache(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], int, int],
) -> None:
    client, provider, _, aapl_id, _ = api_context

    first = client.post(f"/api/instruments/{aapl_id}/sync?timeframe=1d")
    second = client.post(f"/api/instruments/{aapl_id}/sync?timeframe=1d")

    assert first.json()["cache_hit"] is False
    assert second.json()["cache_hit"] is True
    assert len(provider.bar_requests) == 1


def test_sync_rejects_unverified_mapping(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], int, int],
) -> None:
    client, provider, _, _, msft_id = api_context

    response = client.post(f"/api/instruments/{msft_id}/sync?timeframe=1d")

    assert response.status_code == 409
    assert "verified" in response.json()["detail"]
    assert provider.bar_requests == []


def test_sync_unknown_instrument_returns_404(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], int, int],
) -> None:
    client, _, _, _, _ = api_context

    response = client.post("/api/instruments/9999/sync?timeframe=1d")

    assert response.status_code == 404


def test_sync_provider_failure_returns_502_and_preserves_bars(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], int, int],
) -> None:
    client, provider, _, aapl_id, _ = api_context
    client.post(f"/api/instruments/{aapl_id}/sync?timeframe=1d")

    provider.bar_error = EmptyProviderDataError("upstream unavailable")
    response = client.post(f"/api/instruments/{aapl_id}/sync?timeframe=1d&refresh=true")

    assert response.status_code == 502
    assert "upstream unavailable" in response.json()["detail"]
    bars = client.get(f"/api/instruments/{aapl_id}/bars").json()
    assert bars["count"] == 2


def test_sync_invalid_bars_returns_422(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], int, int],
) -> None:
    client, provider, _, aapl_id, _ = api_context
    provider.bars = [make_bar(date(2024, 1, 2), high=90.0, low=100.0)]

    response = client.post(f"/api/instruments/{aapl_id}/sync?timeframe=1d")

    assert response.status_code == 422


def test_invalid_timeframe_returns_422(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], int, int],
) -> None:
    client, _, _, aapl_id, _ = api_context

    response = client.get(f"/api/instruments/{aapl_id}/bars?timeframe=4h")

    assert response.status_code == 422


def test_verify_mapping_endpoint_marks_verified(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], int, int],
) -> None:
    client, provider, _, _, msft_id = api_context

    response = client.post(f"/api/instruments/{msft_id}/mappings/yfinance/verify")

    assert response.status_code == 200
    body = response.json()
    assert body["is_verified"] is True
    assert body["reason"] is None
    assert body["verified_at"] is not None
    mappings = client.get(f"/api/instruments/{msft_id}/mappings").json()
    assert mappings[0]["is_sync_eligible"] is True
    assert provider.metadata_requests == ["MSFT"]
    assert provider.bar_requests[-1][0] == "MSFT"


def test_verify_mapping_endpoint_reports_mismatch(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], int, int],
) -> None:
    client, provider, _, _, msft_id = api_context
    provider.metadata = replace(
        provider.fetch_metadata("MSFT"),
        currency="EUR",
        exchange="GER",
        exchange_name="XETRA",
    )

    response = client.post(f"/api/instruments/{msft_id}/mappings/yfinance/verify")

    assert response.status_code == 200
    body = response.json()
    assert body["is_verified"] is False
    assert body["reason"] is not None
    assert "currency mismatch" in body["reason"]


def test_verify_unknown_mapping_returns_404(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], int, int],
) -> None:
    client, _, _, aapl_id, _ = api_context

    response = client.post(f"/api/instruments/{aapl_id}/mappings/other/verify")

    assert response.status_code == 404
