"""Market data synchronization and cache orchestration."""

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import exists, func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.core.time import utc_now_naive
from app.db.models import Instrument, InstrumentProviderMapping, OHLCVBar, SyncState
from app.providers.base import (
    MarketDataProvider,
    MarketDataProviderError,
    ProviderBar,
    Timeframe,
)
from app.services.normalization import BarNormalizationError, normalize_bars

DATA_DELAY_NOTE = "End-of-day data may be delayed."
DEFAULT_TTL = timedelta(hours=6)

_ACTIVE_SYNCS: set[tuple[int, Timeframe]] = set()
_ACTIVE_LOCK = threading.Lock()


class SyncError(Exception):
    """Base error for sync requests."""


class SyncInstrumentNotFoundError(SyncError):
    """Raised when the requested instrument does not exist."""


class SyncInstrumentInactiveError(SyncError):
    """Raised when the instrument is not active."""


class SyncMappingNotVerifiedError(SyncError):
    """Raised when no verified provider mapping is available."""


class SyncInProgressError(SyncError):
    """Raised when a sync is already running for the same instrument/timeframe."""


class SyncValidationError(SyncError):
    """Raised when provider bars fail application validation."""


class SyncProviderError(SyncError):
    """Raised when the provider cannot return usable data."""


@dataclass(frozen=True, slots=True)
class SyncResult:
    """Outcome of a sync or cache hit."""

    instrument_id: int
    timeframe: Timeframe
    provider_name: str
    provider_symbol: str
    inserted: int
    updated: int
    last_bar_date: date | None
    fetched_at: datetime | None
    cache_hit: bool
    data_delay_note: str | None


@contextmanager
def _sync_guard(key: tuple[int, Timeframe]) -> Iterator[None]:
    with _ACTIVE_LOCK:
        if key in _ACTIVE_SYNCS:
            raise SyncInProgressError(
                f"Sync already in progress for instrument {key[0]} ({key[1]})"
            )
        _ACTIVE_SYNCS.add(key)
    try:
        yield
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE_SYNCS.discard(key)


class MarketDataSyncService:
    """Fetch, validate, cache, and persist OHLCV bars for one instrument."""

    def __init__(
        self,
        provider: MarketDataProvider,
        ttl: timedelta = DEFAULT_TTL,
        now: Callable[[], datetime] = utc_now_naive,
    ) -> None:
        self.provider = provider
        self.ttl = ttl
        self._now = now

    def sync(
        self,
        session: Session,
        instrument_id: int,
        timeframe: Timeframe,
        refresh: bool = False,
    ) -> SyncResult:
        """Synchronize one instrument/timeframe, honoring the cache unless refreshed."""
        key = (instrument_id, timeframe)
        with _sync_guard(key):
            instrument = session.get(Instrument, instrument_id)
            if instrument is None:
                raise SyncInstrumentNotFoundError(f"Instrument {instrument_id} not found")
            if not instrument.is_active:
                raise SyncInstrumentInactiveError(f"Instrument {instrument_id} is inactive")

            mapping = session.scalar(
                select(InstrumentProviderMapping).where(
                    InstrumentProviderMapping.instrument_id == instrument_id,
                    InstrumentProviderMapping.provider_name == self.provider.name,
                )
            )
            if mapping is None or not mapping.is_verified:
                raise SyncMappingNotVerifiedError(
                    f"Instrument {instrument_id} has no verified {self.provider.name} mapping"
                )

            now = self._now()
            state = session.get(SyncState, key)
            if not refresh and self._cache_is_valid(session, state, now):
                return SyncResult(
                    instrument_id=instrument_id,
                    timeframe=timeframe,
                    provider_name=self.provider.name,
                    provider_symbol=mapping.provider_symbol,
                    inserted=0,
                    updated=0,
                    last_bar_date=state.last_bar_date if state else None,
                    fetched_at=state.last_fetched_at if state else None,
                    cache_hit=True,
                    data_delay_note=state.data_delay_note if state else DATA_DELAY_NOTE,
                )

            start = self._incremental_start(session, instrument_id, timeframe, state)
            try:
                raw_bars = self.provider.fetch_bars(
                    mapping.provider_symbol,
                    timeframe,
                    start=start,
                )
            except MarketDataProviderError as exc:
                self._record_failure(session, key, str(exc))
                raise SyncProviderError(str(exc)) from exc

            try:
                bars = normalize_bars(raw_bars)
            except BarNormalizationError as exc:
                self._record_failure(session, key, str(exc))
                raise SyncValidationError(str(exc)) from exc

            inserted, updated = self._upsert_bars(session, instrument_id, timeframe, bars, now)
            last_bar_date = bars[-1].bar_date
            self._record_success(session, key, last_bar_date, now)
            session.commit()

            return SyncResult(
                instrument_id=instrument_id,
                timeframe=timeframe,
                provider_name=self.provider.name,
                provider_symbol=mapping.provider_symbol,
                inserted=inserted,
                updated=updated,
                last_bar_date=last_bar_date,
                fetched_at=now,
                cache_hit=False,
                data_delay_note=DATA_DELAY_NOTE,
            )

    def cache_valid(
        self,
        session: Session,
        instrument_id: int,
        timeframe: Timeframe,
    ) -> bool:
        """Return whether cached bars are fresh enough to avoid a provider call."""
        state = session.get(SyncState, (instrument_id, timeframe))
        return self._cache_is_valid(session, state, self._now())

    def _cache_is_valid(
        self,
        session: Session,
        state: SyncState | None,
        now: datetime,
    ) -> bool:
        if state is None or state.last_status != "success" or state.last_fetched_at is None:
            return False
        if now - state.last_fetched_at >= self.ttl:
            return False
        has_bars = session.scalar(
            select(
                exists().where(
                    OHLCVBar.instrument_id == state.instrument_id,
                    OHLCVBar.timeframe == state.timeframe,
                )
            )
        )
        return bool(has_bars)

    def _incremental_start(
        self,
        session: Session,
        instrument_id: int,
        timeframe: Timeframe,
        state: SyncState | None,
    ) -> date | None:
        if state is not None and state.last_bar_date is not None:
            return state.last_bar_date
        return session.scalar(
            select(func.max(OHLCVBar.bar_date)).where(
                OHLCVBar.instrument_id == instrument_id,
                OHLCVBar.timeframe == timeframe,
            )
        )

    def _upsert_bars(
        self,
        session: Session,
        instrument_id: int,
        timeframe: Timeframe,
        bars: list[ProviderBar],
        fetched_at: datetime,
    ) -> tuple[int, int]:
        existing_dates = set(
            session.scalars(
                select(OHLCVBar.bar_date).where(
                    OHLCVBar.instrument_id == instrument_id,
                    OHLCVBar.timeframe == timeframe,
                )
            ).all()
        )
        rows = [
            {
                "instrument_id": instrument_id,
                "timeframe": timeframe,
                "bar_date": bar.bar_date,
                "open": bar.open,
                "high": bar.high,
                "low": bar.low,
                "close": bar.close,
                "adj_close": bar.adj_close,
                "volume": bar.volume,
                "source_provider": self.provider.name,
                "fetched_at": fetched_at,
            }
            for bar in bars
        ]
        statement = sqlite_insert(OHLCVBar).values(rows)
        statement = statement.on_conflict_do_update(
            index_elements=["instrument_id", "timeframe", "bar_date"],
            set_={
                "open": statement.excluded.open,
                "high": statement.excluded.high,
                "low": statement.excluded.low,
                "close": statement.excluded.close,
                "adj_close": statement.excluded.adj_close,
                "volume": statement.excluded.volume,
                "source_provider": statement.excluded.source_provider,
                "fetched_at": statement.excluded.fetched_at,
            },
        )
        session.execute(statement)

        inserted = sum(1 for bar in bars if bar.bar_date not in existing_dates)
        return inserted, len(bars) - inserted

    def _record_success(
        self,
        session: Session,
        key: tuple[int, Timeframe],
        last_bar_date: date,
        fetched_at: datetime,
    ) -> None:
        state = session.get(SyncState, key)
        if state is None:
            state = SyncState(instrument_id=key[0], timeframe=key[1])
            session.add(state)
        state.last_fetched_at = fetched_at
        state.last_bar_date = last_bar_date
        state.last_status = "success"
        state.last_error = None
        state.data_delay_note = DATA_DELAY_NOTE

    def _record_failure(
        self,
        session: Session,
        key: tuple[int, Timeframe],
        message: str,
    ) -> None:
        session.rollback()
        state = session.get(SyncState, key)
        if state is None:
            state = SyncState(instrument_id=key[0], timeframe=key[1])
            session.add(state)
        state.last_status = "failed"
        state.last_error = message[:1000]
        session.commit()
