"""M6.1 tests for verified European ETF Yahoo mappings and initial sync."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Instrument, InstrumentProviderMapping, OHLCVBar, SyncState
from app.providers.base import SymbolMetadata
from app.services.instruments import (
    seed_initial_instruments,
    verify_mapping,
)
from app.services.sync import (
    MarketDataSyncService,
    SyncMappingNotVerifiedError,
)
from tests.support import FakeProvider, make_bar

VWRA_METADATA = SymbolMetadata(
    provider_symbol="VWRA.L",
    currency="USD",
    exchange="LSE",
    exchange_name="LSE",
    timezone="Europe/London",
    name="Vanguard FTSE All-World UCITS ETF USD Accumulation",
    last_price=178.14,
)


def _vwra_id(session: Session) -> int:
    instrument = session.scalar(select(Instrument).where(Instrument.symbol == "VWRA"))
    assert instrument is not None
    return instrument.id


def _bar(day: date, close: float, *, timestamp: datetime | None = None):
    return make_bar(
        day,
        open=close - 1.0,
        high=close + 2.0,
        low=close - 2.0,
        close=close,
        adj_close=close,
        bar_timestamp=timestamp,
    )


def test_verify_mapping_accepts_matching_european_etf_metadata(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database
    provider = FakeProvider(
        metadata=VWRA_METADATA,
        bars=[make_bar(date(2024, 1, 2))],
    )

    with factory() as session:
        seed_initial_instruments(session)
        instrument_id = _vwra_id(session)
        result = verify_mapping(session, instrument_id, "yfinance", provider)

        assert result.is_verified is True
        assert result.provider_symbol == "VWRA.L"
        assert result.reason is None
        assert provider.metadata_requests == ["VWRA.L"]
        assert provider.bar_requests[0][0] == "VWRA.L"


def test_failed_verification_keeps_mapping_unverified_and_blocks_sync(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database
    mismatched_metadata = SymbolMetadata(
        provider_symbol="VWRA.L",
        currency="EUR",
        exchange="LSE",
        exchange_name="LSE",
        timezone="Europe/London",
        name=VWRA_METADATA.name,
        last_price=178.14,
    )
    provider = FakeProvider(
        metadata=mismatched_metadata,
        bars_by_timeframe={
            "1d": [make_bar(date(2024, 1, 2))],
            "1h": [make_bar(date(2024, 1, 2))],
            "1wk": [make_bar(date(2024, 1, 5))],
        },
    )

    with factory() as session:
        seed_initial_instruments(session)
        instrument_id = _vwra_id(session)
        verification = verify_mapping(session, instrument_id, "yfinance", provider)
        assert verification.is_verified is False
        assert verification.reason is not None
        assert "currency mismatch" in verification.reason

        with pytest.raises(SyncMappingNotVerifiedError):
            MarketDataSyncService(provider).sync(session, instrument_id, "1d")

        mapping = session.scalar(
            select(InstrumentProviderMapping).where(
                InstrumentProviderMapping.instrument_id == instrument_id
            )
        )
        assert mapping is not None
        assert mapping.is_verified is False
        assert mapping.verified_at is None
        bar_count = session.scalar(
            select(func.count())
            .select_from(OHLCVBar)
            .where(OHLCVBar.instrument_id == instrument_id)
        )
        assert bar_count == 0
        assert session.get(SyncState, (instrument_id, "1d")) is None


def test_isolated_db_initial_sync_of_verified_etf_over_1h_1d_1wk(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database
    hourly = [
        _bar(
            date(2024, 1, 2),
            170.0,
            timestamp=datetime(2024, 1, 2, 8, 0, tzinfo=UTC),
        ),
        _bar(
            date(2024, 1, 2),
            171.0,
            timestamp=datetime(2024, 1, 2, 9, 0, tzinfo=UTC),
        ),
    ]
    daily = [
        _bar(date(2024, 1, 2), 170.0),
        _bar(date(2024, 1, 3), 171.0),
    ]
    weekly = [_bar(date(2024, 1, 5), 171.0)]
    provider = FakeProvider(
        metadata=VWRA_METADATA,
        bars_by_timeframe={"1h": hourly, "1d": daily, "1wk": weekly},
    )
    fixed_now = datetime(2024, 1, 8, 12, 0)
    service = MarketDataSyncService(provider, now=lambda: fixed_now)

    with factory() as session:
        seed_initial_instruments(session)
        instrument_id = _vwra_id(session)
        verified = verify_mapping(session, instrument_id, "yfinance", provider)
        assert verified.is_verified is True

        results = {
            timeframe: service.sync(session, instrument_id, timeframe)
            for timeframe in ("1h", "1d", "1wk")
        }

        assert results["1h"].provider_symbol == "VWRA.L"
        assert results["1d"].provider_symbol == "VWRA.L"
        assert results["1wk"].provider_symbol == "VWRA.L"
        assert results["1h"].inserted == 2
        assert results["1d"].inserted == 2
        assert results["1wk"].inserted == 1
        assert results["1d"].last_bar_date == date(2024, 1, 3)
        assert results["1wk"].last_bar_date == date(2024, 1, 5)

        for timeframe, expected_count in (("1h", 2), ("1d", 2), ("1wk", 1)):
            stored = session.scalar(
                select(func.count())
                .select_from(OHLCVBar)
                .where(
                    OHLCVBar.instrument_id == instrument_id,
                    OHLCVBar.timeframe == timeframe,
                )
            )
            assert stored == expected_count
            state = session.get(SyncState, (instrument_id, timeframe))
            assert state is not None
            assert state.last_status == "success"
        assert all(symbol == "VWRA.L" for symbol, _tf, _start in provider.bar_requests)
        # Other European instruments stay untouched until explicitly verified.
        for symbol in ("VUAA", "CSPX", "VWCE"):
            other = session.scalar(select(Instrument).where(Instrument.symbol == symbol))
            assert other is not None
            other_bars = session.scalar(
                select(func.count()).select_from(OHLCVBar).where(OHLCVBar.instrument_id == other.id)
            )
            assert other_bars == 0
