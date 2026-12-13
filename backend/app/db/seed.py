"""Seed initial instruments and provider mappings.

Run from the backend directory with:
    uv run python -m app.db.seed
"""

from app.core.config import get_settings
from app.db.session import create_db_engine, create_session_factory
from app.services.instruments import seed_initial_instruments


def main() -> None:
    """Apply the idempotent initial instrument seed."""
    settings = get_settings()
    engine = create_db_engine(settings.database_url)
    try:
        factory = create_session_factory(engine)
        with factory() as session:
            result = seed_initial_instruments(session)
    finally:
        engine.dispose()

    print(
        "Seed complete: "
        f"{result.instruments_created} instruments and "
        f"{result.mappings_created} provider mappings created."
    )


if __name__ == "__main__":
    main()
