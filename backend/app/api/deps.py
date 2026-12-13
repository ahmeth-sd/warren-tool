"""FastAPI dependency helpers."""

from collections.abc import Generator

from fastapi import Request
from sqlalchemy.orm import Session

from app.db.session import get_db_from_session_factory


def get_db(request: Request) -> Generator[Session, None, None]:
    """Yield a SQLAlchemy session from app state."""
    yield from get_db_from_session_factory(request.app.state.session_factory)
