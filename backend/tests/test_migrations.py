"""Tests for the Alembic bootstrap and empty baseline migration."""

from collections.abc import Generator
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine

from alembic import command
from app.core.config import get_settings
from app.db.base import NAMING_CONVENTION, Base

BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture()
def alembic_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[Config, str], None, None]:
    """Point application settings at an isolated temporary SQLite database."""
    db_path = tmp_path / "migrations.db"
    url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    try:
        yield Config(str(BACKEND_DIR / "alembic.ini")), url
    finally:
        get_settings.cache_clear()


def _create_engine(url: str) -> Engine:
    return create_engine(url)


def test_base_metadata_uses_constraint_naming_convention() -> None:
    assert dict(Base.metadata.naming_convention) == NAMING_CONVENTION


def test_alembic_ini_has_no_database_url_or_secret() -> None:
    ini_text = (BACKEND_DIR / "alembic.ini").read_text(encoding="utf-8")

    assert "sqlalchemy.url" not in ini_text
    assert "://" not in ini_text


def test_full_schema_upgrade_and_downgrade(
    alembic_config: tuple[Config, str],
) -> None:
    config, url = alembic_config
    assert get_settings().database_url == url

    engine = _create_engine(url)
    try:
        command.upgrade(config, "head")

        assert set(inspect(engine).get_table_names()) == {
            "ai_reports",
            "alembic_version",
            "instrument_provider_mappings",
            "instruments",
            "ohlcv_bars",
            "sync_states",
            "watchlist_items",
        }
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
        assert version == "0004_multi_timeframe_bars"
    finally:
        engine.dispose()

    command.downgrade(config, "base")

    engine = _create_engine(url)
    try:
        assert inspect(engine).get_table_names() == ["alembic_version"]
        with engine.connect() as connection:
            versions = connection.execute(text("SELECT version_num FROM alembic_version")).all()
        assert versions == []
    finally:
        engine.dispose()


def test_0004_migration_preserves_daily_weekly_and_supports_intraday_round_trip(
    alembic_config: tuple[Config, str],
) -> None:
    config, url = alembic_config
    command.upgrade(config, "0003_market_data_reports")

    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO instruments "
                    "(id, symbol, exchange, currency, asset_type, name, timezone, is_active) "
                    "VALUES (1, 'AAPL', 'NASDAQ', 'USD', 'equity', 'Apple Inc.', "
                    "'America/New_York', 1)"
                )
            )
            for timeframe, bar_date, close in (
                ("1d", "2024-01-02", 100.0),
                ("1wk", "2024-01-05", 101.0),
            ):
                connection.execute(
                    text(
                        "INSERT INTO ohlcv_bars "
                        "(instrument_id, timeframe, bar_date, open, high, low, close, "
                        "adj_close, volume, source_provider, fetched_at) VALUES "
                        "(:instrument_id, :timeframe, :bar_date, :open, :high, :low, "
                        ":close, :close, 1000000, 'yfinance', '2024-01-06 00:00:00')"
                    ),
                    {
                        "instrument_id": 1,
                        "timeframe": timeframe,
                        "bar_date": bar_date,
                        "open": close,
                        "high": close + 1.0,
                        "low": close - 1.0,
                        "close": close,
                    },
                )
    finally:
        engine.dispose()

    command.upgrade(config, "head")

    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            rows = connection.execute(
                text(
                    "SELECT timeframe, bar_date, bar_timestamp, close FROM ohlcv_bars "
                    "ORDER BY timeframe, bar_timestamp"
                )
            ).all()
            assert rows == [
                ("1d", "2024-01-02", "2024-01-02", 100.0),
                ("1wk", "2024-01-05", "2024-01-05", 101.0),
            ]
            connection.execute(
                text(
                    "INSERT INTO ohlcv_bars "
                    "(instrument_id, timeframe, bar_timestamp, bar_date, open, high, low, "
                    "close, adj_close, volume, source_provider, fetched_at) VALUES "
                    "(1, '1h', '2024-01-02T09:30:00-05:00', '2024-01-02', "
                    "100, 101, 99, 100.5, 100.5, 1000, 'yfinance', '2024-01-02 15:00:00')"
                )
            )
            count = connection.execute(text("SELECT COUNT(*) FROM ohlcv_bars")).scalar_one()
            assert count == 3
    finally:
        engine.dispose()

    command.downgrade(config, "0003_market_data_reports")

    engine = _create_engine(url)
    try:
        inspector = inspect(engine)
        assert "bar_timestamp" not in {
            column["name"] for column in inspector.get_columns("ohlcv_bars")
        }
        with engine.connect() as connection:
            rows = connection.execute(
                text("SELECT timeframe, bar_date, close FROM ohlcv_bars ORDER BY timeframe")
            ).all()
        assert rows == [("1d", "2024-01-02", 100.0), ("1wk", "2024-01-05", 101.0)]
    finally:
        engine.dispose()

    command.upgrade(config, "head")

    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            count = connection.execute(text("SELECT COUNT(*) FROM ohlcv_bars")).scalar_one()
        assert count == 2
    finally:
        engine.dispose()


def test_alembic_uses_settings_instead_of_config_url(
    alembic_config: tuple[Config, str],
    tmp_path: Path,
) -> None:
    config, url = alembic_config
    assert get_settings().database_url == url

    decoy_path = tmp_path / "decoy.db"
    config.set_main_option("sqlalchemy.url", f"sqlite:///{decoy_path.as_posix()}")

    command.upgrade(config, "head")

    engine = _create_engine(url)
    try:
        assert "alembic_version" in inspect(engine).get_table_names()
    finally:
        engine.dispose()

    assert not decoy_path.exists()
