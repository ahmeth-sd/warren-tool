"""SQLite engine, session lifecycle, and pragma enforcement."""

from collections.abc import Generator
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker


def _ensure_sqlite_directory(database_url: str) -> None:
    url = make_url(database_url)
    if url.drivername.startswith("sqlite") and url.database and url.database != ":memory:":
        db_path = Path(url.database).expanduser()
        if not db_path.is_absolute():
            db_path = Path.cwd() / db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)


def create_db_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy engine configured for local-first SQLite usage."""
    _ensure_sqlite_directory(database_url)
    is_sqlite = make_url(database_url).drivername.startswith("sqlite")
    connect_args = {"check_same_thread": False} if is_sqlite else {}
    engine = create_engine(database_url, connect_args=connect_args, future=True)

    if is_sqlite:

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.execute("PRAGMA journal_mode = WAL")
            cursor.execute("PRAGMA busy_timeout = 5000")
            cursor.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a configured SQLAlchemy sessionmaker."""
    return sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


def check_db_readiness(engine: Engine) -> dict[str, Any]:
    """Verify database connectivity and active SQLite pragmas."""
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
        journal_mode = connection.execute(text("PRAGMA journal_mode")).scalar_one()
        foreign_keys = connection.execute(text("PRAGMA foreign_keys")).scalar_one()

    return {
        "connected": True,
        "journal_mode": str(journal_mode).lower(),
        "foreign_keys": bool(foreign_keys),
    }


def get_db_from_session_factory(
    session_factory: sessionmaker[Session],
) -> Generator[Session, None, None]:
    """Yield a database session and ensure it closes cleanly."""
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
