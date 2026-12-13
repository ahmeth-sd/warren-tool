"""Shared pytest fixtures using isolated temporary SQLite databases."""

from collections.abc import Generator
from pathlib import Path

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.core.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.main import create_app

BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture()
def isolated_db_url(tmp_path: Path) -> str:
    """Return a temporary SQLite URL so tests never touch user databases."""
    db_file = tmp_path / "test_marketscope.db"
    return f"sqlite:///{db_file.as_posix()}"


@pytest.fixture()
def test_settings(isolated_db_url: str) -> Settings:
    """Create isolated application settings for tests."""
    return Settings(
        _env_file=None,
        app_env="test",
        log_level="INFO",
        database_url=isolated_db_url,
        gemini_api_key=None,
    )


@pytest.fixture()
def client(test_settings: Settings) -> Generator[TestClient, None, None]:
    """Yield a FastAPI TestClient with active lifespan and isolated DB."""
    application = create_app(settings=test_settings)
    with TestClient(application) as test_client:
        yield test_client


@pytest.fixture()
def migrated_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[sessionmaker[Session], str], None, None]:
    """Yield a session factory and URL for a fully migrated temporary database."""
    db_file = tmp_path / "migrated.db"
    url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    command.upgrade(config, "head")
    engine = create_db_engine(url)
    factory = create_session_factory(engine)
    try:
        yield factory, url
    finally:
        engine.dispose()
        get_settings.cache_clear()
