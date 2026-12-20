"""Dashboard service: builds the bulk dashboard response from stored data.

The dashboard is strictly read-only: it reads stored instruments, bars,
sync states, and AI report metadata.  It never calls a market-data provider
or Gemini.  All queries are batched so response query count does not grow with
the number of watchlist instruments.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analysis.snapshot import TechnicalAnalysisSnapshot
from app.core.time import utc_now_naive
from app.db.models import AIReport, Instrument, OHLCVBar, SyncState, WatchlistItem
from app.services.analysis import AnalysisValidationError, TechnicalAnalysisService
from app.services.sync import DEFAULT_TTL
from app.timeframes import bar_is_complete

# Matches the M4.1 AI data-quality thresholds (D-019) so the dashboard and
# report archive use one freshness definition.
DAILY_STALE_AFTER_DAYS = 5
WEEKLY_STALE_AFTER_DAYS = 14
_SYNC_TIMEFRAMES = ("1d", "1wk")


def classify_trend(snapshot: TechnicalAnalysisSnapshot | None) -> str:
    """Deterministically classify a snapshot trend from available indicators.

    The rule is a majority vote of available signals: last completed close
    versus SMA50 and SMA200, MACD histogram sign, and RSI14 above 55/below 45.
    Missing data yields ``insufficient_data``; a tie yields ``neutral``.
    """
    if snapshot is None or snapshot.bar_count == 0 or snapshot.last_close is None:
        return "insufficient_data"

    indicators = snapshot.indicators
    signals: list[int] = []

    for average in (indicators.sma_50, indicators.sma_200):
        if average is not None and snapshot.last_close > average:
            signals.append(1)
        elif average is not None and snapshot.last_close < average:
            signals.append(-1)

    macd_histogram = indicators.macd.histogram
    if macd_histogram is not None and macd_histogram > 0:
        signals.append(1)
    elif macd_histogram is not None and macd_histogram < 0:
        signals.append(-1)

    rsi = indicators.rsi_14
    if rsi is not None:
        if rsi > 55:
            signals.append(1)
        elif rsi < 45:
            signals.append(-1)

    if not signals:
        return "insufficient_data"

    positive = sum(1 for signal in signals if signal > 0)
    negative = sum(1 for signal in signals if signal < 0)
    if positive > negative:
        return "positive"
    if negative > positive:
        return "negative"
    return "neutral"


def calculate_data_age(last_bar_date: date | None, today: date | None = None) -> int | None:
    """Return non-negative age in calendar days from the last completed bar."""
    if last_bar_date is None:
        return None
    reference = today or utc_now_naive().date()
    return max(0, (reference - last_bar_date).days)


def _freshness_status(
    snapshot: TechnicalAnalysisSnapshot | None,
    *,
    build_error: bool,
    age_days: int | None,
    stale_after_days: int,
) -> str:
    if build_error:
        return "error"
    if snapshot is None or snapshot.bar_count == 0 or snapshot.as_of_bar_date is None:
        return "missing"
    if age_days is not None and age_days > stale_after_days:
        return "stale"
    if snapshot.data_sufficiency != "sufficient":
        return "partial"
    return "current"


def _report_summary(report: AIReport) -> dict:
    payload = report.report_json if isinstance(report.report_json, dict) else {}
    schema_version = str(payload.get("schema_version") or "unknown")
    return {
        "id": report.id,
        "as_of_bar_date": report.as_of_bar_date,
        "created_at": report.created_at,
        "headline": str(payload.get("headline") or "AI analiz raporu"),
        "schema_version": schema_version,
        "model_name": report.model_name,
        "provider_name": report.provider_name,
        "timeframe": report.timeframe,
        "is_legacy": schema_version.startswith("1."),
    }


def _latest_reports_by_instrument(
    session: Session, instrument_ids: list[int]
) -> dict[int, AIReport]:
    """Load only the newest report per instrument in a single query."""
    if not instrument_ids:
        return {}
    ranked = (
        select(
            AIReport.id.label("report_id"),
            func.row_number()
            .over(
                partition_by=AIReport.instrument_id,
                order_by=(AIReport.created_at.desc(), AIReport.id.desc()),
            )
            .label("report_rank"),
        )
        .where(AIReport.instrument_id.in_(instrument_ids))
        .subquery()
    )
    reports = session.scalars(
        select(AIReport)
        .join(ranked, AIReport.id == ranked.c.report_id)
        .where(ranked.c.report_rank == 1)
    ).all()
    return {report.instrument_id: report for report in reports}


def _latest_report_overall(session: Session) -> dict | None:
    row = session.execute(
        select(AIReport, Instrument.symbol, Instrument.name)
        .join(Instrument, AIReport.instrument_id == Instrument.id)
        .order_by(AIReport.created_at.desc(), AIReport.id.desc())
        .limit(1)
    ).first()
    if row is None:
        return None
    report, symbol, name = row
    summary = _report_summary(report)
    summary["instrument_id"] = report.instrument_id
    summary["symbol"] = symbol
    summary["name"] = name
    return summary


def _empty_summary(latest_report: dict | None) -> dict:
    return {
        "total_instruments": 0,
        "daily_positive": 0,
        "daily_neutral": 0,
        "daily_negative": 0,
        "daily_insufficient": 0,
        "weekly_positive": 0,
        "weekly_neutral": 0,
        "weekly_negative": 0,
        "weekly_insufficient": 0,
        "data_issues_count": 0,
        "stale_or_missing_count": 0,
        "last_successful_sync": None,
        "latest_ai_report": latest_report,
    }


def build_dashboard(
    session: Session,
    *,
    cache_ttl: timedelta = DEFAULT_TTL,
    now: datetime | None = None,
) -> dict:
    """Build the complete dashboard response using a constant number of queries."""
    effective_now = now or utc_now_naive()
    today = effective_now.date()
    overall_latest_report = _latest_report_overall(session)

    rows = session.execute(
        select(WatchlistItem, Instrument)
        .join(Instrument, WatchlistItem.instrument_id == Instrument.id)
        .order_by(WatchlistItem.sort_order, WatchlistItem.id)
    ).all()
    if not rows:
        return {
            "summary": _empty_summary(overall_latest_report),
            "instruments": [],
            "generated_at": effective_now,
        }

    watchlist_entries = [(watchlist_item, instrument) for watchlist_item, instrument in rows]
    instruments_by_id = {instrument.id: instrument for _, instrument in watchlist_entries}
    instrument_ids = list(instruments_by_id)

    # Batch-load all stored 1d/1wk bars in one ordered query.
    bar_rows = session.scalars(
        select(OHLCVBar)
        .where(
            OHLCVBar.instrument_id.in_(instrument_ids),
            OHLCVBar.timeframe.in_(_SYNC_TIMEFRAMES),
        )
        .order_by(
            OHLCVBar.instrument_id,
            OHLCVBar.timeframe,
            OHLCVBar.bar_date,
            OHLCVBar.bar_timestamp,
        )
    ).all()
    bars_by_key: dict[tuple[int, str], list[OHLCVBar]] = {}
    for bar in bar_rows:
        bars_by_key.setdefault((bar.instrument_id, bar.timeframe), []).append(bar)

    # Batch-load sync states for both dashboard timeframes.
    sync_by_instrument: dict[int, dict[str, SyncState]] = {}
    for state in session.scalars(
        select(SyncState).where(
            SyncState.instrument_id.in_(instrument_ids),
            SyncState.timeframe.in_(_SYNC_TIMEFRAMES),
        )
    ).all():
        sync_by_instrument.setdefault(state.instrument_id, {})[state.timeframe] = state

    latest_reports = _latest_reports_by_instrument(session, instrument_ids)

    analysis_service = TechnicalAnalysisService(now=lambda: effective_now)
    snapshots: dict[tuple[int, str], TechnicalAnalysisSnapshot | None] = {}
    snapshot_errors: set[tuple[int, str]] = set()
    for instrument_id in instrument_ids:
        instrument = instruments_by_id[instrument_id]
        inst_sync = sync_by_instrument.get(instrument_id, {})
        for timeframe in _SYNC_TIMEFRAMES:
            state = inst_sync.get(timeframe)
            try:
                snapshot = analysis_service.snapshot_from_rows(
                    instrument,
                    bars_by_key.get((instrument_id, timeframe), []),
                    timeframe,
                    data_delay_note=state.data_delay_note if state is not None else None,
                    now=effective_now,
                )
            except (AnalysisValidationError, ValueError):
                snapshots[(instrument_id, timeframe)] = None
                snapshot_errors.add((instrument_id, timeframe))
            else:
                snapshots[(instrument_id, timeframe)] = snapshot

    instruments_data: list[dict] = []
    last_successful_sync: datetime | None = None

    for watchlist_item, instrument in watchlist_entries:
        instrument_id = instrument.id
        daily_snapshot = snapshots[(instrument_id, "1d")]
        weekly_snapshot = snapshots[(instrument_id, "1wk")]
        daily_error = (instrument_id, "1d") in snapshot_errors
        weekly_error = (instrument_id, "1wk") in snapshot_errors

        daily_trend = classify_trend(daily_snapshot)
        weekly_trend = classify_trend(weekly_snapshot)

        daily_age = calculate_data_age(
            daily_snapshot.as_of_bar_date if daily_snapshot is not None else None,
            today,
        )
        weekly_age = calculate_data_age(
            weekly_snapshot.as_of_bar_date if weekly_snapshot is not None else None,
            today,
        )

        daily_status = _freshness_status(
            daily_snapshot,
            build_error=daily_error,
            age_days=daily_age,
            stale_after_days=DAILY_STALE_AFTER_DAYS,
        )
        weekly_status = _freshness_status(
            weekly_snapshot,
            build_error=weekly_error,
            age_days=weekly_age,
            stale_after_days=WEEKLY_STALE_AFTER_DAYS,
        )

        inst_sync = sync_by_instrument.get(instrument_id, {})
        sync_summaries: list[dict] = []
        warnings: list[str] = []
        successful_sync_times: list[datetime] = []
        has_failed_sync = False

        for timeframe in _SYNC_TIMEFRAMES:
            state = inst_sync.get(timeframe)
            if state is not None and state.last_status == "success" and state.last_fetched_at:
                successful_sync_times.append(state.last_fetched_at)
                if last_successful_sync is None or state.last_fetched_at > last_successful_sync:
                    last_successful_sync = state.last_fetched_at
            if state is not None and state.last_status == "failed":
                has_failed_sync = True
                warnings.append(f"sync_failed_{timeframe}")

            last_bar_complete: bool | None = None
            if state is not None and state.last_bar_date is not None:
                last_bar_complete = bar_is_complete(
                    timeframe,
                    state.last_bar_date,
                    state.last_bar_timestamp,
                    timezone_name=instrument.timezone,
                    now=effective_now,
                    exchange=instrument.exchange,
                )
            sync_summaries.append(
                {
                    "timeframe": timeframe,
                    "last_status": state.last_status if state is not None else None,
                    "last_fetched_at": state.last_fetched_at if state is not None else None,
                    "last_bar_date": state.last_bar_date if state is not None else None,
                    "last_bar_complete": last_bar_complete,
                    "data_delay_note": state.data_delay_note if state is not None else None,
                    "cache_valid": (
                        state is not None
                        and state.last_status == "success"
                        and state.last_fetched_at is not None
                        and effective_now - state.last_fetched_at < cache_ttl
                        and bool(bars_by_key.get((instrument_id, timeframe)))
                    ),
                    "last_error": state.last_error if state is not None else None,
                }
            )

        _append_freshness_warnings(
            warnings,
            timeframe="daily",
            status=daily_status,
            build_error=daily_error,
            snapshot=daily_snapshot,
        )
        _append_freshness_warnings(
            warnings,
            timeframe="weekly",
            status=weekly_status,
            build_error=weekly_error,
            snapshot=weekly_snapshot,
        )

        instrument_report = latest_reports.get(instrument_id)
        data_source = (daily_snapshot.source_provider if daily_snapshot is not None else None) or (
            weekly_snapshot.source_provider if weekly_snapshot is not None else None
        )

        instruments_data.append(
            {
                "instrument_id": instrument_id,
                "symbol": instrument.symbol,
                "exchange": instrument.exchange,
                "currency": instrument.currency,
                "asset_type": instrument.asset_type,
                "name": instrument.name,
                "timezone": instrument.timezone,
                "is_active": instrument.is_active,
                "sort_order": watchlist_item.sort_order,
                "last_close": daily_snapshot.last_close if daily_snapshot is not None else None,
                "last_close_date": (
                    daily_snapshot.as_of_bar_date if daily_snapshot is not None else None
                ),
                "daily_snapshot": daily_snapshot,
                "daily_trend": daily_trend,
                "daily_data_status": daily_status,
                "daily_data_age_days": daily_age,
                "weekly_snapshot": weekly_snapshot,
                "weekly_trend": weekly_trend,
                "weekly_data_status": weekly_status,
                "weekly_data_age_days": weekly_age,
                "data_source": data_source,
                "last_sync_at": max(successful_sync_times) if successful_sync_times else None,
                "last_sync_status": (
                    "failed" if has_failed_sync else ("success" if successful_sync_times else None)
                ),
                "sync_states": sync_summaries,
                "latest_ai_report": (
                    _report_summary(instrument_report) if instrument_report is not None else None
                ),
                "warnings": warnings,
            }
        )

    daily_positive = sum(1 for item in instruments_data if item["daily_trend"] == "positive")
    daily_neutral = sum(1 for item in instruments_data if item["daily_trend"] == "neutral")
    daily_negative = sum(1 for item in instruments_data if item["daily_trend"] == "negative")
    daily_insufficient = sum(
        1 for item in instruments_data if item["daily_trend"] == "insufficient_data"
    )
    weekly_positive = sum(1 for item in instruments_data if item["weekly_trend"] == "positive")
    weekly_neutral = sum(1 for item in instruments_data if item["weekly_trend"] == "neutral")
    weekly_negative = sum(1 for item in instruments_data if item["weekly_trend"] == "negative")
    weekly_insufficient = sum(
        1 for item in instruments_data if item["weekly_trend"] == "insufficient_data"
    )
    data_issues_count = sum(1 for item in instruments_data if item["warnings"])
    stale_or_missing_count = sum(
        1
        for item in instruments_data
        if item["daily_data_status"] in ("stale", "missing")
        or item["weekly_data_status"] in ("stale", "missing")
    )

    return {
        "summary": {
            "total_instruments": len(instruments_data),
            "daily_positive": daily_positive,
            "daily_neutral": daily_neutral,
            "daily_negative": daily_negative,
            "daily_insufficient": daily_insufficient,
            "weekly_positive": weekly_positive,
            "weekly_neutral": weekly_neutral,
            "weekly_negative": weekly_negative,
            "weekly_insufficient": weekly_insufficient,
            "data_issues_count": data_issues_count,
            "stale_or_missing_count": stale_or_missing_count,
            "last_successful_sync": last_successful_sync,
            "latest_ai_report": overall_latest_report,
        },
        "instruments": instruments_data,
        "generated_at": effective_now,
    }


def _append_freshness_warnings(
    warnings: list[str],
    *,
    timeframe: str,
    status: str,
    build_error: bool,
    snapshot: TechnicalAnalysisSnapshot | None,
) -> None:
    if build_error:
        warnings.append(f"invalid_{timeframe}_data")
        return
    if status == "missing":
        warnings.append(f"missing_{timeframe}_data")
        return
    if status == "stale":
        warnings.append(f"stale_{timeframe}_data")
    if status == "partial":
        warnings.append(f"partial_{timeframe}_data")
    if snapshot is not None and snapshot.excluded_incomplete_bars > 0:
        warnings.append(f"incomplete_{timeframe}_bars_excluded")
