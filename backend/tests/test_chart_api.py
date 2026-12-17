"""API tests for GET /api/instruments/{id}/chart-data (read-only chart series)."""

import math
from collections.abc import Generator
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.time import utc_now_naive
from app.db.models import Instrument, OHLCVBar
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


def insert_wave_bars(
    factory: sessionmaker[Session],
    instrument_id: int,
    count: int,
    *,
    timeframe: str = "1d",
    step_days: int = 1,
) -> None:
    """Insert deterministic wavy bars so indicators and pivots are non-trivial."""
    with factory() as session:
        for i in range(count):
            close = round(100.0 + 10.0 * math.sin(i / 7.0), 6)
            session.add(
                OHLCVBar(
                    instrument_id=instrument_id,
                    timeframe=timeframe,
                    bar_date=START + timedelta(days=i * step_days),
                    bar_timestamp=(START + timedelta(days=i * step_days)).isoformat(),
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
        session.commit()


def last_non_null(values: list[float | None]) -> float | None:
    for value in reversed(values):
        if value is not None:
            return value
    return None


SERIES_KEYS = (
    "sma_20",
    "sma_50",
    "sma_200",
    "ema_12",
    "ema_26",
    "ema_50",
    "bollinger_upper",
    "bollinger_basis",
    "bollinger_lower",
    "rsi_14",
    "macd_line",
    "macd_signal",
    "macd_histogram",
)


def test_unknown_instrument_returns_404(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, _, _ = api_context
    response = client.get("/api/instruments/99999/chart-data")
    assert response.status_code == 404


def test_no_bars_returns_200_insufficient_and_empty_payload(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, _, ids = api_context

    response = client.get(f"/api/instruments/{ids['SMH']}/chart-data")

    assert response.status_code == 200
    body = response.json()
    assert body["schema_version"] == "1.0.0"
    assert body["timeframe"] == "1d"
    assert body["bar_count"] == 0
    assert body["history_bar_count"] == 0
    assert body["first_bar_date"] is None
    assert body["as_of_bar_date"] is None
    assert body["last_close"] is None
    assert body["data_sufficiency"] == "insufficient"
    assert body["warnings"] == ["no_bars"]
    assert body["bars"] == []
    assert body["support_resistance"] == {"supports": [], "resistances": []}
    for key in SERIES_KEYS:
        assert body["series"][key] == []


def test_full_daily_payload_metadata_and_alignment(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, factory, ids = api_context
    aapl_id = ids["AAPL"]
    insert_wave_bars(factory, aapl_id, 250)

    body = client.get(f"/api/instruments/{aapl_id}/chart-data").json()

    assert body["instrument_id"] == aapl_id
    assert body["symbol"] == "AAPL"
    assert body["exchange"] == "NASDAQ"
    assert body["currency"] == "USD"
    assert body["source_provider"] == "yfinance"
    assert body["bar_count"] == 250
    assert body["history_bar_count"] == 250
    assert body["first_bar_date"] == START.isoformat()
    assert body["as_of_bar_date"] == (START + timedelta(days=249)).isoformat()
    assert body["data_sufficiency"] == "sufficient"
    assert "no_bars" not in body["warnings"]
    assert len(body["bars"]) == 250
    assert body["bars"][-1]["bar_date"] == (START + timedelta(days=249)).isoformat()
    for key in SERIES_KEYS:
        assert len(body["series"][key]) == 250, key
    # SMA-20 warm-up: the first 19 points are null, index 19 is valid.
    assert all(value is None for value in body["series"]["sma_20"][:19])
    assert body["series"]["sma_20"][19] is not None


def test_default_limit_returns_latest_500_bars(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, factory, ids = api_context
    aapl_id = ids["AAPL"]
    insert_wave_bars(factory, aapl_id, 600)

    body = client.get(f"/api/instruments/{aapl_id}/chart-data").json()

    assert body["bar_count"] == 500
    assert body["history_bar_count"] == 600
    assert body["first_bar_date"] == (START + timedelta(days=100)).isoformat()
    assert len(body["bars"]) == 500
    for key in SERIES_KEYS:
        assert len(body["series"][key]) == 500, key


def test_limit_returns_only_trailing_window_but_uses_full_history(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, factory, ids = api_context
    aapl_id = ids["AAPL"]
    insert_wave_bars(factory, aapl_id, 300)

    full = client.get(f"/api/instruments/{aapl_id}/chart-data?limit=5000").json()
    limited = client.get(f"/api/instruments/{aapl_id}/chart-data?limit=100").json()

    assert limited["bar_count"] == 100
    assert limited["history_bar_count"] == 300
    assert limited["first_bar_date"] == (START + timedelta(days=200)).isoformat()
    assert limited["as_of_bar_date"] == full["as_of_bar_date"]
    assert limited["last_close"] == full["last_close"]
    assert len(limited["bars"]) == 100
    for key in SERIES_KEYS:
        assert len(limited["series"][key]) == 100, key
    # Slow indicator value must match the full-history calculation.
    assert last_non_null(limited["series"]["sma_200"]) == last_non_null(full["series"]["sma_200"])
    assert limited["data_sufficiency"] == full["data_sufficiency"] == "sufficient"


def test_sufficiency_does_not_depend_on_limit(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, factory, ids = api_context
    insert_wave_bars(factory, ids["MSFT"], 300)

    body = client.get(f"/api/instruments/{ids['MSFT']}/chart-data?limit=10").json()

    assert body["bar_count"] == 10
    assert body["history_bar_count"] == 300
    assert body["data_sufficiency"] == "sufficient"


def test_partial_history_reports_warmup_warnings(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, factory, ids = api_context
    insert_wave_bars(factory, ids["MSFT"], 50)

    body = client.get(f"/api/instruments/{ids['MSFT']}/chart-data").json()

    assert body["data_sufficiency"] == "partial"
    assert all(value is None for value in body["series"]["sma_200"])
    assert "insufficient_bars_for_sma_200" in body["warnings"]
    assert last_non_null(body["series"]["sma_20"]) is not None


@pytest.mark.parametrize(
    "query",
    [
        "limit=0",
        "limit=5001",
        "limit=abc",
        "timeframe=4h",
    ],
)
def test_invalid_parameters_return_422(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
    query: str,
) -> None:
    client, _, factory, ids = api_context
    insert_wave_bars(factory, ids["AAPL"], 10)

    response = client.get(f"/api/instruments/{ids['AAPL']}/chart-data?{query}")

    assert response.status_code == 422


def test_weekly_series_use_stored_weekly_bars(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, factory, ids = api_context
    vwce_id = ids["VWCE"]
    insert_wave_bars(factory, vwce_id, 220, timeframe="1wk", step_days=7)

    weekly = client.get(f"/api/instruments/{vwce_id}/chart-data?timeframe=1wk").json()
    daily = client.get(f"/api/instruments/{vwce_id}/chart-data?timeframe=1d").json()

    assert weekly["timeframe"] == "1wk"
    assert weekly["bar_count"] == 220
    assert weekly["first_bar_date"] == START.isoformat()
    assert weekly["as_of_bar_date"] == (START + timedelta(days=219 * 7)).isoformat()
    for key in SERIES_KEYS:
        assert len(weekly["series"][key]) == 220, key
    assert last_non_null(weekly["series"]["sma_200"]) is not None
    # Daily view is unaffected by stored weekly bars.
    assert daily["timeframe"] == "1d"
    assert daily["bar_count"] == 0
    assert daily["data_sufficiency"] == "insufficient"


def test_daily_parity_with_analysis_snapshot(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, factory, ids = api_context
    aapl_id = ids["AAPL"]
    insert_wave_bars(factory, aapl_id, 250)

    analysis = client.get(f"/api/instruments/{aapl_id}/analysis").json()
    chart = client.get(f"/api/instruments/{aapl_id}/chart-data?timeframe=1d").json()

    indicators = analysis["indicators"]
    expected = {
        "sma_20": indicators["sma_20"],
        "sma_50": indicators["sma_50"],
        "sma_200": indicators["sma_200"],
        "ema_12": indicators["ema_12"],
        "ema_26": indicators["ema_26"],
        "ema_50": indicators["ema_50"],
        "rsi_14": indicators["rsi_14"],
        "macd_line": indicators["macd"]["line"],
        "macd_signal": indicators["macd"]["signal"],
        "macd_histogram": indicators["macd"]["histogram"],
        "bollinger_basis": indicators["bollinger_bands"]["basis"],
        "bollinger_upper": indicators["bollinger_bands"]["upper"],
        "bollinger_lower": indicators["bollinger_bands"]["lower"],
    }
    for key, value in expected.items():
        assert last_non_null(chart["series"][key]) == value, key

    assert chart["support_resistance"] == analysis["support_resistance"]
    assert chart["support_resistance"]["supports"] or chart["support_resistance"]["resistances"]
    assert chart["last_close"] == analysis["last_close"]
    assert chart["as_of_bar_date"] == analysis["as_of_bar_date"]


def test_chart_data_never_calls_provider_or_sync(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, provider, factory, ids = api_context
    insert_wave_bars(factory, ids["AAPL"], 250)
    provider.bar_error = AssertionError("provider must not be called")
    provider.metadata_error = AssertionError("provider must not be called")
    client.app.state.sync_service = object()  # type: ignore[attr-defined]

    response = client.get(f"/api/instruments/{ids['AAPL']}/chart-data")

    assert response.status_code == 200
    assert provider.bar_requests == []
    assert provider.metadata_requests == []


def test_corrupt_stored_bar_never_produces_series(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, factory, ids = api_context
    insert_wave_bars(factory, ids["AAPL"], 250)
    with factory() as session:
        session.execute(
            update(OHLCVBar).where(OHLCVBar.instrument_id == ids["AAPL"]).values(high=math.inf)
        )
        session.commit()

    response = client.get(f"/api/instruments/{ids['AAPL']}/chart-data")

    assert response.status_code == 500
    assert "Invalid stored 1d bar" in response.json()["detail"]


def test_chart_data_is_deterministic(
    api_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _, factory, ids = api_context
    insert_wave_bars(factory, ids["AAPL"], 250)

    first = client.get(f"/api/instruments/{ids['AAPL']}/chart-data").json()
    second = client.get(f"/api/instruments/{ids['AAPL']}/chart-data").json()

    assert first == second
