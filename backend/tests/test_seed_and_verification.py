"""Tests for initial instrument seeding and provider mapping verification."""

from dataclasses import replace
from datetime import date

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.time import utc_now_naive
from app.db.models import Instrument, InstrumentProviderMapping
from app.providers.base import ProviderUnavailableError
from app.services.instruments import (
    INITIAL_INSTRUMENTS,
    MappingNotFoundError,
    seed_initial_instruments,
    verify_mapping,
)
from tests.support import FakeProvider, default_metadata, make_bar


def _aapl(session: Session) -> Instrument:
    instrument = session.scalar(select(Instrument).where(Instrument.symbol == "AAPL"))
    assert instrument is not None
    return instrument


def test_seed_creates_initial_catalog_with_unverified_mappings(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database

    with factory() as session:
        result = seed_initial_instruments(session)

        assert result.instruments_created == len(INITIAL_INSTRUMENTS)
        assert result.mappings_created == len(INITIAL_INSTRUMENTS)
        assert session.scalar(select(func.count()).select_from(Instrument)) == len(
            INITIAL_INSTRUMENTS
        )
        assert session.scalar(select(func.count()).select_from(InstrumentProviderMapping)) == len(
            INITIAL_INSTRUMENTS
        )
        identities = {
            (instrument.symbol, instrument.exchange, instrument.currency)
            for instrument in session.scalars(select(Instrument)).all()
        }
        assert identities == {
            (item.symbol, item.exchange, item.currency) for item in INITIAL_INSTRUMENTS
        }
        assert all(
            mapping.is_verified is False
            for mapping in session.scalars(select(InstrumentProviderMapping)).all()
        )


def test_seed_uses_expected_yahoo_symbols_for_european_etfs(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database

    with factory() as session:
        seed_initial_instruments(session)
        mappings = {
            instrument.symbol: mapping.provider_symbol
            for instrument, mapping in session.execute(
                select(Instrument, InstrumentProviderMapping).join(
                    InstrumentProviderMapping,
                    InstrumentProviderMapping.instrument_id == Instrument.id,
                )
            ).all()
        }

    assert mappings["VWRA"] == "VWRA.L"
    assert mappings["VUAA"] == "VUAA.L"
    assert mappings["CSPX"] == "CSPX.L"
    assert mappings["VWCE"] == "VWCE.DE"
    # Canonical instrument symbols stay unchanged; only provider symbols carry
    # the exchange suffix.
    assert {"VWRA", "VUAA", "CSPX", "VWCE"} <= set(mappings)


def test_seed_is_idempotent_and_preserves_verification(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database

    with factory() as session:
        seed_initial_instruments(session)
        mapping = session.scalar(
            select(InstrumentProviderMapping).where(
                InstrumentProviderMapping.instrument_id == _aapl(session).id
            )
        )
        assert mapping is not None
        mapping.is_verified = True
        mapping.verified_at = utc_now_naive()
        session.commit()

        result = seed_initial_instruments(session)

        assert result.instruments_created == 0
        assert result.mappings_created == 0
        assert session.scalar(select(func.count()).select_from(Instrument)) == len(
            INITIAL_INSTRUMENTS
        )
        session.refresh(mapping)
        assert mapping.is_verified is True


def test_seed_repairs_stale_unverified_candidate_but_not_verified_mapping(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database

    with factory() as session:
        seed_initial_instruments(session)
        vwra = session.scalar(select(Instrument).where(Instrument.symbol == "VWRA"))
        assert vwra is not None
        vwra_mapping = session.scalar(
            select(InstrumentProviderMapping).where(
                InstrumentProviderMapping.instrument_id == vwra.id
            )
        )
        assert vwra_mapping is not None
        vwra_mapping.provider_symbol = "VWRA"
        vwra_mapping.is_verified = False

        aapl_mapping = session.scalar(
            select(InstrumentProviderMapping).where(
                InstrumentProviderMapping.instrument_id == _aapl(session).id
            )
        )
        assert aapl_mapping is not None
        aapl_mapping.provider_symbol = "AAPL.CUSTOM"
        aapl_mapping.is_verified = True
        aapl_mapping.verified_at = utc_now_naive()
        session.commit()

        result = seed_initial_instruments(session)

        assert result.instruments_created == 0
        assert result.mappings_created == 0
        session.refresh(vwra_mapping)
        session.refresh(aapl_mapping)
        assert vwra_mapping.provider_symbol == "VWRA.L"
        assert vwra_mapping.is_verified is False
        assert aapl_mapping.provider_symbol == "AAPL.CUSTOM"
        assert aapl_mapping.is_verified is True


def test_verify_mapping_marks_matching_symbol_verified(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database
    provider = FakeProvider(bars=[make_bar(date(2024, 1, 2))])

    with factory() as session:
        seed_initial_instruments(session)
        result = verify_mapping(session, _aapl(session).id, "yfinance", provider)

        assert result.is_verified is True
        assert result.reason is None
        assert result.verified_at is not None
        mapping = session.scalar(
            select(InstrumentProviderMapping).where(
                InstrumentProviderMapping.instrument_id == _aapl(session).id
            )
        )
        assert mapping is not None
        assert mapping.is_verified is True


def test_verify_mapping_rejects_currency_mismatch(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database
    provider = FakeProvider(
        metadata=replace(default_metadata("AAPL"), currency="EUR"),
        bars=[make_bar(date(2024, 1, 2))],
    )

    with factory() as session:
        seed_initial_instruments(session)
        result = verify_mapping(session, _aapl(session).id, "yfinance", provider)

        assert result.is_verified is False
        assert result.reason is not None
        assert "currency mismatch" in result.reason
        mapping = session.scalar(
            select(InstrumentProviderMapping).where(
                InstrumentProviderMapping.instrument_id == _aapl(session).id
            )
        )
        assert mapping is not None
        assert mapping.is_verified is False


def test_verify_mapping_rejects_exchange_mismatch(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database
    provider = FakeProvider(
        metadata=replace(
            default_metadata("AAPL"),
            exchange="GER",
            exchange_name="XETRA",
        ),
        bars=[make_bar(date(2024, 1, 2))],
    )

    with factory() as session:
        seed_initial_instruments(session)
        result = verify_mapping(session, _aapl(session).id, "yfinance", provider)

        assert result.is_verified is False
        assert result.reason is not None
        assert "exchange mismatch" in result.reason


def test_verify_mapping_rejects_name_mismatch(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database
    provider = FakeProvider(
        metadata=replace(default_metadata("AAPL"), name="Microsoft Corporation"),
        bars=[make_bar(date(2024, 1, 2))],
    )

    with factory() as session:
        seed_initial_instruments(session)
        result = verify_mapping(session, _aapl(session).id, "yfinance", provider)

        assert result.is_verified is False
        assert result.reason is not None
        assert "name mismatch" in result.reason
        mapping = session.scalar(
            select(InstrumentProviderMapping).where(
                InstrumentProviderMapping.instrument_id == _aapl(session).id
            )
        )
        assert mapping is not None
        assert mapping.is_verified is False


def test_verify_mapping_rejects_empty_sample(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database
    provider = FakeProvider(bars=[])

    with factory() as session:
        seed_initial_instruments(session)
        result = verify_mapping(session, _aapl(session).id, "yfinance", provider)

        assert result.is_verified is False
        assert result.reason is not None
        assert "historical data sample failed" in result.reason


def test_verify_mapping_rejects_invalid_ohlcv_sample(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database
    provider = FakeProvider(
        bars=[make_bar(date(2024, 1, 2), open=100.0, high=90.0, low=110.0, close=104.0)]
    )

    with factory() as session:
        seed_initial_instruments(session)
        result = verify_mapping(session, _aapl(session).id, "yfinance", provider)

        assert result.is_verified is False
        assert result.reason is not None
        assert "historical data sample failed" in result.reason
        assert "Invalid OHLCV bars" in result.reason


def test_verify_mapping_keeps_existing_verification_on_provider_error(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database
    provider = FakeProvider(metadata_error=ProviderUnavailableError("offline"))

    with factory() as session:
        seed_initial_instruments(session)
        mapping = session.scalar(
            select(InstrumentProviderMapping).where(
                InstrumentProviderMapping.instrument_id == _aapl(session).id
            )
        )
        assert mapping is not None
        mapping.is_verified = True
        mapping.verified_at = utc_now_naive()
        session.commit()

        result = verify_mapping(session, _aapl(session).id, "yfinance", provider)

        assert result.is_verified is True
        assert result.reason is not None
        assert "Provider metadata check failed" in result.reason
        session.refresh(mapping)
        assert mapping.is_verified is True


def test_verify_mapping_keeps_existing_verification_on_sample_error(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database
    provider = FakeProvider(bar_error=ProviderUnavailableError("offline"))

    with factory() as session:
        seed_initial_instruments(session)
        mapping = session.scalar(
            select(InstrumentProviderMapping).where(
                InstrumentProviderMapping.instrument_id == _aapl(session).id
            )
        )
        assert mapping is not None
        mapping.is_verified = True
        mapping.verified_at = utc_now_naive()
        session.commit()

        result = verify_mapping(session, _aapl(session).id, "yfinance", provider)

        assert result.is_verified is True
        assert result.reason is not None
        assert "historical data sample failed" in result.reason


def test_verify_mapping_raises_for_unknown_mapping(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _ = migrated_database

    with factory() as session:
        seed_initial_instruments(session)
        with pytest.raises(MappingNotFoundError):
            verify_mapping(session, _aapl(session).id, "other", FakeProvider(name="other"))
