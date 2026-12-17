"""Tests for the market data sync service and cache behavior."""

import threading
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.time import utc_now_naive
from app.db.models import Instrument, InstrumentProviderMapping, OHLCVBar, SyncState
from app.providers.base import EmptyProviderDataError, ProviderBar
from app.services.instruments import seed_initial_instruments
from app.services.sync import (
    MarketDataSyncService,
    SyncInProgressError,
    SyncInstrumentInactiveError,
    SyncMappingNotVerifiedError,
    SyncProviderError,
    SyncValidationError,
)
from tests.support import FakeProvider, make_bar


class Clock:
    """Mutable clock for deterministic cache tests."""

    def __init__(self, value: datetime) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value

    def advance(self, **kwargs: float) -> None:
        self.value += timedelta(**kwargs)


@pytest.fixture()
def sync_setup(
    migrated_database: tuple[sessionmaker[Session], str],
) -> tuple[sessionmaker[Session], int]:
    """Seed instruments and verify the AAPL mapping."""
    factory, _ = migrated_database
    with factory() as session:
        seed_initial_instruments(session)
        instrument = session.scalar(select(Instrument).where(Instrument.symbol == "AAPL"))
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
        instrument_id = instrument.id
    return factory, instrument_id


def _bars(factory: sessionmaker[Session]) -> list[OHLCVBar]:
    with factory() as session:
        return list(session.scalars(select(OHLCVBar).order_by(OHLCVBar.bar_date)).all())


def _state(factory: sessionmaker[Session], instrument_id: int) -> SyncState | None:
    with factory() as session:
        return session.get(SyncState, (instrument_id, "1d"))


def test_unverified_mapping_blocks_sync(
    sync_setup: tuple[sessionmaker[Session], int],
) -> None:
    factory, instrument_id = sync_setup
    with factory() as session:
        mapping = session.scalar(
            select(InstrumentProviderMapping).where(
                InstrumentProviderMapping.instrument_id == instrument_id
            )
        )
        assert mapping is not None
        mapping.is_verified = False
        mapping.verified_at = None
        session.commit()

    provider = FakeProvider(bars=[make_bar()])
    service = MarketDataSyncService(provider)

    with factory() as session, pytest.raises(SyncMappingNotVerifiedError):
        service.sync(session, instrument_id, "1d")

    assert provider.bar_requests == []


def test_inactive_instrument_blocks_sync(
    sync_setup: tuple[sessionmaker[Session], int],
) -> None:
    factory, instrument_id = sync_setup
    with factory() as session:
        instrument = session.get(Instrument, instrument_id)
        assert instrument is not None
        instrument.is_active = False
        session.commit()

    service = MarketDataSyncService(FakeProvider(bars=[make_bar()]))

    with factory() as session, pytest.raises(SyncInstrumentInactiveError):
        service.sync(session, instrument_id, "1d")


def test_initial_sync_persists_bars_and_success_state(
    sync_setup: tuple[sessionmaker[Session], int],
) -> None:
    factory, instrument_id = sync_setup
    now = datetime(2024, 1, 10, 12, 0, 0)
    clock = Clock(now)
    provider = FakeProvider(
        bars=[
            make_bar(date(2024, 1, 2)),
            make_bar(date(2024, 1, 3), close=105.0, high=106.0),
        ]
    )
    service = MarketDataSyncService(provider, now=clock)

    with factory() as session:
        result = service.sync(session, instrument_id, "1d")

    assert result.cache_hit is False
    assert result.inserted == 2
    assert result.updated == 0
    assert result.last_bar_date == date(2024, 1, 3)
    assert result.fetched_at == now
    assert provider.bar_requests == [("AAPL", "1d", None)]

    bars = _bars(factory)
    assert [bar.bar_date for bar in bars] == [date(2024, 1, 2), date(2024, 1, 3)]
    assert bars[-1].close == 105.0
    assert bars[-1].source_provider == "yfinance"

    state = _state(factory, instrument_id)
    assert state is not None
    assert state.last_status == "success"
    assert state.last_bar_date == date(2024, 1, 3)
    assert state.last_fetched_at == now
    assert state.last_error is None


def test_incremental_sync_requests_last_bar_date_and_upserts(
    sync_setup: tuple[sessionmaker[Session], int],
) -> None:
    factory, instrument_id = sync_setup
    clock = Clock(datetime(2024, 1, 10, 12, 0, 0))
    initial = FakeProvider(bars=[make_bar(date(2024, 1, 2)), make_bar(date(2024, 1, 3))])
    with factory() as session:
        MarketDataSyncService(initial, now=clock).sync(session, instrument_id, "1d")

    clock.advance(hours=7)
    incremental = FakeProvider(
        bars=[
            make_bar(date(2024, 1, 3), close=110.0, high=111.0),
            make_bar(date(2024, 1, 4), close=112.0, high=113.0),
        ]
    )
    with factory() as session:
        result = MarketDataSyncService(incremental, now=clock).sync(session, instrument_id, "1d")

    assert incremental.bar_requests == [("AAPL", "1d", date(2024, 1, 3))]
    assert result.inserted == 1
    assert result.updated == 1
    bars = _bars(factory)
    assert len(bars) == 3
    assert bars[1].bar_date == date(2024, 1, 3)
    assert bars[1].close == 110.0


def test_cache_hit_skips_provider_and_refresh_bypasses_cache(
    sync_setup: tuple[sessionmaker[Session], int],
) -> None:
    factory, instrument_id = sync_setup
    clock = Clock(datetime(2024, 1, 10, 12, 0, 0))
    initial = FakeProvider(bars=[make_bar(date(2024, 1, 2))])
    with factory() as session:
        MarketDataSyncService(initial, now=clock).sync(session, instrument_id, "1d")

    clock.advance(hours=1)
    cached_provider = FakeProvider(bars=[make_bar(date(2024, 1, 4))])
    service = MarketDataSyncService(cached_provider, now=clock)

    with factory() as session:
        cached = service.sync(session, instrument_id, "1d")
        refreshed = service.sync(session, instrument_id, "1d", refresh=True)

    assert cached.cache_hit is True
    assert cached.inserted == 0
    assert cached_provider.bar_requests == [("AAPL", "1d", date(2024, 1, 2))]
    assert refreshed.cache_hit is False
    assert refreshed.inserted == 1
    assert len(_bars(factory)) == 2


def test_expired_cache_calls_provider(
    sync_setup: tuple[sessionmaker[Session], int],
) -> None:
    factory, instrument_id = sync_setup
    clock = Clock(datetime(2024, 1, 10, 12, 0, 0))
    with factory() as session:
        MarketDataSyncService(FakeProvider(bars=[make_bar(date(2024, 1, 2))]), now=clock).sync(
            session, instrument_id, "1d"
        )

    clock.advance(hours=7)
    provider = FakeProvider(bars=[make_bar(date(2024, 1, 4))])
    with factory() as session:
        result = MarketDataSyncService(provider, now=clock).sync(session, instrument_id, "1d")

    assert result.cache_hit is False
    assert provider.bar_requests == [("AAPL", "1d", date(2024, 1, 2))]


def test_provider_failure_keeps_existing_bars_and_records_state(
    sync_setup: tuple[sessionmaker[Session], int],
) -> None:
    factory, instrument_id = sync_setup
    clock = Clock(datetime(2024, 1, 10, 12, 0, 0))
    with factory() as session:
        MarketDataSyncService(
            FakeProvider(bars=[make_bar(date(2024, 1, 2)), make_bar(date(2024, 1, 3))]),
            now=clock,
        ).sync(session, instrument_id, "1d")
    fetched_at = _state(factory, instrument_id).last_fetched_at  # type: ignore[union-attr]

    clock.advance(hours=7)
    failing = FakeProvider(bar_error=EmptyProviderDataError("no data available"))
    with factory() as session, pytest.raises(SyncProviderError, match="no data"):
        MarketDataSyncService(failing, now=clock).sync(session, instrument_id, "1d")

    assert len(_bars(factory)) == 2
    state = _state(factory, instrument_id)
    assert state is not None
    assert state.last_status == "failed"
    assert state.last_error is not None and "no data" in state.last_error
    assert state.last_fetched_at == fetched_at

    clock.advance(hours=7)
    recovering = FakeProvider(bars=[make_bar(date(2024, 1, 4))])
    with factory() as session:
        result = MarketDataSyncService(recovering, now=clock).sync(session, instrument_id, "1d")

    assert result.inserted == 1
    state = _state(factory, instrument_id)
    assert state is not None
    assert state.last_status == "success"
    assert state.last_error is None


def test_invalid_provider_bars_are_rejected_without_writes(
    sync_setup: tuple[sessionmaker[Session], int],
) -> None:
    factory, instrument_id = sync_setup
    clock = Clock(datetime(2024, 1, 10, 12, 0, 0))
    with factory() as session:
        MarketDataSyncService(FakeProvider(bars=[make_bar(date(2024, 1, 2))]), now=clock).sync(
            session, instrument_id, "1d"
        )

    clock.advance(hours=7)
    invalid = FakeProvider(bars=[make_bar(date(2024, 1, 4), high=90.0, low=100.0)])
    with factory() as session, pytest.raises(SyncValidationError):
        MarketDataSyncService(invalid, now=clock).sync(session, instrument_id, "1d")

    assert len(_bars(factory)) == 1
    state = _state(factory, instrument_id)
    assert state is not None
    assert state.last_status == "failed"


def test_isolated_malformed_provider_bars_are_skipped_and_noted(
    sync_setup: tuple[sessionmaker[Session], int],
) -> None:
    factory, instrument_id = sync_setup
    provider = FakeProvider(
        bars=[
            make_bar(date(2024, 1, 2)),
            make_bar(date(2024, 1, 3), high=90.0, low=100.0),
            make_bar(date(2024, 1, 4)),
        ]
    )

    with factory() as session:
        result = MarketDataSyncService(provider).sync(session, instrument_id, "1d")

    assert result.inserted == 2
    assert [bar.bar_date for bar in _bars(factory)] == [date(2024, 1, 2), date(2024, 1, 4)]
    assert result.data_delay_note is not None
    assert "skipped 1 malformed provider bar" in result.data_delay_note
    state = _state(factory, instrument_id)
    assert state is not None
    assert state.last_status == "success"
    assert state.data_delay_note is not None
    assert "skipped 1 malformed provider bar" in state.data_delay_note


def test_duplicate_provider_dates_keep_last_value(
    sync_setup: tuple[sessionmaker[Session], int],
) -> None:
    factory, instrument_id = sync_setup
    provider = FakeProvider(
        bars=[
            make_bar(date(2024, 1, 3), close=100.0, high=101.0),
            make_bar(date(2024, 1, 3), close=105.0, high=106.0),
        ]
    )

    with factory() as session:
        result = MarketDataSyncService(provider).sync(session, instrument_id, "1d")

    assert result.inserted == 1
    bars = _bars(factory)
    assert len(bars) == 1
    assert bars[0].close == 105.0


def test_conflicting_sync_is_rejected(
    sync_setup: tuple[sessionmaker[Session], int],
) -> None:
    factory, instrument_id = sync_setup
    entered = threading.Event()
    release = threading.Event()

    def blocking_bars(
        _symbol: str,
        _timeframe: str,
        _start: date | None,
    ) -> list[ProviderBar]:
        entered.set()
        release.wait(timeout=5)
        return [make_bar(date(2024, 1, 2))]

    provider = FakeProvider(bars_factory=blocking_bars)
    service = MarketDataSyncService(provider)
    errors: list[Exception] = []

    def run_first_sync() -> None:
        try:
            with factory() as session:
                service.sync(session, instrument_id, "1d")
        except Exception as exc:  # pragma: no cover - only on failure
            errors.append(exc)

    worker = threading.Thread(target=run_first_sync)
    worker.start()
    try:
        assert entered.wait(timeout=5)
        with factory() as session, pytest.raises(SyncInProgressError):
            service.sync(session, instrument_id, "1d")
    finally:
        release.set()
        worker.join(timeout=5)

    assert errors == []
    assert len(_bars(factory)) == 1


def test_sync_state_counts_bars_per_timeframe(
    sync_setup: tuple[sessionmaker[Session], int],
) -> None:
    factory, instrument_id = sync_setup
    daily = FakeProvider(bars=[make_bar(date(2024, 1, 2))])
    weekly = FakeProvider(bars_by_timeframe={"1d": [], "1wk": [make_bar(date(2024, 1, 5))]})

    with factory() as session:
        MarketDataSyncService(daily).sync(session, instrument_id, "1d")
        MarketDataSyncService(weekly).sync(session, instrument_id, "1wk")

    with factory() as session:
        assert session.scalar(select(func.count()).select_from(OHLCVBar)) == 2
        daily_state = session.get(SyncState, (instrument_id, "1d"))
        weekly_state = session.get(SyncState, (instrument_id, "1wk"))
        assert daily_state is not None and daily_state.last_bar_date == date(2024, 1, 2)
        assert weekly_state is not None and weekly_state.last_bar_date == date(2024, 1, 5)


def test_hourly_sync_stores_provider_timestamps_and_separate_state(
    sync_setup: tuple[sessionmaker[Session], int],
) -> None:
    factory, instrument_id = sync_setup
    new_york = timezone(timedelta(hours=-5))
    clock = Clock(datetime(2024, 1, 2, 16, 0))
    provider = FakeProvider(
        bars=[
            make_bar(
                date(2024, 1, 2),
                close=100.0,
                bar_timestamp=datetime(2024, 1, 2, 9, 30, tzinfo=new_york),
            ),
            make_bar(
                date(2024, 1, 2),
                close=101.0,
                high=106.0,
                bar_timestamp=datetime(2024, 1, 2, 10, 30, tzinfo=new_york),
            ),
        ]
    )

    with factory() as session:
        result = MarketDataSyncService(provider, now=clock).sync(session, instrument_id, "1h")

    assert result.inserted == 2
    assert result.updated == 0
    assert result.last_bar_date == date(2024, 1, 2)
    assert result.last_bar_timestamp == "2024-01-02T10:30:00-05:00"
    # Last bar ends at 16:30 UTC, so it is still in progress at 16:00 UTC.
    assert result.last_bar_complete is False
    assert "Intraday" in (result.data_delay_note or "")

    with factory() as session:
        rows = list(
            session.scalars(
                select(OHLCVBar).where(OHLCVBar.timeframe == "1h").order_by(OHLCVBar.bar_timestamp)
            ).all()
        )
        assert [row.bar_timestamp for row in rows] == [
            "2024-01-02T09:30:00-05:00",
            "2024-01-02T10:30:00-05:00",
        ]
        assert [row.bar_date for row in rows] == [date(2024, 1, 2), date(2024, 1, 2)]
        assert [row.close for row in rows] == [100.0, 101.0]
        hourly_state = session.get(SyncState, (instrument_id, "1h"))
        assert hourly_state is not None
        assert hourly_state.last_bar_timestamp == "2024-01-02T10:30:00-05:00"
        assert hourly_state.last_status == "success"
        assert session.get(SyncState, (instrument_id, "1d")) is None

    # Daily sync keeps its own bars and SyncState; hourly rows are untouched.
    daily_provider = FakeProvider(bars=[make_bar(date(2024, 1, 2), close=102.0)])
    with factory() as session:
        daily_result = MarketDataSyncService(daily_provider, now=clock).sync(
            session, instrument_id, "1d"
        )
        daily_state = session.get(SyncState, (instrument_id, "1d"))
        hourly_state = session.get(SyncState, (instrument_id, "1h"))

    assert daily_result.inserted == 1
    assert daily_provider.bar_requests == [("AAPL", "1d", None)]
    assert daily_state is not None and daily_state.last_bar_timestamp is None
    assert hourly_state is not None and hourly_state.last_bar_date == date(2024, 1, 2)
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(OHLCVBar)) == 3


def test_hourly_incremental_overlap_updates_incomplete_bar_and_inserts_new(
    sync_setup: tuple[sessionmaker[Session], int],
) -> None:
    factory, instrument_id = sync_setup
    new_york = timezone(timedelta(hours=-5))
    clock = Clock(datetime(2024, 1, 2, 16, 0))
    first_provider = FakeProvider(
        bars=[
            make_bar(
                date(2024, 1, 2),
                close=100.0,
                bar_timestamp=datetime(2024, 1, 2, 9, 30, tzinfo=new_york),
            ),
            make_bar(
                date(2024, 1, 2),
                close=101.0,
                high=106.0,
                bar_timestamp=datetime(2024, 1, 2, 10, 30, tzinfo=new_york),
            ),
        ]
    )
    with factory() as session:
        MarketDataSyncService(first_provider, now=clock).sync(session, instrument_id, "1h")

    clock.advance(hours=7)
    incremental_provider = FakeProvider(
        bars=[
            make_bar(
                date(2024, 1, 2),
                close=102.0,
                high=107.0,
                bar_timestamp=datetime(2024, 1, 2, 10, 30, tzinfo=new_york),
            ),
            make_bar(
                date(2024, 1, 2),
                close=103.0,
                high=108.0,
                bar_timestamp=datetime(2024, 1, 2, 11, 30, tzinfo=new_york),
            ),
        ]
    )
    with factory() as session:
        result = MarketDataSyncService(incremental_provider, now=clock).sync(
            session, instrument_id, "1h"
        )

    assert incremental_provider.bar_requests == [("AAPL", "1h", date(2024, 1, 2))]
    assert result.inserted == 1
    assert result.updated == 1
    assert result.last_bar_timestamp == "2024-01-02T11:30:00-05:00"
    assert result.last_bar_complete is True
    with factory() as session:
        rows = list(
            session.scalars(
                select(OHLCVBar).where(OHLCVBar.timeframe == "1h").order_by(OHLCVBar.bar_timestamp)
            ).all()
        )
        assert [row.bar_timestamp for row in rows] == [
            "2024-01-02T09:30:00-05:00",
            "2024-01-02T10:30:00-05:00",
            "2024-01-02T11:30:00-05:00",
        ]
        assert rows[1].close == 102.0
        assert rows[2].close == 103.0
        state = session.get(SyncState, (instrument_id, "1h"))
        assert state is not None
        assert state.last_bar_timestamp == "2024-01-02T11:30:00-05:00"


def test_large_hourly_sync_is_chunked_and_persists_all_bars(
    sync_setup: tuple[sessionmaker[Session], int],
) -> None:
    factory, instrument_id = sync_setup
    new_york = timezone(timedelta(hours=-5))
    start = datetime(2024, 1, 2, 9, 30, tzinfo=new_york)
    provider = FakeProvider(
        bars=[
            make_bar(
                (start + timedelta(hours=i)).date(),
                bar_timestamp=start + timedelta(hours=i),
            )
            for i in range(250)
        ]
    )

    with factory() as session:
        result = MarketDataSyncService(provider).sync(session, instrument_id, "1h")

    assert result.inserted == 250
    assert result.updated == 0
    with factory() as session:
        count = session.scalar(
            select(func.count()).select_from(OHLCVBar).where(OHLCVBar.timeframe == "1h")
        )
    assert count == 250


def test_weekly_resync_replaces_retimed_current_week_bar(
    sync_setup: tuple[sessionmaker[Session], int],
) -> None:
    factory, instrument_id = sync_setup
    clock = Clock(datetime(2024, 1, 4, 12, 0, 0))
    first = FakeProvider(bars=[make_bar(date(2024, 1, 4), close=100.0, high=101.0)])
    with factory() as session:
        MarketDataSyncService(first, now=clock).sync(session, instrument_id, "1wk")

    clock.advance(hours=7)
    second = FakeProvider(bars=[make_bar(date(2024, 1, 5), close=101.0, high=102.0)])
    with factory() as session:
        result = MarketDataSyncService(second, now=clock).sync(session, instrument_id, "1wk")

    assert second.bar_requests == [("AAPL", "1wk", date(2024, 1, 4))]
    assert result.last_bar_date == date(2024, 1, 5)
    with factory() as session:
        rows = list(session.scalars(select(OHLCVBar).where(OHLCVBar.timeframe == "1wk")).all())
    assert len(rows) == 1
    assert rows[0].bar_date == date(2024, 1, 5)
    assert rows[0].bar_timestamp == "2024-01-05"
    assert rows[0].close == 101.0


def test_unsupported_timeframe_is_rejected_without_provider_call(
    sync_setup: tuple[sessionmaker[Session], int],
) -> None:
    factory, instrument_id = sync_setup
    provider = FakeProvider(bars=[make_bar()])
    service = MarketDataSyncService(provider)

    with factory() as session, pytest.raises(SyncValidationError, match="Unsupported timeframe"):
        service.sync(session, instrument_id, "4h")  # type: ignore[arg-type]

    assert provider.bar_requests == []
