"""Tests for watchlist management API endpoints."""

from collections.abc import Generator
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.time import utc_now_naive
from app.db.models import Instrument, OHLCVBar, WatchlistItem
from app.main import create_app
from app.services.instruments import seed_initial_instruments
from tests.support import FakeProvider, make_bar


@pytest.fixture()
def watchlist_context(
    migrated_database: tuple[sessionmaker[Session], str],
) -> Generator[tuple[TestClient, FakeProvider, sessionmaker[Session]], None, None]:
    """Yield an API client with seeded instruments."""
    factory, url = migrated_database
    with factory() as session:
        seed_initial_instruments(session)

    provider = FakeProvider(bars=[make_bar(date(2024, 1, 2)), make_bar(date(2024, 1, 3))])
    settings = Settings(
        _env_file=None,
        app_env="test",
        log_level="INFO",
        database_url=url,
        gemini_api_key=None,
    )
    app = create_app(settings=settings, market_data_provider=provider)
    with TestClient(app) as client:
        yield client, provider, factory


def test_watchlist_empty_initially(watchlist_context) -> None:
    """Watchlist should be empty before any additions."""
    client, _, _ = watchlist_context
    response = client.get("/api/watchlist")
    assert response.status_code == 200
    assert response.json() == []


def test_watchlist_summary_empty(watchlist_context) -> None:
    """Watchlist summary should show zero counts initially."""
    client, _, _ = watchlist_context
    response = client.get("/api/watchlist/summary")
    assert response.status_code == 200
    data = response.json()
    assert data["total_count"] == 0
    assert data["active_count"] == 0


def test_add_instrument_to_watchlist(watchlist_context) -> None:
    """Add an instrument to the watchlist."""
    client, _, factory = watchlist_context
    with factory() as session:
        instrument = session.scalar(select(Instrument).order_by(Instrument.id))
        assert instrument is not None
        instrument_id = instrument.id
        symbol = instrument.symbol

    response = client.post("/api/watchlist", json={"instrument_id": instrument_id})
    assert response.status_code == 201
    data = response.json()
    assert data["instrument_id"] == instrument_id
    assert data["symbol"] == symbol
    assert data["sort_order"] == 0

    # Verify it's in the watchlist
    response = client.get("/api/watchlist")
    assert response.status_code == 200
    items = response.json()
    assert len(items) == 1
    assert items[0]["instrument_id"] == instrument_id


def test_add_duplicate_instrument_returns_409(watchlist_context) -> None:
    """Adding the same instrument twice should return 409 Conflict."""
    client, _, factory = watchlist_context
    with factory() as session:
        instrument = session.scalar(select(Instrument).order_by(Instrument.id))
        assert instrument is not None
        instrument_id = instrument.id

    client.post("/api/watchlist", json={"instrument_id": instrument_id})
    response = client.post("/api/watchlist", json={"instrument_id": instrument_id})
    assert response.status_code == 409


def test_add_nonexistent_instrument_returns_404(watchlist_context) -> None:
    """Adding a non-existent instrument should return 404."""
    client, _, _ = watchlist_context
    response = client.post("/api/watchlist", json={"instrument_id": 99999})
    assert response.status_code == 404


def test_remove_instrument_from_watchlist(watchlist_context) -> None:
    """Remove an instrument from the watchlist."""
    client, _, factory = watchlist_context
    with factory() as session:
        instrument = session.scalar(select(Instrument).order_by(Instrument.id))
        assert instrument is not None
        instrument_id = instrument.id

    client.post("/api/watchlist", json={"instrument_id": instrument_id})
    response = client.delete(f"/api/watchlist/{instrument_id}")
    assert response.status_code == 204

    response = client.get("/api/watchlist")
    assert response.json() == []


def test_remove_nonexistent_from_watchlist_returns_404(watchlist_context) -> None:
    """Removing an instrument not in watchlist should return 404."""
    client, _, _ = watchlist_context
    response = client.delete("/api/watchlist/99999")
    assert response.status_code == 404


def test_watchlist_order_by_sort_order(watchlist_context) -> None:
    """Watchlist items should be returned in sort_order order."""
    client, _, factory = watchlist_context
    with factory() as session:
        instruments = list(session.scalars(select(Instrument).order_by(Instrument.id).limit(3)))
        assert len(instruments) == 3

    # Add in order - first added gets sort_order 0
    for inst in instruments:
        client.post("/api/watchlist", json={"instrument_id": inst.id})

    response = client.get("/api/watchlist")
    items = response.json()
    # Should be ordered by sort_order (first added gets 0, 1, 2)
    assert items[0]["instrument_id"] == instruments[0].id
    assert items[1]["instrument_id"] == instruments[1].id
    assert items[2]["instrument_id"] == instruments[2].id
    assert items[0]["sort_order"] == 0
    assert items[1]["sort_order"] == 1
    assert items[2]["sort_order"] == 2


def test_reorder_watchlist(watchlist_context) -> None:
    """Reorder watchlist items with bulk update."""
    client, _, factory = watchlist_context
    with factory() as session:
        instruments = list(session.scalars(select(Instrument).order_by(Instrument.id).limit(3)))
    for inst in instruments:
        client.post("/api/watchlist", json={"instrument_id": inst.id})

    # Reverse the order
    new_order = [
        {"instrument_id": instruments[2].id, "sort_order": 0},
        {"instrument_id": instruments[1].id, "sort_order": 1},
        {"instrument_id": instruments[0].id, "sort_order": 2},
    ]
    response = client.patch("/api/watchlist/reorder", json={"items": new_order})
    assert response.status_code == 200

    response = client.get("/api/watchlist")
    items = response.json()
    assert items[0]["instrument_id"] == instruments[2].id
    assert items[1]["instrument_id"] == instruments[1].id
    assert items[2]["instrument_id"] == instruments[0].id


def test_reorder_missing_item_returns_404(watchlist_context) -> None:
    """Reorder with an item not in watchlist should return 404."""
    client, _, factory = watchlist_context
    with factory() as session:
        instruments = list(session.scalars(select(Instrument).order_by(Instrument.id).limit(2)))
    for inst in instruments:
        client.post("/api/watchlist", json={"instrument_id": inst.id})

    # Try to reorder with a non-watchlist instrument
    new_order = [
        {"instrument_id": instruments[0].id, "sort_order": 0},
        {"instrument_id": 99999, "sort_order": 1},
    ]
    response = client.patch("/api/watchlist/reorder", json={"items": new_order})
    assert response.status_code == 404


def test_reorder_duplicate_sort_order_returns_422(watchlist_context) -> None:
    """Reorder with duplicate sort_order values should return 422."""
    client, _, factory = watchlist_context
    with factory() as session:
        instruments = list(session.scalars(select(Instrument).order_by(Instrument.id).limit(2)))
    for inst in instruments:
        client.post("/api/watchlist", json={"instrument_id": inst.id})

    new_order = [
        {"instrument_id": instruments[0].id, "sort_order": 0},
        {"instrument_id": instruments[1].id, "sort_order": 0},  # Duplicate
    ]
    response = client.patch("/api/watchlist/reorder", json={"items": new_order})
    assert response.status_code == 422


def test_search_instruments(watchlist_context) -> None:
    """Search instruments by symbol or name."""
    client, _, _ = watchlist_context
    response = client.get("/api/watchlist/search?q=VWRA")
    assert response.status_code == 200
    results = response.json()
    assert len(results) >= 1
    assert results[0]["symbol"] == "VWRA"
    assert "is_in_watchlist" in results[0]


def test_search_instruments_shows_watchlist_flag(watchlist_context) -> None:
    """Search results should include is_in_watchlist flag."""
    client, _, factory = watchlist_context
    with factory() as session:
        instrument = session.scalar(select(Instrument).where(Instrument.symbol == "AAPL"))
        assert instrument is not None
        instrument_id = instrument.id

    # Not in watchlist yet
    response = client.get("/api/watchlist/search?q=AAPL")
    results = response.json()
    assert results[0]["is_in_watchlist"] is False

    # Add to watchlist
    client.post("/api/watchlist", json={"instrument_id": instrument_id})

    # Now should be flagged
    response = client.get("/api/watchlist/search?q=AAPL")
    results = response.json()
    assert results[0]["is_in_watchlist"] is True


def test_search_case_insensitive(watchlist_context) -> None:
    """Search should be case-insensitive."""
    client, _, _ = watchlist_context
    response = client.get("/api/watchlist/search?q=vwra")
    assert response.status_code == 200
    results = response.json()
    assert len(results) >= 1
    assert results[0]["symbol"] == "VWRA"


def test_remove_does_not_delete_instrument_or_data(watchlist_context) -> None:
    """Removing from watchlist should not delete the instrument or OHLCV data."""
    client, _, factory = watchlist_context
    with factory() as session:
        instrument = session.scalar(select(Instrument).order_by(Instrument.id))
        assert instrument is not None
        instrument_id = instrument.id
        session.add(
            OHLCVBar(
                instrument_id=instrument_id,
                timeframe="1d",
                bar_date=date(2024, 1, 2),
                bar_timestamp=date(2024, 1, 2).isoformat(),
                open=100.0,
                high=105.0,
                low=99.0,
                close=104.0,
                adj_close=104.0,
                volume=1_000_000,
                source_provider="yfinance",
                fetched_at=utc_now_naive(),
            )
        )
        session.commit()

    client.post("/api/watchlist", json={"instrument_id": instrument_id})
    assert client.delete(f"/api/watchlist/{instrument_id}").status_code == 204

    # Instrument and OHLCV data should still exist; only the watchlist row is gone.
    with factory() as session:
        assert session.get(Instrument, instrument_id) is not None
        assert (
            session.scalar(select(OHLCVBar).where(OHLCVBar.instrument_id == instrument_id))
            is not None
        )
        assert (
            session.scalar(
                select(WatchlistItem).where(WatchlistItem.instrument_id == instrument_id)
            )
            is None
        )


def test_remove_uses_instrument_id_not_watchlist_row_id(watchlist_context) -> None:
    """Removal must look up by instrument_id even when watchlist row PKs differ."""
    client, _, factory = watchlist_context
    with factory() as session:
        # Pick an instrument whose id differs from the first WatchlistItem PK (1).
        instrument = session.scalar(
            select(Instrument).where(Instrument.id != 1).order_by(Instrument.id.desc())
        )
        assert instrument is not None
        instrument_id = instrument.id

    assert client.post("/api/watchlist", json={"instrument_id": instrument_id}).status_code == 201
    with factory() as session:
        item = session.scalar(select(WatchlistItem))
        assert item is not None
        assert item.id != instrument_id

    assert client.delete(f"/api/watchlist/{instrument_id}").status_code == 204
    assert client.get("/api/watchlist").json() == []


def test_add_after_removal_appends_without_duplicate_order(watchlist_context) -> None:
    """Re-adding after a removal should append after the current maximum order."""
    client, _, factory = watchlist_context
    with factory() as session:
        instruments = list(session.scalars(select(Instrument).order_by(Instrument.id).limit(3)))

    for inst in instruments[:2]:
        client.post("/api/watchlist", json={"instrument_id": inst.id})
    client.delete(f"/api/watchlist/{instruments[0].id}")
    response = client.post("/api/watchlist", json={"instrument_id": instruments[2].id})
    assert response.status_code == 201

    items = client.get("/api/watchlist").json()
    assert [item["instrument_id"] for item in items] == [instruments[1].id, instruments[2].id]
    assert [item["sort_order"] for item in items] == [1, 2]


def test_reorder_requires_complete_contiguous_list(watchlist_context) -> None:
    """Reorder must reject partial lists, duplicates, unknown IDs, and gaps."""
    client, _, factory = watchlist_context
    with factory() as session:
        instruments = list(session.scalars(select(Instrument).order_by(Instrument.id).limit(3)))
    for inst in instruments:
        client.post("/api/watchlist", json={"instrument_id": inst.id})

    a, b, c = (inst.id for inst in instruments)

    incomplete = [
        {"instrument_id": a, "sort_order": 0},
        {"instrument_id": b, "sort_order": 1},
    ]
    assert client.patch("/api/watchlist/reorder", json={"items": incomplete}).status_code == 422

    duplicate_instrument = [
        {"instrument_id": a, "sort_order": 0},
        {"instrument_id": a, "sort_order": 1},
        {"instrument_id": c, "sort_order": 2},
    ]
    assert (
        client.patch("/api/watchlist/reorder", json={"items": duplicate_instrument}).status_code
        == 422
    )

    gap = [
        {"instrument_id": a, "sort_order": 0},
        {"instrument_id": b, "sort_order": 2},
        {"instrument_id": c, "sort_order": 3},
    ]
    assert client.patch("/api/watchlist/reorder", json={"items": gap}).status_code == 422

    unknown = [
        {"instrument_id": a, "sort_order": 0},
        {"instrument_id": b, "sort_order": 1},
        {"instrument_id": 99999, "sort_order": 2},
    ]
    assert client.patch("/api/watchlist/reorder", json={"items": unknown}).status_code == 404

    # The original order must remain intact after rejected reorder requests.
    items = client.get("/api/watchlist").json()
    assert [item["instrument_id"] for item in items] == [a, b, c]
    assert [item["sort_order"] for item in items] == [0, 1, 2]
