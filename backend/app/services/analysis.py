"""Read-side technical analysis service over stored daily bars.

This service only reads persisted ``1d`` OHLCV bars (`adj_close` is ignored,
per D-001).  It never calls a market-data provider or the sync service, so an
analysis request cannot trigger network access or mutation.
"""

from collections.abc import Callable
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis.chart_data import ChartDataSnapshot, build_chart_data
from app.analysis.indicators import DailyBar
from app.analysis.snapshot import InstrumentIdentity, TechnicalAnalysisSnapshot, build_snapshot
from app.analysis.support_resistance import (
    PivotClusterSupportResistanceDetector,
    SupportResistanceConfig,
    SupportResistanceDetector,
)
from app.core.time import utc_now_naive
from app.db.models import Instrument, OHLCVBar, SyncState
from app.providers.base import Timeframe


class AnalysisError(Exception):
    """Base error for analysis requests."""


class AnalysisInstrumentNotFoundError(AnalysisError):
    """Raised when the requested instrument does not exist."""


class AnalysisValidationError(AnalysisError, ValueError):
    """Raised when stored bars fail analysis input validation.

    Only reachable when persisted data was corrupted/bypassed the ingestion
    guards; the normal sync path can never store such bars.
    """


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
        self, session: Session, instrument_id: int
    ) -> TechnicalAnalysisSnapshot:
        """Return the latest stored-daily-bar snapshot for an instrument."""
        instrument = session.get(Instrument, instrument_id)
        if instrument is None:
            raise AnalysisInstrumentNotFoundError(f"Instrument {instrument_id} not found")

        rows = session.scalars(
            select(OHLCVBar)
            .where(
                OHLCVBar.instrument_id == instrument_id,
                OHLCVBar.timeframe == "1d",
            )
            .order_by(OHLCVBar.bar_date.asc())
        ).all()

        bars: list[DailyBar] = []
        for row in rows:
            try:
                bars.append(
                    DailyBar(
                        bar_date=row.bar_date,
                        open=row.open,
                        high=row.high,
                        low=row.low,
                        close=row.close,
                        volume=row.volume,
                        adj_close=row.adj_close,
                    )
                )
            except ValueError as exc:
                raise AnalysisValidationError(
                    f"Invalid stored daily bar {row.bar_date.isoformat()}: {exc}"
                ) from exc
        state = session.get(SyncState, (instrument_id, "1d"))
        return build_snapshot(
            InstrumentIdentity(
                instrument_id=instrument.id,
                symbol=instrument.symbol,
                exchange=instrument.exchange,
                currency=instrument.currency,
            ),
            bars,
            source_provider=rows[-1].source_provider if rows else None,
            data_delay_note=state.data_delay_note if state is not None else None,
            generated_at=self._now(),
            detector=self._detector,
            support_resistance_config=self._config,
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
        ``timeframe`` and then sliced to the newest ``limit`` bars.  Like the
        snapshot service, this is read-only: no provider call and no write.
        """
        instrument = session.get(Instrument, instrument_id)
        if instrument is None:
            raise AnalysisInstrumentNotFoundError(f"Instrument {instrument_id} not found")

        rows = session.scalars(
            select(OHLCVBar)
            .where(
                OHLCVBar.instrument_id == instrument_id,
                OHLCVBar.timeframe == timeframe,
            )
            .order_by(OHLCVBar.bar_date.asc())
        ).all()

        bars: list[DailyBar] = []
        for row in rows:
            try:
                bars.append(
                    DailyBar(
                        bar_date=row.bar_date,
                        open=row.open,
                        high=row.high,
                        low=row.low,
                        close=row.close,
                        volume=row.volume,
                        adj_close=row.adj_close,
                    )
                )
            except ValueError as exc:
                raise AnalysisValidationError(
                    f"Invalid stored {timeframe} bar {row.bar_date.isoformat()}: {exc}"
                ) from exc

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
            detector=self._detector,
            support_resistance_config=self._config,
        )
