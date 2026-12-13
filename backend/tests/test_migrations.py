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
        assert version == "0003_market_data_reports"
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
