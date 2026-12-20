"""Read-side technical analysis service over stored OHLCV bars.

This service only reads persisted bars (``adj_close`` is ignored, per D-001).
It never calls a market-data provider or the sync service, so an analysis
request cannot trigger network access or mutation.

The public analysis endpoint uses ``1d`` bars as before; the M4.1 AI report
flow builds separate ``1d`` (short-term) and ``1wk`` (medium/long-term)
snapshots, never mixing their indicators.  Chart data and timeframe
availability can be read for any supported provider-native timeframe;
indicators and support/resistance are always computed from the selected
timeframe's own stored bars.  Analysis and AI snapshots use complete bars
only, while chart payloads include all stored bars and explicitly flag an
unfinished last bar.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis.chart_data import ChartDataSnapshot, build_chart_data
from app.analysis.indicators import DailyBar
from app.analysis.snapshot import (
    InstrumentIdentity,
    SnapshotTimeframe,
    TechnicalAnalysisSnapshot,
    build_snapshot,
)
from app.analysis.support_resistance import (
    PivotClusterSupportResistanceDetector,
    SupportResistanceConfig,
    SupportResistanceDetector,
)
from app.core.time import utc_now_naive
from app.db.models import Instrument, OHLCVBar, SyncState
from app.timeframes import (
    TIMEFRAME_SPECS,
    Timeframe,
    bar_is_complete,
    get_timeframe_spec,
    parse_stored_timestamp,
)


class AnalysisError(Exception):
    """Base error for analysis requests."""


class AnalysisInstrumentNotFoundError(AnalysisError):
    """Raised when the requested instrument does not exist."""


class AnalysisValidationError(AnalysisError, ValueError):
    """Raised when stored bars fail analysis input validation.

    Only reachable when persisted data was corrupted/bypassed the ingestion
    guards; the normal sync path can never store such bars.
    """


@dataclass(frozen=True, slots=True)
class TimeframeAvailability:
    """Metadata for one timeframe that currently has stored bars."""

    timeframe: Timeframe
    label: str
    is_intraday: bool
    bar_count: int
    first_bar_date: date | None
    first_bar_timestamp: datetime | None
    as_of_bar_date: date | None
    as_of_bar_timestamp: datetime | None
    last_bar_complete: bool | None
    incomplete_bar_count: int
    timezone: str
    data_delay_note: str | None


class TechnicalAnalysisService:
    """Build analysis snapshots from stored bars for one instrument."""

    def __init__(
        self,
        detector: SupportResistanceDetector | None = None,
        *,
        support_resistance_config: SupportResistanceConfig | None = None,
        now: Callable[[], datetime] = utc_now_naive,
    ) -> None:
        if support_resistance_config is not None:
            self._config = support_resistance_config
        elif isinstance(detector, PivotClusterSupportResistanceDetector):
            self._config = detector.config
        else:
            self._config = SupportResistanceConfig()
        self._detector: SupportResistanceDetector = detector or (
            PivotClusterSupportResistanceDetector(self._config)
        )
        self._now = now

    def snapshot_for_instrument(
        self,
        session: Session,
        instrument_id: int,
        *,
        timeframe: SnapshotTimeframe = "1d",
    ) -> TechnicalAnalysisSnapshot:
        """Return the latest complete-bar snapshot for one instrument/timeframe.

        The public analysis endpoint and existing callers default to ``1d``.
        M4.1 AI reports request ``1wk`` separately for the medium/long-term
        view.  Stored bars that are still in progress at request time are
        excluded from the snapshot and counted in the additive metadata.
        """
        if timeframe not in ("1d", "1wk"):
            raise AnalysisValidationError(f"Unsupported snapshot timeframe: {timeframe}")
        instrument = session.get(Instrument, instrument_id)
        if instrument is None:
            raise AnalysisInstrumentNotFoundError(f"Instrument {instrument_id} not found")

        now = self._now()
        rows = self._query_rows(session, instrument_id, timeframe)
        state = session.get(SyncState, (instrument_id, timeframe))
        return self.snapshot_from_rows(
            instrument,
            rows,
            timeframe,
            data_delay_note=state.data_delay_note if state is not None else None,
            now=now,
        )

    def snapshot_from_rows(
        self,
        instrument: Instrument,
        rows: Sequence[OHLCVBar],
        timeframe: SnapshotTimeframe = "1d",
        *,
        data_delay_note: str | None = None,
        now: datetime | None = None,
    ) -> TechnicalAnalysisSnapshot:
        """Build one complete-bar snapshot from preloaded, ordered rows.

        Used by the dashboard bulk service to avoid per-instrument queries while
        preserving the exact completeness, validation, and calculation rules of
        ``snapshot_for_instrument``.  ``rows`` must be ascending by
        ``bar_date``/``bar_timestamp``.
        """
        if timeframe not in ("1d", "1wk"):
            raise AnalysisValidationError(f"Unsupported snapshot timeframe: {timeframe}")
        effective_now = now or self._now()
        bars = self._build_bars(
            list(rows),
            timeframe,
            timezone_name=instrument.timezone,
            exchange_name=instrument.exchange,
            now=effective_now,
            error_label=timeframe,
        )
        complete_bars = [bar for bar in bars if bar.is_complete]
        excluded_count = len(bars) - len(complete_bars)
        return build_snapshot(
            InstrumentIdentity(
                instrument_id=instrument.id,
                symbol=instrument.symbol,
                exchange=instrument.exchange,
                currency=instrument.currency,
            ),
            complete_bars,
            source_provider=rows[-1].source_provider if rows else None,
            data_delay_note=data_delay_note,
            generated_at=effective_now,
            detector=self._detector,
            support_resistance_config=self._config,
            excluded_incomplete_bars=excluded_count,
            last_bar_complete=bars[-1].is_complete if bars else None,
            timeframe=timeframe,
        )

    def chart_data_for_instrument(
        self,
        session: Session,
        instrument_id: int,
        timeframe: Timeframe,
        limit: int,
    ) -> ChartDataSnapshot:
        """Return aligned chart series for one instrument/timeframe.

        Indicators are computed over the full stored history for
        ``timeframe`` and then sliced to the newest ``limit`` bars.  All
        stored bars are returned with per-bar completeness flags; the response
        also carries top-level metadata for the last/incomplete bars.  Like
        the snapshot service, this is read-only: no provider call and no write.
        """
        instrument = session.get(Instrument, instrument_id)
        if instrument is None:
            raise AnalysisInstrumentNotFoundError(f"Instrument {instrument_id} not found")

        spec = get_timeframe_spec(timeframe)
        now = self._now()
        rows = self._query_rows(session, instrument_id, timeframe)
        bars = self._build_bars(
            rows,
            timeframe,
            timezone_name=instrument.timezone,
            exchange_name=instrument.exchange,
            now=now,
            error_label=timeframe,
        )
        state = session.get(SyncState, (instrument_id, timeframe))
        return build_chart_data(
            InstrumentIdentity(
                instrument_id=instrument.id,
                symbol=instrument.symbol,
                exchange=instrument.exchange,
                currency=instrument.currency,
            ),
            bars,
            timeframe=timeframe,
            limit=limit,
            source_provider=rows[-1].source_provider if rows else None,
            data_delay_note=state.data_delay_note if state is not None else None,
            timezone_name=instrument.timezone,
            is_intraday=spec.is_intraday,
            detector=self._detector,
            support_resistance_config=self._config,
        )

    def available_timeframes_for_instrument(
        self, session: Session, instrument_id: int
    ) -> list[TimeframeAvailability]:
        """Return metadata for every timeframe with stored bars."""
        instrument = session.get(Instrument, instrument_id)
        if instrument is None:
            raise AnalysisInstrumentNotFoundError(f"Instrument {instrument_id} not found")

        now = self._now()
        rows = session.execute(
            select(
                OHLCVBar.timeframe,
                OHLCVBar.bar_date,
                OHLCVBar.bar_timestamp,
            )
            .where(OHLCVBar.instrument_id == instrument_id)
            .order_by(OHLCVBar.bar_date.asc(), OHLCVBar.bar_timestamp.asc())
        ).all()

        grouped: dict[str, list[tuple[date, str]]] = {}
        for timeframe, bar_date, bar_timestamp in rows:
            grouped.setdefault(timeframe, []).append((bar_date, bar_timestamp))

        available: list[TimeframeAvailability] = []
        for spec in TIMEFRAME_SPECS:
            items = grouped.get(spec.code)
            if not items:
                continue
            for _, bar_timestamp in items:
                try:
                    parse_stored_timestamp(bar_timestamp)
                except ValueError as exc:
                    raise AnalysisValidationError(
                        f"Invalid stored {spec.code} bar {bar_timestamp}: {exc}"
                    ) from exc
            first_date, first_storage = items[0]
            last_date, last_storage = items[-1]
            incomplete_count = 0
            for item_date, item_storage in items:
                if not bar_is_complete(
                    spec.code,
                    item_date,
                    item_storage,
                    timezone_name=instrument.timezone,
                    now=now,
                    exchange=instrument.exchange,
                ):
                    incomplete_count += 1
            last_complete = bar_is_complete(
                spec.code,
                last_date,
                last_storage,
                timezone_name=instrument.timezone,
                now=now,
                exchange=instrument.exchange,
            )
            state = session.get(SyncState, (instrument_id, spec.code))
            delay_note = (
                state.data_delay_note
                if state is not None and state.data_delay_note
                else spec.data_delay_note
            )
            available.append(
                TimeframeAvailability(
                    timeframe=spec.code,
                    label=spec.label,
                    is_intraday=spec.is_intraday,
                    bar_count=len(items),
                    first_bar_date=first_date,
                    first_bar_timestamp=parse_stored_timestamp(first_storage),
                    as_of_bar_date=last_date,
                    as_of_bar_timestamp=parse_stored_timestamp(last_storage),
                    last_bar_complete=last_complete,
                    incomplete_bar_count=incomplete_count,
                    timezone=instrument.timezone,
                    data_delay_note=delay_note,
                )
            )
        return available

    def _query_rows(
        self, session: Session, instrument_id: int, timeframe: Timeframe
    ) -> list[OHLCVBar]:
        return list(
            session.scalars(
                select(OHLCVBar)
                .where(
                    OHLCVBar.instrument_id == instrument_id,
                    OHLCVBar.timeframe == timeframe,
                )
                .order_by(OHLCVBar.bar_date.asc(), OHLCVBar.bar_timestamp.asc())
            ).all()
        )

    def _build_bars(
        self,
        rows: list[OHLCVBar],
        timeframe: Timeframe,
        *,
        timezone_name: str,
        exchange_name: str,
        now: datetime,
        error_label: str,
    ) -> list[DailyBar]:
        bars: list[DailyBar] = []
        for row in rows:
            try:
                bar_timestamp = parse_stored_timestamp(row.bar_timestamp)
                is_complete = bar_is_complete(
                    timeframe,
                    row.bar_date,
                    row.bar_timestamp,
                    timezone_name=timezone_name,
                    now=now,
                    exchange=exchange_name,
                )
                bars.append(
                    DailyBar(
                        bar_date=row.bar_date,
                        open=row.open,
                        high=row.high,
                        low=row.low,
                        close=row.close,
                        volume=row.volume,
                        adj_close=row.adj_close,
                        bar_timestamp=bar_timestamp,
                        is_complete=is_complete,
                    )
                )
            except ValueError as exc:
                raise AnalysisValidationError(
                    f"Invalid stored {error_label} bar {row.bar_date.isoformat()}: {exc}"
                ) from exc
        return bars
