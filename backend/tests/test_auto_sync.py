"""Tests for M10.1 automatic market data synchronization."""

from __future__ import annotations

import threading
import time
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.time import utc_now_naive
from app.db.models import Instrument, InstrumentProviderMapping, OHLCVBar, SyncState
from app.main import create_app
from app.providers.base import MarketDataProviderError, ProviderBar, Timeframe
from app.services.auto_sync import AutoSyncService, auto_sync_due
from app.services.instruments import seed_initial_instruments
from app.services.sync import MarketDataSyncService, SyncInProgressError
from tests.support import FakeProvider, make_bar


def _verify_mappings(factory: sessionmaker[Session]) -> dict[str, int]:
    with factory() as session:
        seed_initial_instruments(session)
        ids = {
            instrument.symbol: instrument.id
            for instrument in session.scalars(select(Instrument)).all()
        }
        for symbol in ("AAPL", "MSFT"):
            mapping = session.scalar(
                select(InstrumentProviderMapping).where(
                    InstrumentProviderMapping.instrument_id == ids[symbol]
                )
            )
            assert mapping is not None
            mapping.is_verified = True
            mapping.verified_at = utc_now_naive()
        session.commit()
        return ids


def _wait_until(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition was not met before timeout")


def test_auto_sync_settings_defaults_and_override() -> None:
    development = Settings(_env_file=None, app_env="development", gemini_api_key=None)
    assert development.auto_sync_enabled is True
    assert development.auto_sync_interval_seconds == 60

    test_default = Settings(_env_file=None, app_env="test", gemini_api_key=None)
    assert test_default.auto_sync_enabled is False

    test_opt_in = Settings(
        _env_file=None,
        app_env="test",
        gemini_api_key=None,
        auto_sync_enabled=True,
        auto_sync_interval_seconds=15,
    )
    assert test_opt_in.auto_sync_enabled is True
    assert test_opt_in.auto_sync_interval_seconds == 15

    with pytest.raises(ValueError):
        Settings(
            _env_file=None,
            app_env="test",
            gemini_api_key=None,
            auto_sync_interval_seconds=0,
        )


def test_app_lifespan_starts_and_stops_auto_sync(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, url = migrated_database
    ids = _verify_mappings(factory)
    provider = FakeProvider(bars=[make_bar(date(2024, 1, 2)), make_bar(date(2024, 1, 3))])
    settings = Settings(
        _env_file=None,
        app_env="test",
        log_level="INFO",
        database_url=url,
        gemini_api_key=None,
        auto_sync_enabled=True,
        auto_sync_interval_seconds=60,
    )
    application = create_app(settings=settings, market_data_provider=provider)
    with TestClient(application) as client:
        _wait_until(
            lambda: application.state.auto_sync_service.last_cycle_result is not None,
        )
        assert application.state.auto_sync_service.is_running is True
        state = client.get(f"/api/instruments/{ids['AAPL']}/sync-state?timeframe=1d")
        assert state.status_code == 200
        body = state.json()
        assert body["last_status"] == "success"
        assert body["last_fetched_at"] is not None
        assert body["last_bar_date"] == "2024-01-03"
        assert body["last_error"] is None
    assert application.state.auto_sync_service.is_running is False


def test_sync_due_respects_market_hours_and_bar_completion() -> None:
    instrument = Instrument(
        symbol="AAPL",
        exchange="NASDAQ",
        currency="USD",
        asset_type="equity",
        name="Apple Inc.",
        timezone="America/New_York",
        is_active=True,
    )
    # Thursday 2026-06-04 14:00 UTC = 10:00 ET (market open).
    open_now = datetime(2026, 6, 4, 14, 0, 0)
    state = SyncState(
        instrument_id=1,
        timeframe="1d",
        last_status="success",
        last_fetched_at=open_now - timedelta(minutes=5),
        last_bar_date=date(2026, 6, 4),
        last_bar_timestamp="2026-06-04",
    )
    assert auto_sync_due(instrument, "1d", state, open_now) is True

    # Thursday 21:00 UTC = 17:00 ET, after close + grace and the bar is complete.
    close_now = datetime(2026, 6, 4, 21, 0, 0)
    complete_state = SyncState(
        instrument_id=1,
        timeframe="1d",
        last_status="success",
        last_fetched_at=close_now - timedelta(minutes=5),
        last_bar_date=date(2026, 6, 4),
        last_bar_timestamp="2026-06-04",
    )
    assert auto_sync_due(instrument, "1d", complete_state, close_now) is False

    # Stored daily bar is older than the latest expected trading day.
    stale_state = SyncState(
        instrument_id=1,
        timeframe="1d",
        last_status="success",
        last_fetched_at=close_now - timedelta(days=2),
        last_bar_date=date(2026, 6, 2),
        last_bar_timestamp="2026-06-02",
    )
    assert auto_sync_due(instrument, "1d", stale_state, close_now) is True

    # Failed or missing state always needs a retry.
    failed_state = SyncState(
        instrument_id=1,
        timeframe="1d",
        last_status="failed",
        last_error="provider down",
        last_fetched_at=close_now - timedelta(minutes=1),
        last_bar_date=date(2026, 6, 4),
        last_bar_timestamp="2026-06-04",
    )
    assert auto_sync_due(instrument, "1d", failed_state, close_now) is True
    assert auto_sync_due(instrument, "1d", None, close_now) is True

    # Weekly bars refresh at most once per local trading day.
    weekly_state = SyncState(
        instrument_id=1,
        timeframe="1wk",
        last_status="success",
        last_fetched_at=open_now - timedelta(hours=2),
        last_bar_date=date(2026, 6, 5),
        last_bar_timestamp="2026-06-05",
    )
    assert auto_sync_due(instrument, "1wk", weekly_state, open_now) is False
    assert (
        auto_sync_due(
            instrument,
            "1wk",
            weekly_state,
            open_now + timedelta(days=4),
        )
        is True
    )

    # Intraday 1h bar: no repeated request before its hourly cadence.
    intraday_state = SyncState(
        instrument_id=1,
        timeframe="1h",
        last_status="success",
        last_fetched_at=open_now - timedelta(minutes=10),
        last_bar_date=date(2026, 6, 4),
        last_bar_timestamp="2026-06-04T09:00:00-04:00",
    )
    assert auto_sync_due(instrument, "1h", intraday_state, open_now) is False
    assert (
        auto_sync_due(
            instrument,
            "1h",
            intraday_state,
            open_now + timedelta(minutes=51),
        )
        is True
    )


def test_auto_sync_runs_immediately_and_periodically_then_stops(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database
    ids = _verify_mappings(factory)
    provider = FakeProvider(bars=[make_bar(date(2024, 1, 2)), make_bar(date(2024, 1, 3))])
    sync_service = MarketDataSyncService(provider)
    auto_sync = AutoSyncService(factory, sync_service, interval_seconds=1)

    auto_sync.start()
    try:
        _wait_until(lambda: auto_sync.last_cycle_result is not None)
        assert auto_sync.is_running is True
        first_calls = len(provider.bar_requests)
        assert first_calls > 0

        with factory() as session:
            aapl_state = session.get(SyncState, (ids["AAPL"], "1d"))
            assert aapl_state is not None
            assert aapl_state.last_status == "success"
            assert aapl_state.last_fetched_at is not None

        # The second cycle runs after the configured interval.
        _wait_until(lambda: len(provider.bar_requests) > first_calls, timeout=4.0)
    finally:
        auto_sync.stop()

    assert auto_sync.is_running is False
    calls_after_stop = len(provider.bar_requests)
    time.sleep(1.1)
    assert len(provider.bar_requests) == calls_after_stop


class BlockingProvider(FakeProvider):
    """Provider that blocks inside fetch_bars until released."""

    def __init__(self, bars: list[ProviderBar]) -> None:
        super().__init__(bars=bars)
        self.entered = threading.Event()
        self.release = threading.Event()

    def fetch_bars(
        self,
        provider_symbol: str,
        timeframe: Timeframe,
        start: date | None = None,
    ) -> list[ProviderBar]:
        self.entered.set()
        self.release.wait(timeout=5)
        return super().fetch_bars(provider_symbol, timeframe, start)


def test_concurrent_sync_for_same_instrument_timeframe_is_prevented(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database
    ids = _verify_mappings(factory)
    provider = BlockingProvider([make_bar(date(2024, 1, 2))])
    sync_service = MarketDataSyncService(provider)
    auto_sync = AutoSyncService(factory, sync_service, interval_seconds=60)

    worker = threading.Thread(target=auto_sync.run_cycle)
    worker.start()
    try:
        assert provider.entered.wait(timeout=3)
        with factory() as session, pytest.raises(SyncInProgressError):
            sync_service.sync(session, ids["AAPL"], "1d", refresh=True)
    finally:
        provider.release.set()
        worker.join(timeout=5)
    assert not worker.is_alive()

    # A manual sync works again once the automatic request has finished.
    with factory() as session:
        result = sync_service.sync(session, ids["AAPL"], "1d", refresh=True)
    assert result.cache_hit is False


def test_provider_failure_preserves_previous_data_and_isolates_other_instruments(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database
    ids = _verify_mappings(factory)

    initial_provider = FakeProvider(
        bars=[make_bar(date(2024, 1, 2), close=104.0), make_bar(date(2024, 1, 3), close=105.0)]
    )
    sync_service = MarketDataSyncService(initial_provider)
    with factory() as session:
        sync_service.sync(session, ids["AAPL"], "1d", refresh=True)
        sync_service.sync(session, ids["MSFT"], "1d", refresh=True)

    def failing_factory(symbol: str, timeframe: Timeframe, start: date | None) -> list[ProviderBar]:
        if symbol == "AAPL":
            raise MarketDataProviderError("simulated provider outage")
        return [
            make_bar(
                date(2024, 1, 2), open=200.0, high=202.0, low=199.0, close=200.0, adj_close=200.0
            ),
            make_bar(
                date(2024, 1, 4), open=210.0, high=212.0, low=209.0, close=210.0, adj_close=210.0
            ),
        ]

    provider = FakeProvider(bars_factory=failing_factory)
    auto_sync = AutoSyncService(factory, MarketDataSyncService(provider), interval_seconds=60)
    result = auto_sync.run_cycle()

    assert result.attempted >= 4
    assert result.failed >= 1
    assert result.succeeded >= 1
    assert len(initial_provider.bar_requests) >= 2

    with factory() as session:
        aapl_bars = session.scalars(
            select(OHLCVBar)
            .where(OHLCVBar.instrument_id == ids["AAPL"], OHLCVBar.timeframe == "1d")
            .order_by(OHLCVBar.bar_date)
        ).all()
        assert [bar.close for bar in aapl_bars] == [104.0, 105.0]
        aapl_state = session.get(SyncState, (ids["AAPL"], "1d"))
        assert aapl_state is not None
        assert aapl_state.last_status == "failed"
        assert "simulated provider outage" in (aapl_state.last_error or "")

        msft_state = session.get(SyncState, (ids["MSFT"], "1d"))
        assert msft_state is not None
        assert msft_state.last_status == "success"
        msft_latest = session.scalar(
            select(func.max(OHLCVBar.close)).where(
                OHLCVBar.instrument_id == ids["MSFT"],
                OHLCVBar.timeframe == "1d",
            )
        )
        assert msft_latest == 210.0
