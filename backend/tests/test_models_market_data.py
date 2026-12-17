"""Tests for OHLCV bars, sync state, and archived AI reports."""

from collections.abc import Generator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import delete, func, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import get_settings
from app.db.models import AIReport, Instrument, OHLCVBar, SyncState
from app.db.session import create_db_engine, create_session_factory

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _instrument(**overrides: object) -> Instrument:
    values: dict[str, object] = {
        "symbol": "AAPL",
        "exchange": "NASDAQ",
        "currency": "USD",
        "asset_type": "equity",
        "name": "Apple Inc.",
        "timezone": "America/New_York",
    }
    values.update(overrides)
    return Instrument(**values)  # type: ignore[arg-type]


def _bar(instrument: Instrument, **overrides: object) -> OHLCVBar:
    values: dict[str, object] = {
        "instrument": instrument,
        "timeframe": "1d",
        "bar_date": date(2024, 1, 2),
        "bar_timestamp": "2024-01-02",
        "open": 100.0,
        "high": 105.0,
        "low": 99.0,
        "close": 104.0,
        "adj_close": 104.0,
        "volume": 1_000_000,
        "source_provider": "yfinance",
        "fetched_at": _utc_now(),
    }
    values.update(overrides)
    return OHLCVBar(**values)  # type: ignore[arg-type]


def _report(instrument: Instrument, **overrides: object) -> AIReport:
    values: dict[str, object] = {
        "instrument": instrument,
        "timeframe": "1d",
        "as_of_bar_date": date(2024, 1, 2),
        "currency": "USD",
        "data_source": "yfinance",
        "provider_name": "yfinance",
        "model_name": "gemini-2.5-flash",
        "prompt_version": "v1",
        "input_snapshot_json": {"close": 104.0, "rsi": 55.2},
        "report_json": {"summary": "Neutral"},
        "report_markdown": "## Report\n\nNeutral outlook.",
        "created_at": _utc_now(),
    }
    values.update(overrides)
    return AIReport(**values)  # type: ignore[arg-type]


@pytest.fixture()
def session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[Session, None, None]:
    """Yield a session backed by a migrated temporary SQLite database."""
    db_path = tmp_path / "market_data.db"
    url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    command.upgrade(config, "head")
    engine = create_db_engine(url)
    factory = create_session_factory(engine)
    db = factory()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()
        get_settings.cache_clear()


def test_ohlcv_bar_roundtrip_and_composite_identity(session: Session) -> None:
    instrument = _instrument()
    session.add(instrument)
    session.commit()

    bar = _bar(instrument, close=104.123456789)
    session.add(bar)
    session.commit()

    assert bar.instrument_id == instrument.id
    assert bar.close == 104.123456789
    assert bar.adj_close == 104.0
    assert isinstance(bar.fetched_at, datetime)

    session.add(
        _bar(
            instrument,
            timeframe="1wk",
            bar_date=date(2024, 1, 5),
            bar_timestamp="2024-01-05",
        )
    )
    session.commit()

    session.expunge(bar)
    session.add(_bar(instrument))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_ohlcv_bar_allows_null_adj_close(session: Session) -> None:
    instrument = _instrument()
    session.add(instrument)
    session.commit()

    session.add(_bar(instrument, adj_close=None))
    session.commit()

    stored = session.scalar(select(OHLCVBar))
    assert stored is not None
    assert stored.adj_close is None


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"timeframe": "4h"}, "ck_ohlcv_bars_timeframe"),
        (
            {"open": -5.0, "high": -1.0, "low": -10.0, "close": -2.0},
            "ck_ohlcv_bars_prices_positive",
        ),
        ({"low": -1.0}, "ck_ohlcv_bars_prices_positive"),
        ({"volume": -1}, "ck_ohlcv_bars_volume_non_negative"),
        ({"high": 103.0, "low": 101.0, "open": 102.0, "close": 104.0}, "ck_ohlcv_bars_high_bounds"),
        ({"high": 110.0, "low": 99.0, "close": 98.0}, "ck_ohlcv_bars_low_bounds"),
    ],
)
def test_ohlcv_bar_check_constraints(
    session: Session,
    overrides: dict[str, object],
    constraint: str,
) -> None:
    instrument = _instrument()
    session.add(instrument)
    session.commit()

    session.add(_bar(instrument, **overrides))
    with pytest.raises(IntegrityError) as excinfo:
        session.commit()
    session.rollback()

    assert constraint in str(excinfo.value)


def test_high_low_order_constraint_is_defined_independently(session: Session) -> None:
    """Verify ck_ohlcv_bars_high_low_order in the migrated schema.

    A data-level violation always also violates high_bounds or low_bounds
    (high < low implies open <= high < low <= open), so the constraint cannot
    be isolated by inserting a row. Schema introspection verifies the exact
    constraint definition instead.
    """
    constraints = {
        constraint["name"]: constraint["sqltext"].replace(" ", "").replace("\n", "")
        for constraint in inspect(session.get_bind()).get_check_constraints("ohlcv_bars")
    }

    assert constraints["ck_ohlcv_bars_high_low_order"] == "high>=low"


def test_sync_state_defaults_and_constraints(session: Session) -> None:
    instrument = _instrument()
    session.add(instrument)
    session.commit()

    state = SyncState(instrument=instrument, timeframe="1d")
    session.add(state)
    session.commit()

    assert state.last_status == "pending"
    assert state.last_fetched_at is None
    assert state.last_bar_date is None
    assert state.last_bar_timestamp is None
    assert state.last_error is None

    session.expunge(state)
    session.add(SyncState(instrument=instrument, timeframe="1d"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()

    session.add(
        SyncState(
            instrument=instrument,
            timeframe="1wk",
            last_status="success",
            last_fetched_at=_utc_now(),
            last_bar_date=date(2024, 1, 5),
        )
    )
    session.commit()

    session.add(SyncState(instrument=instrument, timeframe="4h"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()

    session.add(SyncState(instrument=instrument, timeframe="1d", last_status="running"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_ai_report_roundtrip_and_json_payload(session: Session) -> None:
    instrument = _instrument()
    session.add(instrument)
    session.commit()

    report = _report(instrument)
    report.created_at = _utc_now()
    session.add(report)
    session.commit()

    stored = session.scalar(select(AIReport).where(AIReport.id == report.id))
    assert stored is not None
    assert stored.input_snapshot_json == {"close": 104.0, "rsi": 55.2}
    assert stored.report_json == {"summary": "Neutral"}
    assert stored.report_markdown.startswith("## Report")
    assert stored.model_name == "gemini-2.5-flash"
    assert stored.prompt_version == "v1"
    assert stored.data_delay_note is None


def test_ai_report_created_at_server_default(session: Session) -> None:
    instrument = _instrument()
    session.add(instrument)
    session.commit()

    report = _report(instrument)
    report.created_at = None  # type: ignore[assignment]
    session.add(report)
    session.commit()
    session.refresh(report)

    assert isinstance(report.created_at, datetime)


def test_ai_report_rejects_invalid_timeframe(session: Session) -> None:
    instrument = _instrument()
    session.add(instrument)
    session.commit()

    session.add(_report(instrument, timeframe="1h"))
    with pytest.raises(IntegrityError) as excinfo:
        session.commit()
    session.rollback()

    assert "ck_ai_reports_timeframe" in str(excinfo.value)


def test_ai_report_index_and_fk_restrict(session: Session) -> None:
    index_names = {index["name"] for index in inspect(session.get_bind()).get_indexes("ai_reports")}
    assert "ix_ai_reports_instrument_id_created_at" in index_names

    instrument = _instrument()
    session.add(instrument)
    session.commit()

    session.add(_report(instrument))
    session.commit()

    with pytest.raises(IntegrityError):
        session.execute(delete(Instrument).where(Instrument.id == instrument.id))
        session.commit()
    session.rollback()

    assert session.scalar(select(func.count()).select_from(Instrument)) == 1


def test_market_data_tables_restrict_instrument_delete(session: Session) -> None:
    instrument = _instrument()
    session.add(instrument)
    session.commit()

    session.add_all(
        [
            _bar(instrument),
            SyncState(instrument=instrument, timeframe="1d"),
            _report(instrument),
        ]
    )
    session.commit()

    with pytest.raises(IntegrityError):
        session.execute(delete(Instrument).where(Instrument.id == instrument.id))
        session.commit()
    session.rollback()
