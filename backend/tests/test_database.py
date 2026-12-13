"""Tests for SQLite engine, WAL mode, foreign key enforcement, and session lifecycle."""

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db.session import (
    check_db_readiness,
    create_db_engine,
    create_session_factory,
    get_db_from_session_factory,
)


def test_sqlite_engine_uses_wal_and_enforces_foreign_keys(tmp_path: Path) -> None:
    db_path = tmp_path / "isolated.db"
    engine = create_db_engine(f"sqlite:///{db_path.as_posix()}")

    try:
        readiness = check_db_readiness(engine)
        assert readiness == {
            "connected": True,
            "journal_mode": "wal",
            "foreign_keys": True,
        }

        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE parent (id INTEGER PRIMARY KEY)"))
            conn.execute(
                text(
                    "CREATE TABLE child ("
                    "id INTEGER PRIMARY KEY, "
                    "parent_id INTEGER NOT NULL REFERENCES parent(id)"
                    ")"
                )
            )

        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text("INSERT INTO child (id, parent_id) VALUES (1, 999)"))
    finally:
        engine.dispose()


def test_session_factory_yields_and_closes_cleanly(tmp_path: Path) -> None:
    db_path = tmp_path / "session.db"
    engine = create_db_engine(f"sqlite:///{db_path.as_posix()}")
    factory = create_session_factory(engine)

    try:
        gen = get_db_from_session_factory(factory)
        session = next(gen)
        result = session.execute(text("SELECT 42")).scalar_one()
        assert result == 42

        with pytest.raises(StopIteration):
            next(gen)
    finally:
        engine.dispose()
