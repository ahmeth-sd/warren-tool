"""End-to-end user journey tests (M5): seed -> verify -> sync -> analysis/chart -> AI.

All provider interactions use fakes; no network or real Gemini call is made.
Also covers the provider-outage and split-consistency scenarios from M5 scope.
"""

from collections.abc import Callable, Generator
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.providers.mock import MockLLMProvider
from app.core.config import Settings
from app.db.models import OHLCVBar
from app.main import create_app
from app.providers.base import MarketDataProviderError, ProviderBar, Timeframe
from app.services.instruments import seed_initial_instruments
from tests.support import FakeProvider, make_bar

START = date(2024, 1, 1)


def oscillating_bars(count: int = 240) -> list[ProviderBar]:
    bars: list[ProviderBar] = []
    for i in range(count):
        close = 100.0 + 8.0 * ((i % 20) / 20.0) - 4.0 * ((i % 7) / 7.0)
        bars.append(
            make_bar(
                START + timedelta(days=i),
                open=close,
                high=close + 1.5,
                low=close - 1.5,
                close=close,
                adj_close=close,
            )
        )
    return bars


def split_bars(count: int = 240) -> list[ProviderBar]:
    """2:1 split halfway: raw close halves, adj_close stays continuous (D-001)."""
    bars: list[ProviderBar] = []
    for i in range(count):
        close = 200.0 if i < count // 2 else 100.0
        bars.append(
            make_bar(
                START + timedelta(days=i),
                open=close,
                high=close + 2.0,
                low=close - 2.0,
                close=close,
                adj_close=100.0,
            )
        )
    return bars


def bars_factory(
    bars: list[ProviderBar],
) -> Callable[[str, Timeframe, date | None], list[ProviderBar]]:
    def factory(_symbol: str, _timeframe: Timeframe, _start: date | None) -> list[ProviderBar]:
        return list(bars)

    return factory


@pytest.fixture()
def journey(
    migrated_database: tuple[sessionmaker[Session], str],
) -> Generator[tuple[TestClient, FakeProvider, sessionmaker[Session], str], None, None]:
    factory, url = migrated_database
    with factory() as session:
        seed_initial_instruments(session)
    provider = FakeProvider(bars_factory=bars_factory(oscillating_bars()))
    settings = Settings(
        _env_file=None,
        app_env="test",
        log_level="INFO",
        database_url=url,
        gemini_api_key=None,
    )
    app = create_app(
        settings=settings,
        market_data_provider=provider,
        llm_provider=MockLLMProvider(),
    )
    with TestClient(app) as client:
        yield client, provider, factory, url


def aapl_id(client: TestClient) -> int:
    response = client.get("/api/instruments")
    assert response.status_code == 200
    for instrument in response.json():
        if instrument["symbol"] == "AAPL":
            return int(instrument["id"])
    raise AssertionError("AAPL not seeded")


def verify_and_sync(client: TestClient, instrument_id: int) -> int:
    verified = client.post(f"/api/instruments/{instrument_id}/mappings/yfinance/verify")
    assert verified.status_code == 200
    assert verified.json()["is_verified"] is True

    synced = client.post(f"/api/instruments/{instrument_id}/sync?timeframe=1d")
    assert synced.status_code == 200
    return int(synced.json()["inserted"])


def test_full_user_journey_from_seed_to_ai_archive(journey) -> None:
    client, _provider, _factory, _url = journey
    instrument_id = aapl_id(client)

    inserted = verify_and_sync(client, instrument_id)
    assert inserted == 240

    bars = client.get(f"/api/instruments/{instrument_id}/bars?timeframe=1d&limit=500")
    assert bars.status_code == 200
    assert bars.json()["count"] == 240

    analysis = client.get(f"/api/instruments/{instrument_id}/analysis")
    assert analysis.status_code == 200
    snapshot = analysis.json()
    assert snapshot["data_sufficiency"] == "sufficient"
    assert snapshot["bar_count"] == 240
    assert snapshot["indicators"]["sma_200"] is not None

    chart = client.get(f"/api/instruments/{instrument_id}/chart-data?timeframe=1d&limit=500")
    assert chart.status_code == 200
    chart_body = chart.json()
    assert chart_body["bar_count"] == 240
    assert len(chart_body["series"]["sma_20"]) == len(chart_body["bars"]) == 240
    assert chart_body["last_close"] == pytest.approx(snapshot["last_close"])

    created = client.post(f"/api/instruments/{instrument_id}/ai-reports", json={"timeframe": "1d"})
    assert created.status_code == 201
    assert created.json()["reused"] is False
    report_id = created.json()["report"]["id"]
    assert created.json()["report"]["report_json"]["headline"]

    reused = client.post(f"/api/instruments/{instrument_id}/ai-reports", json={"timeframe": "1d"})
    assert reused.status_code == 200
    assert reused.json()["reused"] is True

    listing = client.get(f"/api/instruments/{instrument_id}/ai-reports")
    assert listing.json()["total"] == 1

    detail = client.get(f"/api/ai-reports/{report_id}")
    assert detail.status_code == 200
    assert detail.json()["report_json"]["as_of_bar_date"] == snapshot["as_of_bar_date"]
    assert "Yatırım riski uyarısı" in detail.json()["report_markdown"]


def test_provider_outage_preserves_previously_stored_bars(journey) -> None:
    client, provider, _factory, _url = journey
    instrument_id = aapl_id(client)
    verify_and_sync(client, instrument_id)

    provider.bar_error = MarketDataProviderError("provider unavailable")
    try:
        failed = client.post(f"/api/instruments/{instrument_id}/sync?timeframe=1d&refresh=true")
    finally:
        provider.bar_error = None

    assert failed.status_code == 502

    bars = client.get(f"/api/instruments/{instrument_id}/bars?timeframe=1d&limit=500")
    assert bars.json()["count"] == 240

    state = client.get(f"/api/instruments/{instrument_id}/sync-state?timeframe=1d")
    assert state.status_code == 200
    assert state.json()["last_status"] == "failed"

    # Analysis still works from the preserved stored bars.
    analysis = client.get(f"/api/instruments/{instrument_id}/analysis")
    assert analysis.status_code == 200
    assert analysis.json()["bar_count"] == 240


def test_split_bars_are_stored_raw_and_pipeline_stays_healthy(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, url = migrated_database
    with factory() as session:
        seed_initial_instruments(session)
    settings = Settings(
        _env_file=None,
        app_env="test",
        log_level="INFO",
        database_url=url,
        gemini_api_key=None,
    )
    app = create_app(
        settings=settings,
        market_data_provider=FakeProvider(bars_factory=bars_factory(split_bars())),
        llm_provider=MockLLMProvider(),
    )
    with TestClient(app) as client:
        instrument_id = aapl_id(client)
        verify_and_sync(client, instrument_id)

    with factory() as session:
        rows = list(session.scalars(select(OHLCVBar).order_by(OHLCVBar.bar_date)).all())
    assert len(rows) == 240
    # Raw OHLC preserved across the split (D-001); adj_close stays continuous.
    assert rows[0].close == 200.0
    assert rows[119].close == 200.0
    assert rows[120].close == 100.0
    assert rows[0].adj_close == 100.0
    assert rows[239].adj_close == 100.0

    with TestClient(app) as client:
        analysis = client.get(f"/api/instruments/{instrument_id}/analysis")
        assert analysis.status_code == 200
        chart = client.get(f"/api/instruments/{instrument_id}/chart-data?timeframe=1d")
        assert chart.status_code == 200
        report = client.post(
            f"/api/instruments/{instrument_id}/ai-reports", json={"timeframe": "1d"}
        )
        assert report.status_code == 201
