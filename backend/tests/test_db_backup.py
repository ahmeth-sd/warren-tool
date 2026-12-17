"""Tests for SQLite online backup tooling, CLI, and API endpoints (M5)."""

import json
import shutil
import sqlite3
from collections.abc import Generator
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.time import utc_now_naive
from app.db.backup import (
    BackupError,
    UnsupportedDatabaseError,
    create_backup,
    default_backup_dir,
    list_backups,
    resolve_sqlite_path,
)
from app.db.backup import main as backup_cli_main
from app.db.models import Instrument, OHLCVBar
from app.db.session import create_db_engine, create_session_factory
from app.main import create_app
from app.services.instruments import seed_initial_instruments
from tests.support import FakeProvider


@pytest.fixture()
def seeded_database(
    migrated_database: tuple[sessionmaker[Session], str],
) -> Generator[tuple[sessionmaker[Session], str, int], None, None]:
    """Yield factory + url + AAPL id with 10 stored bars in an isolated DB."""
    factory, url = migrated_database
    with factory() as session:
        seed_initial_instruments(session)
        instrument = session.scalar(select(Instrument).where(Instrument.symbol == "AAPL"))
        assert instrument is not None
        instrument_id = instrument.id
        for i in range(10):
            session.add(
                OHLCVBar(
                    instrument_id=instrument_id,
                    timeframe="1d",
                    bar_date=date(2024, 1, 1) + timedelta(days=i),
                    bar_timestamp=(date(2024, 1, 1) + timedelta(days=i)).isoformat(),
                    open=100.0,
                    high=101.0,
                    low=99.0,
                    close=100.0,
                    adj_close=100.0,
                    volume=1000,
                    source_provider="yfinance",
                    fetched_at=utc_now_naive(),
                )
            )
        session.commit()
    yield factory, url, instrument_id


def test_create_backup_is_verified_and_counts_match(
    seeded_database: tuple[sessionmaker[Session], str, int], tmp_path: Path
) -> None:
    _factory, url, _instrument_id = seeded_database

    info = create_backup(url, backup_dir=tmp_path / "backups")

    assert info.integrity_check == "ok"
    assert info.path.is_file()
    assert info.size_bytes > 0
    assert info.table_counts["instruments"] >= 10
    assert info.table_counts["ohlcv_bars"] == 10


def test_backup_restores_to_a_working_database(
    seeded_database: tuple[sessionmaker[Session], str, int], tmp_path: Path
) -> None:
    factory, url, instrument_id = seeded_database
    info = create_backup(url, backup_dir=tmp_path / "backups")

    restored_path = tmp_path / "restored.db"
    shutil.copyfile(info.path, restored_path)

    connection = sqlite3.connect(restored_path)
    try:
        result = connection.execute("PRAGMA integrity_check").fetchone()
        assert result[0] == "ok"
        bar_count = connection.execute("SELECT COUNT(*) FROM ohlcv_bars").fetchone()[0]
    finally:
        connection.close()
    assert bar_count == 10

    # The restored file also opens cleanly through the application engine.
    engine = create_db_engine(f"sqlite:///{restored_path.as_posix()}")
    restored_factory = create_session_factory(engine)
    with restored_factory() as session:
        count = session.scalar(select(func.count()).select_from(OHLCVBar))
    engine.dispose()
    assert count == 10
    assert instrument_id > 0


def test_list_backups_returns_newest_first_with_integrity(
    seeded_database: tuple[sessionmaker[Session], str, int], tmp_path: Path
) -> None:
    _factory, url, _instrument_id = seeded_database
    backup_dir = tmp_path / "backups"
    first = create_backup(url, backup_dir=backup_dir)
    second = create_backup(url, backup_dir=backup_dir)

    assert first.filename != second.filename
    items = list_backups(backup_dir)
    assert [item.filename for item in items] == [second.filename, first.filename]
    assert all(item.integrity_check == "ok" for item in items)


def test_list_backups_on_missing_directory_returns_empty(tmp_path: Path) -> None:
    assert list_backups(tmp_path / "does-not-exist") == []


def test_create_backup_rejects_memory_database() -> None:
    with pytest.raises(UnsupportedDatabaseError):
        create_backup("sqlite:///:memory:")


def test_resolve_sqlite_path_rejects_non_sqlite() -> None:
    with pytest.raises(UnsupportedDatabaseError):
        resolve_sqlite_path("postgresql://localhost/db")


def test_create_backup_rejects_missing_source_file(tmp_path: Path) -> None:
    missing_url = f"sqlite:///{(tmp_path / 'missing.db').as_posix()}"
    with pytest.raises(BackupError):
        create_backup(missing_url, backup_dir=tmp_path / "backups")


def test_default_backup_dir_sits_next_to_database(
    seeded_database: tuple[sessionmaker[Session], str, int],
) -> None:
    _factory, url, _instrument_id = seeded_database
    assert default_backup_dir(url) == resolve_sqlite_path(url).parent / "backups"


def test_backup_cli_creates_verified_backup(
    seeded_database: tuple[sessionmaker[Session], str, int],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _factory, url, _instrument_id = seeded_database
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    try:
        exit_code = backup_cli_main(["--output-dir", str(tmp_path / "cli-backups")])
    finally:
        get_settings.cache_clear()

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["integrity_check"] == "ok"
    assert (tmp_path / "cli-backups" / payload["filename"]).is_file()


def make_client(url: str) -> TestClient:
    settings = Settings(
        _env_file=None,
        app_env="test",
        log_level="INFO",
        database_url=url,
        gemini_api_key=None,
    )
    app = create_app(settings=settings, market_data_provider=FakeProvider(bars=[]))
    return TestClient(app)


def test_backup_endpoints_create_and_list(
    seeded_database: tuple[sessionmaker[Session], str, int],
) -> None:
    _factory, url, _instrument_id = seeded_database
    with make_client(url) as client:
        created = client.post("/api/db/backup")
        assert created.status_code == 201
        body = created.json()
        assert body["integrity_check"] == "ok"
        assert body["filename"].startswith("marketscope-")
        assert body["table_counts"]["ohlcv_bars"] == 10

        listing = client.get("/api/db/backups")
        assert listing.status_code == 200
        items = listing.json()["items"]
        assert [item["filename"] for item in items] == [body["filename"]]
        assert items[0]["integrity_check"] == "ok"


def test_backup_endpoint_rejects_memory_database() -> None:
    with make_client("sqlite:///:memory:") as client:
        response = client.post("/api/db/backup")
        assert response.status_code == 422
