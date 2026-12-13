"""Shared pytest fixtures using isolated temporary SQLite databases."""

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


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
