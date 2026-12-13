"""Tests for instrument identity, provider mappings, and watchlist models."""

from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import get_settings
from app.db.models import Instrument, InstrumentProviderMapping, WatchlistItem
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


@pytest.fixture()
def session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[Session, None, None]:
    """Yield a session backed by a migrated temporary SQLite database."""
    db_path = tmp_path / "models.db"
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


def test_instrument_defaults_and_unique_identity(session: Session) -> None:
    first = _instrument()
    session.add(first)
    session.commit()

    assert first.id is not None
    assert first.is_active is True
    assert isinstance(first.created_at, datetime)

    session.add(_instrument(exchange="XETRA", currency="EUR"))
    session.commit()

    session.add(_instrument())
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_instrument_rejects_unsupported_asset_type(session: Session) -> None:
    session.add(_instrument(asset_type="bond"))

    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_mapping_defaults_and_sync_eligibility(session: Session) -> None:
    instrument = _instrument()
    session.add(instrument)
    session.commit()

    mapping = InstrumentProviderMapping(
        instrument=instrument,
        provider_name="yfinance",
        provider_symbol="AAPL",
    )
    session.add(mapping)
    session.commit()

    assert mapping.is_verified is False
    assert mapping.verified_at is None
    assert mapping.is_sync_eligible is False

    mapping.is_verified = True
    mapping.verified_at = _utc_now()
    session.commit()
    assert mapping.is_sync_eligible is True

    instrument.is_active = False
    session.commit()
    assert mapping.is_sync_eligible is False


def test_mapping_unique_constraints(session: Session) -> None:
    first = _instrument()
    second = _instrument(symbol="MSFT", name="Microsoft Corp.")
    session.add_all([first, second])
    session.commit()

    session.add(
        InstrumentProviderMapping(
            instrument=first,
            provider_name="yfinance",
            provider_symbol="AAPL",
        )
    )
    session.commit()

    session.add(
        InstrumentProviderMapping(
            instrument=second,
            provider_name="yfinance",
            provider_symbol="AAPL",
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()

    session.add(
        InstrumentProviderMapping(
            instrument=first,
            provider_name="yfinance",
            provider_symbol="AAPL.US",
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_mapping_verified_requires_timestamp(session: Session) -> None:
    instrument = _instrument()
    session.add(instrument)
    session.commit()

    session.add(
        InstrumentProviderMapping(
            instrument=instrument,
            provider_name="yfinance",
            provider_symbol="AAPL",
            is_verified=True,
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_watchlist_allows_duplicate_sort_order_but_not_duplicate_instrument(
    session: Session,
) -> None:
    first = _instrument()
    second = _instrument(symbol="MSFT", name="Microsoft Corp.")
    session.add_all([first, second])
    session.commit()

    session.add_all(
        [
            WatchlistItem(instrument=first, sort_order=1),
            WatchlistItem(instrument=second, sort_order=1),
        ]
    )
    session.commit()

    items = session.scalars(
        select(WatchlistItem).order_by(WatchlistItem.sort_order, WatchlistItem.id)
    ).all()
    assert [item.instrument_id for item in items] == [first.id, second.id]

    session.add(WatchlistItem(instrument=first, sort_order=2))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_watchlist_rejects_negative_sort_order(session: Session) -> None:
    instrument = _instrument()
    session.add(instrument)
    session.commit()

    session.add(WatchlistItem(instrument=instrument, sort_order=-1))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_instrument_delete_is_restricted_by_dependents(session: Session) -> None:
    instrument = _instrument()
    session.add(instrument)
    session.commit()

    session.add_all(
        [
            InstrumentProviderMapping(
                instrument=instrument,
                provider_name="yfinance",
                provider_symbol="AAPL",
            ),
            WatchlistItem(instrument=instrument),
        ]
    )
    session.commit()

    with pytest.raises(IntegrityError):
        session.execute(delete(Instrument).where(Instrument.id == instrument.id))
        session.commit()
    session.rollback()

    assert session.scalar(select(Instrument).where(Instrument.id == instrument.id)) is not None
