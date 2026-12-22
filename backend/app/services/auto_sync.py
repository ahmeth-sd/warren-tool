"""Lightweight in-process automatic market data synchronization.

The scheduler is a single daemon thread owned by the FastAPI lifespan.  It
reuses ``MarketDataSyncService`` (provider-native intervals, M6 validation,
cache/failure state and per-instrument/timeframe concurrency guard) and avoids
starting a heavyweight scheduler dependency for this single-user SQLite app.

To avoid unnecessary provider requests, each instrument/timeframe is refreshed
only when new provider data can plausibly exist:

* intraday bars: during the exchange's regular session (and once after close
  to finalize the last bar), at most once per timeframe duration;
* daily bars: while the current trading day's bar is still incomplete, or once
  when the stored bar is older than the latest expected trading day;
* weekly/monthly/quarterly bars: at most once per local trading day.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.core.time import utc_now_naive
from app.db.models import Instrument, SyncState
from app.providers.base import Timeframe
from app.services.sync import (
    MarketDataSyncService,
    SyncError,
    SyncInProgressError,
)
from app.timeframes import (
    SUPPORTED_TIMEFRAMES,
    ExchangeSession,
    TimeframeSpec,
    bar_is_complete,
    get_timeframe_spec,
    resolve_exchange_session,
)

DEFAULT_AUTO_SYNC_TIMEFRAMES: tuple[Timeframe, ...] = ("1d", "1wk")
DEFAULT_AUTO_SYNC_INTERVAL_SECONDS = 60
_TIMEFRAME_ORDER = {timeframe: index for index, timeframe in enumerate(SUPPORTED_TIMEFRAMES)}


@dataclass(frozen=True, slots=True)
class AutoSyncCycleResult:
    """Summary of one automatic synchronization cycle."""

    attempted: int
    succeeded: int
    failed: int
    skipped: int


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _resolve_zone(timezone_name: str | None) -> ZoneInfo:
    if timezone_name:
        try:
            return ZoneInfo(timezone_name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return ZoneInfo("UTC")


def _latest_trading_day(session: ExchangeSession, day: date) -> date:
    candidate = day
    for _ in range(370):
        if session.is_trading_day(candidate):
            return candidate
        candidate -= timedelta(days=1)
    return day


def _latest_weekday(day: date) -> date:
    candidate = day
    while candidate.weekday() >= 5:
        candidate -= timedelta(days=1)
    return candidate


def _intraday_due(
    *,
    spec: TimeframeSpec,
    state: SyncState,
    session: ExchangeSession | None,
    local_now: datetime,
    now_utc: datetime,
    last_fetched: datetime,
    interval: timedelta,
) -> bool:
    min_gap = max(spec.duration or timedelta(0), interval)
    if session is None:
        local_fetch_date = last_fetched.astimezone(local_now.tzinfo).date()
        return local_fetch_date < _latest_weekday(local_now.date())

    today = local_now.date()
    if not session.is_trading_day(today):
        return False
    if session.open_time <= local_now.time() < session.close_time:
        return now_utc - last_fetched >= min_gap
    close_utc = session.close_utc(today)
    # Once after the regular session close, fetch the final bar if the last
    # successful fetch happened before the close.
    return now_utc >= close_utc and last_fetched < close_utc


def auto_sync_due(
    instrument: Instrument,
    timeframe: str,
    state: SyncState | None,
    now: datetime,
    *,
    interval: timedelta = timedelta(seconds=DEFAULT_AUTO_SYNC_INTERVAL_SECONDS),
) -> bool:
    """Return whether a provider refresh is justified for this state/clock."""
    if (
        state is None
        or state.last_status != "success"
        or state.last_fetched_at is None
        or state.last_bar_date is None
    ):
        return True
    try:
        spec = get_timeframe_spec(timeframe)
    except ValueError:
        return False

    now_utc = _as_utc(now)
    last_fetched = _as_utc(state.last_fetched_at)
    session = resolve_exchange_session(instrument.exchange)
    zone = session.zone if session is not None else _resolve_zone(instrument.timezone)
    local_now = now_utc.astimezone(zone)
    today = local_now.date()

    if spec.code == "1d":
        expected = (
            _latest_trading_day(session, today) if session is not None else _latest_weekday(today)
        )
        if state.last_bar_date < expected:
            return True
        if state.last_bar_date > expected:
            return False
        return not bar_is_complete(
            "1d",
            state.last_bar_date,
            state.last_bar_timestamp,
            timezone_name=instrument.timezone,
            now=now_utc,
            exchange=instrument.exchange,
        )

    if spec.is_intraday:
        return _intraday_due(
            spec=spec,
            state=state,
            session=session,
            local_now=local_now,
            now_utc=now_utc,
            last_fetched=last_fetched,
            interval=interval,
        )

    # Weekly/monthly/quarterly/5d bars only need a refresh once per local
    # trading day; provider-native period rules still determine completion.
    expected = (
        _latest_trading_day(session, today) if session is not None else _latest_weekday(today)
    )
    local_fetch_date = last_fetched.astimezone(zone).date()
    return local_fetch_date < expected


class AutoSyncService:
    """Periodically sync active instruments in a background daemon thread."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        sync_service: MarketDataSyncService,
        *,
        interval_seconds: int = DEFAULT_AUTO_SYNC_INTERVAL_SECONDS,
        now=utc_now_naive,
        logger: logging.Logger | None = None,
    ) -> None:
        if interval_seconds < 1:
            raise ValueError("interval_seconds must be at least 1")
        self._session_factory = session_factory
        self._sync_service = sync_service
        self.interval_seconds = interval_seconds
        self._now = now
        self._logger = logger or logging.getLogger(__name__)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._state_lock = threading.Lock()
        self.last_cycle_started_at: datetime | None = None
        self.last_cycle_completed_at: datetime | None = None
        self.last_cycle_error: str | None = None
        self.last_cycle_result: AutoSyncCycleResult | None = None

    @property
    def is_running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def start(self) -> None:
        """Start the background loop; the first cycle runs immediately."""
        if self.is_running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="marketscope-auto-sync",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Signal shutdown and wait briefly for the loop to finish."""
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
            if thread.is_alive():
                self._logger.warning(
                    "Auto sync thread did not finish within %.1fs; exiting after current request",
                    timeout,
                )
        self._thread = None

    def _run(self) -> None:
        while not self._stop_event.is_set():
            self.run_cycle()
            if self._stop_event.wait(self.interval_seconds):
                break

    def _collect_candidates(self) -> list[tuple[int, Timeframe]]:
        now = self._now()
        interval = timedelta(seconds=self.interval_seconds)
        provider_name = self._sync_service.provider.name
        with self._session_factory() as session:
            instruments = session.scalars(
                select(Instrument)
                .where(Instrument.is_active.is_(True))
                .options(selectinload(Instrument.provider_mappings))
                .order_by(Instrument.id)
            ).all()
            states_by_instrument: dict[int, dict[str, SyncState]] = {}
            for state in session.scalars(select(SyncState)).all():
                states_by_instrument.setdefault(state.instrument_id, {})[state.timeframe] = state

            candidates: list[tuple[int, Timeframe]] = []
            for instrument in instruments:
                if not any(
                    mapping.provider_name == provider_name and mapping.is_verified
                    for mapping in instrument.provider_mappings
                ):
                    continue
                existing = states_by_instrument.get(instrument.id, {})
                targets = set(DEFAULT_AUTO_SYNC_TIMEFRAMES)
                targets.update(existing)
                ordered = sorted(
                    targets,
                    key=lambda item: _TIMEFRAME_ORDER.get(item, len(_TIMEFRAME_ORDER)),
                )
                for timeframe in ordered:
                    if auto_sync_due(
                        instrument,
                        timeframe,
                        existing.get(timeframe),
                        now,
                        interval=interval,
                    ):
                        candidates.append((instrument.id, timeframe))
            return candidates

    def run_cycle(self) -> AutoSyncCycleResult:
        """Run one isolated sync pass over all due instrument/timeframes."""
        started_at = self._now()
        with self._state_lock:
            self.last_cycle_started_at = started_at
            self.last_cycle_error = None

        attempted = 0
        succeeded = 0
        failed = 0
        skipped = 0
        try:
            candidates = self._collect_candidates()
            for instrument_id, timeframe in candidates:
                if self._stop_event.is_set():
                    break
                attempted += 1
                with self._session_factory() as session:
                    try:
                        result = self._sync_service.sync(
                            session,
                            instrument_id,
                            timeframe,
                            refresh=True,
                        )
                    except SyncInProgressError:
                        skipped += 1
                        self._logger.debug(
                            "Auto sync skipped; sync already running instrument_id=%s timeframe=%s",
                            instrument_id,
                            timeframe,
                        )
                    except SyncError as exc:
                        failed += 1
                        session.rollback()
                        self._logger.warning(
                            "Auto sync failed instrument_id=%s timeframe=%s error=%s",
                            instrument_id,
                            timeframe,
                            exc,
                        )
                    except Exception:
                        failed += 1
                        session.rollback()
                        self._logger.exception(
                            "Auto sync unexpected failure instrument_id=%s timeframe=%s",
                            instrument_id,
                            timeframe,
                        )
                    else:
                        succeeded += 1
                        self._logger.debug(
                            "Auto sync ok instrument_id=%s timeframe=%s inserted=%s updated=%s",
                            instrument_id,
                            timeframe,
                            result.inserted,
                            result.updated,
                        )
        except Exception as exc:
            with self._state_lock:
                self.last_cycle_error = type(exc).__name__
            self._logger.exception("Auto sync cycle failed")

        result_summary = AutoSyncCycleResult(
            attempted=attempted,
            succeeded=succeeded,
            failed=failed,
            skipped=skipped,
        )
        with self._state_lock:
            self.last_cycle_completed_at = self._now()
            self.last_cycle_result = result_summary
        if attempted:
            self._logger.info(
                "Auto sync cycle completed attempted=%s succeeded=%s failed=%s skipped=%s",
                attempted,
                succeeded,
                failed,
                skipped,
            )
        return result_summary


__all__ = [
    "AutoSyncCycleResult",
    "AutoSyncService",
    "DEFAULT_AUTO_SYNC_INTERVAL_SECONDS",
    "DEFAULT_AUTO_SYNC_TIMEFRAMES",
    "auto_sync_due",
]
