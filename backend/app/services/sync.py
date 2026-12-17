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
from app.services.normalization import (
    MAX_SKIPPED_INVALID_BARS,
    BarNormalizationError,
    normalize_bars_report,
)
from app.timeframes import (
    bar_is_complete,
    bar_storage_key,
    get_timeframe_spec,
)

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
    last_bar_timestamp: str | None = None
    last_bar_complete: bool | None = None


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
    """Fetch, validate, cache, and persist OHLCV bars for one instrument/timeframe."""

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

            try:
                spec = get_timeframe_spec(timeframe)
            except ValueError as exc:
                raise SyncValidationError(str(exc)) from exc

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
                assert state is not None
                return SyncResult(
                    instrument_id=instrument_id,
                    timeframe=timeframe,
                    provider_name=self.provider.name,
                    provider_symbol=mapping.provider_symbol,
                    inserted=0,
                    updated=0,
                    last_bar_date=state.last_bar_date,
                    fetched_at=state.last_fetched_at,
                    cache_hit=True,
                    data_delay_note=state.data_delay_note or spec.data_delay_note,
                    last_bar_timestamp=state.last_bar_timestamp,
                    last_bar_complete=(
                        bar_is_complete(
                            timeframe,
                            state.last_bar_date,
                            state.last_bar_timestamp,
                            timezone_name=instrument.timezone,
                            now=now,
                            exchange=instrument.exchange,
                        )
                        if state.last_bar_date is not None
                        else None
                    ),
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
                report = normalize_bars_report(
                    raw_bars,
                    max_invalid=MAX_SKIPPED_INVALID_BARS,
                )
            except BarNormalizationError as exc:
                self._record_failure(session, key, str(exc))
                raise SyncValidationError(str(exc)) from exc
            bars = report.bars
            data_delay_note = spec.data_delay_note
            if report.skipped:
                data_delay_note = (
                    f"{spec.data_delay_note} "
                    f"Data quality: skipped {len(report.skipped)} malformed provider bar(s)."
                )

            self._delete_superseded_weekly_bars(session, instrument_id, timeframe, bars)
            inserted, updated = self._upsert_bars(session, instrument_id, timeframe, bars, now)
            last_bar = bars[-1]
            last_bar_timestamp = (
                last_bar.bar_timestamp.isoformat() if last_bar.bar_timestamp is not None else None
            )
            self._record_success(session, key, last_bar, now, data_delay_note=data_delay_note)
            session.commit()

            return SyncResult(
                instrument_id=instrument_id,
                timeframe=timeframe,
                provider_name=self.provider.name,
                provider_symbol=mapping.provider_symbol,
                inserted=inserted,
                updated=updated,
                last_bar_date=last_bar.bar_date,
                fetched_at=now,
                cache_hit=False,
                data_delay_note=data_delay_note,
                last_bar_timestamp=last_bar_timestamp,
                last_bar_complete=bar_is_complete(
                    timeframe,
                    last_bar.bar_date,
                    last_bar.bar_timestamp,
                    timezone_name=instrument.timezone,
                    now=now,
                    exchange=instrument.exchange,
                ),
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
        """Return the overlap start date (local date for intraday bars).

        Re-requesting the last stored local date refetches the last bar so an
        incomplete intraday/candle bar is updated; upsert deduplicates by the
        provider timestamp/date.
        """
        if state is not None and state.last_bar_date is not None:
            return state.last_bar_date
        return session.scalar(
            select(func.max(OHLCVBar.bar_date)).where(
                OHLCVBar.instrument_id == instrument_id,
                OHLCVBar.timeframe == timeframe,
            )
        )

    def _delete_superseded_weekly_bars(
        self,
        session: Session,
        instrument_id: int,
        timeframe: Timeframe,
        bars: list[ProviderBar],
    ) -> None:
        """Remove stale retimed copies of the same provider weekly bar.

        Yahoo weekly bars are retimed to the last actual trading day of the
        ISO week, so the current week's bar date advances day by day until
        Friday.  Without this cleanup, mid-week syncs on consecutive days
        would leave one stored bar per weekday for a single provider week.
        Only rows for weeks present in the incoming fetch are superseded;
        provider OHLCV values themselves are never altered.
        """
        if timeframe != "1wk" or not bars:
            return
        incoming_keys = {bar_storage_key(bar.bar_date, bar.bar_timestamp) for bar in bars}
        incoming_weeks = {
            (bar.bar_date.isocalendar().year, bar.bar_date.isocalendar().week) for bar in bars
        }
        rows = session.scalars(
            select(OHLCVBar).where(
                OHLCVBar.instrument_id == instrument_id,
                OHLCVBar.timeframe == timeframe,
            )
        ).all()
        removed = False
        for row in rows:
            iso = row.bar_date.isocalendar()
            if (iso.year, iso.week) in incoming_weeks and row.bar_timestamp not in incoming_keys:
                session.delete(row)
                removed = True
        if removed:
            session.flush()

    def _upsert_bars(
        self,
        session: Session,
        instrument_id: int,
        timeframe: Timeframe,
        bars: list[ProviderBar],
        fetched_at: datetime,
    ) -> tuple[int, int]:
        existing_keys = set(
            session.scalars(
                select(OHLCVBar.bar_timestamp).where(
                    OHLCVBar.instrument_id == instrument_id,
                    OHLCVBar.timeframe == timeframe,
                )
            ).all()
        )
        rows = [
            {
                "instrument_id": instrument_id,
                "timeframe": timeframe,
                "bar_timestamp": bar_storage_key(bar.bar_date, bar.bar_timestamp),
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
        # SQLite limits bound variables per statement (999 on older builds);
        # each row binds 12 values, so chunk well below that limit.  Real
        # intraday histories (thousands of bars) otherwise fail to persist.
        chunk_size = 80
        for offset in range(0, len(rows), chunk_size):
            chunk = rows[offset : offset + chunk_size]
            statement = sqlite_insert(OHLCVBar).values(chunk)
            statement = statement.on_conflict_do_update(
                index_elements=["instrument_id", "timeframe", "bar_timestamp"],
                set_={
                    "bar_date": statement.excluded.bar_date,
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

        keys = [row["bar_timestamp"] for row in rows]
        inserted = sum(1 for key in keys if key not in existing_keys)
        return inserted, len(rows) - inserted

    def _record_success(
        self,
        session: Session,
        key: tuple[int, Timeframe],
        last_bar: ProviderBar,
        fetched_at: datetime,
        *,
        data_delay_note: str | None = None,
    ) -> None:
        state = session.get(SyncState, key)
        if state is None:
            state = SyncState(instrument_id=key[0], timeframe=key[1])
            session.add(state)
        spec = get_timeframe_spec(key[1])
        state.last_fetched_at = fetched_at
        state.last_bar_date = last_bar.bar_date
        state.last_bar_timestamp = (
            last_bar.bar_timestamp.isoformat() if last_bar.bar_timestamp is not None else None
        )
        state.last_status = "success"
        state.last_error = None
        state.data_delay_note = data_delay_note or spec.data_delay_note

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
