"""API tests for M8 portfolio ledger, manual assets, valuations and FX."""

from __future__ import annotations

from collections.abc import Generator
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.time import utc_now_naive
from app.db.models import Instrument, OHLCVBar
from app.main import create_app
from app.providers.base import MarketDataProviderError, ProviderBar
from app.services.instruments import seed_initial_instruments
from tests.support import FakeProvider

BASE = "/api/portfolio"


@pytest.fixture()
def portfolio_context(
    migrated_database: tuple[sessionmaker[Session], str],
) -> Generator[tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]], None, None]:
    factory, url = migrated_database
    with factory() as session:
        seed_initial_instruments(session)
        ids = {
            instrument.symbol: instrument.id
            for instrument in session.scalars(select(Instrument)).all()
        }
    provider = FakeProvider(bars=[])
    settings = Settings(
        _env_file=None,
        app_env="test",
        log_level="INFO",
        database_url=url,
        gemini_api_key=None,
    )
    app = create_app(settings=settings, market_data_provider=provider)
    with TestClient(app) as client:
        yield client, provider, factory, ids


def make_account(
    client: TestClient,
    name: str = "Ana Hesap",
    currency: str = "TRY",
    *,
    broker: str | None = "Test Broker",
    account_type: str = "broker",
) -> dict:
    response = client.post(
        f"{BASE}/accounts",
        json={
            "name": name,
            "currency": currency,
            "broker": broker,
            "account_type": account_type,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def post_tx(client: TestClient, **payload) -> dict:
    response = client.post(f"{BASE}/transactions", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def add_fx(
    client: TestClient,
    base: str,
    quote: str,
    rate: float,
    as_of: str = "2026-06-03",
) -> dict:
    response = client.post(
        f"{BASE}/fx-rates",
        json={
            "base_currency": base,
            "quote_currency": quote,
            "rate": rate,
            "as_of_date": as_of,
        },
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def insert_daily_bar(
    factory: sessionmaker[Session],
    instrument_id: int,
    bar_date: date,
    close: float,
) -> None:
    with factory() as session:
        session.add(
            OHLCVBar(
                instrument_id=instrument_id,
                timeframe="1d",
                bar_date=bar_date,
                bar_timestamp=bar_date.isoformat(),
                open=close - 1,
                high=close + 2,
                low=close - 2,
                close=close,
                adj_close=close,
                volume=1_000_000,
                source_provider="yfinance",
                fetched_at=utc_now_naive(),
            )
        )
        session.commit()


def get_overview(client: TestClient, display_currency: str = "TRY") -> dict:
    response = client.get(f"{BASE}", params={"display_currency": display_currency})
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------------------
# Empty state and accounts
# ---------------------------------------------------------------------------


def test_empty_portfolio_is_valid_initial_state(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, _factory, _ids = portfolio_context
    overview = get_overview(client)
    assert overview["display_currency"] == "TRY"
    assert overview["summary"]["total_value"] == 0
    assert overview["summary"]["total_cost_basis"] == 0
    assert overview["summary"]["unrealized_pnl"] == 0
    assert overview["summary"]["realized_pnl"] == 0
    assert overview["summary"]["position_count"] == 0
    assert overview["summary"]["account_count"] == 0
    assert overview["summary"]["missing_price_count"] == 0
    assert overview["summary"]["missing_fx_count"] == 0
    assert overview["summary"]["warnings"] == []
    assert overview["accounts"] == []
    assert overview["positions"] == []
    assert overview["allocation_by_asset"] == []
    assert overview["allocation_by_currency"] == []
    assert overview["fx_rates"] == []

    invalid = client.get(f"{BASE}", params={"display_currency": "GBP"})
    assert invalid.status_code == 422


def test_account_crud_validation_and_duplicate_name(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, _factory, _ids = portfolio_context

    account = make_account(client, "Ana Hesap", "TRY")
    assert account["name"] == "Ana Hesap"
    assert account["currency"] == "TRY"
    assert account["is_active"] is True

    duplicate = client.post(
        f"{BASE}/accounts",
        json={"name": "ana hesap", "currency": "TRY"},
    )
    assert duplicate.status_code == 409

    bad_currency = client.post(f"{BASE}/accounts", json={"name": "Sterlin", "currency": "GBP"})
    assert bad_currency.status_code == 422

    bad_type = client.post(
        f"{BASE}/accounts",
        json={"name": "Garip", "currency": "USD", "account_type": "weird"},
    )
    assert bad_type.status_code == 422

    listed = client.get(f"{BASE}/accounts")
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [account["id"]]

    patched = client.patch(
        f"{BASE}/accounts/{account['id']}",
        json={
            "name": "Ana Hesap USD",
            "broker": "Yeni Broker",
            "account_type": "bank",
            "currency": "USD",
            "note": "güncellendi",
            "is_active": False,
        },
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["name"] == "Ana Hesap USD"
    assert body["broker"] == "Yeni Broker"
    assert body["account_type"] == "bank"
    assert body["currency"] == "USD"
    assert body["note"] == "güncellendi"
    assert body["is_active"] is False

    missing_patch = client.patch(f"{BASE}/accounts/9999", json={"name": "Yok"})
    assert missing_patch.status_code == 404

    deleted = client.delete(f"{BASE}/accounts/{account['id']}")
    assert deleted.status_code == 204
    assert client.get(f"{BASE}/accounts").json() == []
    assert client.delete(f"{BASE}/accounts/{account['id']}").status_code == 404


def test_account_with_transactions_cannot_be_deleted_or_change_currency(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, _factory, _ids = portfolio_context
    account = make_account(client, "Kilitli Hesap", "USD")
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="DEPOSIT",
        executed_at="2026-01-01T10:00:00",
        quantity=100,
        currency="USD",
    )

    change_currency = client.patch(f"{BASE}/accounts/{account['id']}", json={"currency": "TRY"})
    assert change_currency.status_code == 409

    delete = client.delete(f"{BASE}/accounts/{account['id']}")
    assert delete.status_code == 409

    # Re-activating / renaming without touching currency is still fine.
    rename = client.patch(
        f"{BASE}/accounts/{account['id']}",
        json={"name": "Yeniden Adlandırılmış", "is_active": False},
    )
    assert rename.status_code == 200


# ---------------------------------------------------------------------------
# Ledger flow, overview, multi-currency valuation
# ---------------------------------------------------------------------------


def test_full_ledger_overview_multicurrency_and_effects(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, ids = portfolio_context
    account = make_account(client, "TRY Broker", "TRY")

    post_tx(
        client,
        account_id=account["id"],
        transaction_type="DEPOSIT",
        executed_at="2026-01-01T10:00:00",
        quantity=100000,
        currency="TRY",
        note="başlangıç",
    )
    buy = post_tx(
        client,
        account_id=account["id"],
        transaction_type="BUY",
        executed_at="2026-01-10T10:00:00",
        quantity=10,
        unit_price=100,
        fee=5,
        currency="USD",
        fx_rate=30,
        instrument_id=ids["AAPL"],
        note="ilk alış",
    )
    assert buy["symbol"] == "AAPL"
    assert buy["asset_kind"] == "instrument"
    assert buy["account_name"] == "TRY Broker"

    post_tx(
        client,
        account_id=account["id"],
        transaction_type="SELL",
        executed_at="2026-02-10T10:00:00",
        quantity=4,
        unit_price=130,
        fee=2,
        currency="USD",
        fx_rate=31,
        instrument_id=ids["AAPL"],
    )
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="DIVIDEND",
        executed_at="2026-03-10T10:00:00",
        quantity=20,
        fee=2,
        currency="USD",
        fx_rate=30,
        instrument_id=ids["AAPL"],
    )

    add_fx(client, "USD", "TRY", 32, "2026-06-03")
    insert_daily_bar(factory, ids["AAPL"], date(2026, 6, 3), 120.0)

    overview = get_overview(client, "TRY")
    summary = overview["summary"]
    assert summary["display_currency"] == "TRY"
    assert summary["total_cash_value"] == 86448
    assert summary["total_positions_value"] == 23040
    assert summary["total_value"] == 109488
    assert summary["total_cost_basis"] == 18090
    assert summary["unrealized_pnl"] == 4950
    assert summary["unrealized_price_effect"] == 3744
    assert summary["unrealized_fx_effect"] == 1206
    assert summary["realized_pnl"] == 3998
    assert summary["realized_price_effect"] == 3596
    assert summary["realized_fx_effect"] == 402
    assert summary["dividend_income"] == 540
    assert summary["fees"] == 272
    assert summary["position_count"] == 1
    assert summary["account_count"] == 1
    assert summary["missing_price_count"] == 0
    assert summary["missing_fx_count"] == 0
    assert summary["warnings"] == []

    position = overview["positions"][0]
    assert position["symbol"] == "AAPL"
    assert position["currency"] == "USD"
    assert position["quantity"] == 6
    assert position["avg_cost"] == 100.5
    assert position["cost_basis"] == 603
    assert position["current_price"] == 120
    assert position["price_source"] == "yfinance"
    assert position["market_value"] == 720
    assert position["unrealized_pnl"] == 117
    assert position["realized_pnl"] == 116
    assert position["dividends"] == 18
    assert position["market_value_display"] == 23040
    assert position["cost_basis_display"] == 18090
    assert position["unrealized_pnl_display"] == 4950
    assert position["price_effect_display"] == 3744
    assert position["fx_effect_display"] == 1206
    assert position["realized_pnl_display"] == 3998
    assert position["dividends_display"] == 540
    assert position["fees_display"] == 272
    assert position["warnings"] == []

    account_data = overview["accounts"][0]
    assert account_data["cash_balance"] == 86448
    assert account_data["cash_balance_display"] == 86448
    assert account_data["deposits"] == 100000
    assert account_data["dividends_net"] == 540
    assert account_data["fees_total"] == 272
    assert account_data["transaction_count"] == 4

    allocations = {entry["label"]: entry for entry in overview["allocation_by_asset"]}
    assert allocations["AAPL"]["value"] == 23040
    assert allocations["Nakit"]["value"] == 86448
    currency_alloc = {entry["label"]: entry for entry in overview["allocation_by_currency"]}
    assert currency_alloc["USD"]["value"] == 23040
    assert currency_alloc["TRY"]["value"] == 86448

    # Display conversion does not touch stored trade-time rates.
    usd_overview = get_overview(client, "USD")
    assert usd_overview["summary"]["total_value"] == pytest.approx(109488 / 32)
    assert usd_overview["summary"]["realized_pnl"] == pytest.approx(3998 / 32)

    # Transaction history newest first, with filters.
    history = client.get(f"{BASE}/transactions")
    assert history.status_code == 200
    assert [row["transaction_type"] for row in history.json()] == [
        "DIVIDEND",
        "SELL",
        "BUY",
        "DEPOSIT",
    ]
    only_buy = client.get(
        f"{BASE}/transactions",
        params={"account_id": account["id"], "transaction_type": "BUY"},
    )
    assert [row["transaction_type"] for row in only_buy.json()] == ["BUY"]
    invalid_type = client.get(f"{BASE}/transactions", params={"transaction_type": "BOGUS"})
    assert invalid_type.status_code == 422


def test_edit_transaction_recalculates_positions_and_prices(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, ids = portfolio_context
    account = make_account(client, "TRY Broker", "TRY")
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="DEPOSIT",
        executed_at="2026-01-01T10:00:00",
        quantity=100000,
        currency="TRY",
    )
    buy = post_tx(
        client,
        account_id=account["id"],
        transaction_type="BUY",
        executed_at="2026-01-10T10:00:00",
        quantity=10,
        unit_price=100,
        fee=5,
        currency="USD",
        fx_rate=30,
        instrument_id=ids["AAPL"],
    )
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="SELL",
        executed_at="2026-02-10T10:00:00",
        quantity=4,
        unit_price=130,
        fee=2,
        currency="USD",
        fx_rate=31,
        instrument_id=ids["AAPL"],
    )
    add_fx(client, "USD", "TRY", 32, "2026-06-03")
    insert_daily_bar(factory, ids["AAPL"], date(2026, 6, 3), 120.0)

    updated = client.put(
        f"{BASE}/transactions/{buy['id']}",
        json={
            "account_id": account["id"],
            "transaction_type": "BUY",
            "executed_at": "2026-01-10T10:00:00",
            "quantity": 10,
            "unit_price": 105,
            "fee": 5,
            "currency": "USD",
            "fx_rate": 30,
            "instrument_id": ids["AAPL"],
            "note": "düzeltildi",
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["unit_price"] == 105
    assert updated.json()["note"] == "düzeltildi"

    overview = get_overview(client, "TRY")
    position = overview["positions"][0]
    assert position["avg_cost"] == 105.5
    assert position["cost_basis_display"] == 18990
    assert position["unrealized_pnl_display"] == 4050
    assert position["price_effect_display"] == 2784
    assert position["fx_effect_display"] == 1266
    assert position["realized_pnl"] == 96
    assert position["realized_pnl_display"] == 3398
    assert overview["summary"]["realized_price_effect"] == 2976
    assert overview["summary"]["realized_fx_effect"] == 422

    missing = client.put(
        f"{BASE}/transactions/99999",
        json={
            "account_id": account["id"],
            "transaction_type": "DEPOSIT",
            "executed_at": "2026-01-01T10:00:00",
            "quantity": 10,
            "currency": "TRY",
        },
    )
    assert missing.status_code == 404


def test_transaction_validation_duplicate_guard_and_delete_revalidation(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, _factory, ids = portfolio_context
    account = make_account(client, "USD Broker", "USD")
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="DEPOSIT",
        executed_at="2026-01-01T10:00:00",
        quantity=10000,
        currency="USD",
    )

    buy_payload = {
        "account_id": account["id"],
        "transaction_type": "BUY",
        "executed_at": "2026-01-05T10:00:00",
        "quantity": 3,
        "unit_price": 100,
        "currency": "USD",
        "instrument_id": ids["AAPL"],
    }
    first = post_tx(client, **buy_payload)
    assert first["fx_rate"] == 1
    assert first["account_currency"] == "USD"

    duplicate = client.post(f"{BASE}/transactions", json=buy_payload)
    assert duplicate.status_code == 409
    assert "mükerrer" in duplicate.json()["detail"].lower()

    allowed = client.post(
        f"{BASE}/transactions", params={"allow_duplicate": True}, json=buy_payload
    )
    assert allowed.status_code == 201
    second = allowed.json()

    # Pydantic/business validation boundaries.
    invalid_cases = [
        {**buy_payload, "quantity": 0},
        {**buy_payload, "quantity": -1},
        {**buy_payload, "unit_price": 0},
        {**buy_payload, "fee": -1},
        {**buy_payload, "currency": "EUR"},
        {**buy_payload, "instrument_id": None},
        {**buy_payload, "manual_asset_id": 1},
        {**buy_payload, "account_id": 9999},
        {**buy_payload, "transaction_type": "BOGUS"},
        {**buy_payload, "executed_at": "not-a-date"},
    ]
    for payload in invalid_cases:
        response = client.post(f"{BASE}/transactions", json=payload)
        assert response.status_code == 422, (payload, response.text)

    # Cross-currency buy without trade-time fx is rejected; zero fx too.
    cross_account = make_account(client, "TRY Kasa", "TRY")
    cross_payload = {
        "account_id": cross_account["id"],
        "transaction_type": "BUY",
        "executed_at": "2026-01-05T10:00:00",
        "quantity": 1,
        "unit_price": 100,
        "currency": "USD",
        "instrument_id": ids["AAPL"],
    }
    assert client.post(f"{BASE}/transactions", json=cross_payload).status_code == 422
    assert (
        client.post(f"{BASE}/transactions", json={**cross_payload, "fx_rate": 0}).status_code == 422
    )

    # Cash-only rules.
    for payload in (
        {
            "account_id": cross_account["id"],
            "transaction_type": "DEPOSIT",
            "executed_at": "2026-01-01T10:00:00",
            "quantity": 10,
            "currency": "TRY",
            "instrument_id": ids["AAPL"],
        },
        {
            "account_id": cross_account["id"],
            "transaction_type": "DEPOSIT",
            "executed_at": "2026-01-01T10:00:00",
            "quantity": 10,
            "currency": "USD",
        },
        {
            "account_id": cross_account["id"],
            "transaction_type": "DEPOSIT",
            "executed_at": "2026-01-01T10:00:00",
            "quantity": 10,
            "unit_price": 2,
            "currency": "TRY",
        },
        {
            "account_id": cross_account["id"],
            "transaction_type": "DEPOSIT",
            "executed_at": "2026-01-01T10:00:00",
            "quantity": 10,
            "fee": 1,
            "currency": "TRY",
        },
    ):
        assert client.post(f"{BASE}/transactions", json=payload).status_code == 422

    # Two buys of 3 each = 6; sell 5 succeeds, sell 7 fails.
    sell_payload = {
        "account_id": account["id"],
        "transaction_type": "SELL",
        "executed_at": "2026-02-01T10:00:00",
        "quantity": 5,
        "unit_price": 110,
        "currency": "USD",
        "instrument_id": ids["AAPL"],
    }
    assert (
        client.post(f"{BASE}/transactions", json={**sell_payload, "quantity": 7}).status_code == 422
    )
    sell = post_tx(client, **sell_payload)

    # Editing the first buy down to 1 would leave 1+3=4 < 5 sold -> rejected.
    invalid_edit = client.put(
        f"{BASE}/transactions/{first['id']}",
        json={**buy_payload, "quantity": 1},
    )
    assert invalid_edit.status_code == 422
    unchanged = client.get(f"{BASE}/transactions", params={"account_id": account["id"]})
    buy_rows = [row for row in unchanged.json() if row["transaction_type"] == "BUY"]
    assert sorted(row["quantity"] for row in buy_rows) == [3, 3]

    # Moving the sell before any buy is also rejected by chronological replay.
    early_sell = client.put(
        f"{BASE}/transactions/{sell['id']}",
        json={**sell_payload, "executed_at": "2025-12-01T10:00:00"},
    )
    assert early_sell.status_code == 422

    # Deleting the first buy while sell 5 only has 3 available -> 409.
    blocked_delete = client.delete(f"{BASE}/transactions/{first['id']}")
    assert blocked_delete.status_code == 409

    # After removing the sell, deleting the buy works.
    assert client.delete(f"{BASE}/transactions/{sell['id']}").status_code == 204
    assert client.delete(f"{BASE}/transactions/{first['id']}").status_code == 204
    assert client.delete(f"{BASE}/transactions/{second['id']}").status_code == 204
    assert client.delete(f"{BASE}/transactions/{second['id']}").status_code == 404

    overview = get_overview(client, "USD")
    assert overview["summary"]["position_count"] == 0
    assert overview["summary"]["total_cash_value"] == 10000
    assert overview["summary"]["total_value"] == 10000


# ---------------------------------------------------------------------------
# Transfers
# ---------------------------------------------------------------------------


def test_transfers_net_zero_and_cross_currency_requires_rate(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, _factory, _ids = portfolio_context
    source = make_account(client, "USD Kaynak", "USD")
    target_same = make_account(client, "USD Hedef", "USD")
    target_try = make_account(client, "TRY Hedef", "TRY")
    post_tx(
        client,
        account_id=source["id"],
        transaction_type="DEPOSIT",
        executed_at="2026-01-01T10:00:00",
        quantity=1000,
        currency="USD",
    )

    same_transfer = post_tx(
        client,
        account_id=source["id"],
        transaction_type="TRANSFER",
        executed_at="2026-01-02T10:00:00",
        quantity=300,
        currency="USD",
        transfer_account_id=target_same["id"],
    )
    assert same_transfer["fx_rate"] == 1
    assert same_transfer["transfer_account_name"] == "USD Hedef"

    wrong_same_rate = client.post(
        f"{BASE}/transactions",
        json={
            "account_id": source["id"],
            "transaction_type": "TRANSFER",
            "executed_at": "2026-01-03T10:00:00",
            "quantity": 10,
            "currency": "USD",
            "fx_rate": 2,
            "transfer_account_id": target_same["id"],
        },
    )
    assert wrong_same_rate.status_code == 422

    cross_base = {
        "account_id": source["id"],
        "transaction_type": "TRANSFER",
        "executed_at": "2026-01-04T10:00:00",
        "quantity": 200,
        "currency": "USD",
        "transfer_account_id": target_try["id"],
    }
    assert client.post(f"{BASE}/transactions", json=cross_base).status_code == 422

    self_transfer = client.post(
        f"{BASE}/transactions",
        json={**cross_base, "fx_rate": 32, "transfer_account_id": source["id"]},
    )
    assert self_transfer.status_code == 422

    cross = post_tx(client, **cross_base, fx_rate=32, note="kurlu transfer")
    assert cross["fx_rate"] == 32

    add_fx(client, "USD", "TRY", 32, "2026-06-03")
    overview = get_overview(client, "TRY")
    accounts = {row["name"]: row for row in overview["accounts"]}
    assert accounts["USD Kaynak"]["cash_balance"] == 500
    assert accounts["USD Hedef"]["cash_balance"] == 300
    assert accounts["TRY Hedef"]["cash_balance"] == 6400
    # Transfer moves value without creating income/expense: total stays 1000 USD * 32.
    assert overview["summary"]["total_cash_value"] == 32000
    assert overview["summary"]["total_value"] == 32000
    assert overview["summary"]["dividend_income"] == 0
    assert overview["summary"]["fees"] == 0

    destination_history = client.get(
        f"{BASE}/transactions", params={"account_id": target_try["id"]}
    )
    assert [row["transaction_type"] for row in destination_history.json()] == ["TRANSFER"]


# ---------------------------------------------------------------------------
# FX endpoints
# ---------------------------------------------------------------------------


def test_fx_manual_upsert_and_provider_refresh_with_partial_failure(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, provider, _factory, _ids = portfolio_context

    assert client.get(f"{BASE}/fx-rates").json() == []

    created = client.post(
        f"{BASE}/fx-rates",
        json={
            "base_currency": "USD",
            "quote_currency": "TRY",
            "rate": 32.5,
            "as_of_date": "2026-06-01",
            "note": "elle",
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["created"] is True
    assert created.json()["rate"]["rate"] == 32.5
    assert created.json()["rate"]["source"] == "manual"

    updated = client.post(
        f"{BASE}/fx-rates",
        json={
            "base_currency": "USD",
            "quote_currency": "TRY",
            "rate": 33,
            "as_of_date": "2026-06-01",
        },
    )
    assert updated.status_code == 200
    assert updated.json()["created"] is False
    assert updated.json()["rate"]["rate"] == 33

    for payload in (
        {"base_currency": "USD", "quote_currency": "USD", "rate": 1},
        {"base_currency": "USD", "quote_currency": "GBP", "rate": 1},
        {"base_currency": "USD", "quote_currency": "TRY", "rate": 0},
    ):
        assert client.post(f"{BASE}/fx-rates", json=payload).status_code == 422

    def fx_bars(symbol: str, timeframe: str, start: date | None) -> list[ProviderBar]:
        assert timeframe == "1d"
        if symbol == "USDTRY=X":
            return [
                ProviderBar(
                    bar_date=date(2026, 6, 2),
                    open=33.0,
                    high=34.0,
                    low=32.0,
                    close=33.5,
                    adj_close=33.5,
                    volume=1,
                ),
                ProviderBar(
                    bar_date=date(2026, 6, 3),
                    open=34.0,
                    high=35.0,
                    low=33.0,
                    close=34.5,
                    adj_close=34.5,
                    volume=1,
                ),
            ]
        if symbol == "EURTRY=X":
            return [
                ProviderBar(
                    bar_date=date(2026, 6, 3),
                    open=37.0,
                    high=38.0,
                    low=36.0,
                    close=37.25,
                    adj_close=37.25,
                    volume=1,
                )
            ]
        raise MarketDataProviderError("geçici sağlayıcı hatası")

    provider.bars_factory = fx_bars
    refreshed = client.post(f"{BASE}/fx-rates/refresh")
    assert refreshed.status_code == 200, refreshed.text
    results = {
        (row["base_currency"], row["quote_currency"]): row for row in refreshed.json()["results"]
    }
    assert results[("USD", "TRY")]["success"] is True
    assert results[("USD", "TRY")]["rate"] == 34.5
    assert results[("USD", "TRY")]["as_of_date"] == "2026-06-03"
    assert results[("USD", "TRY")]["source"] == "yfinance"
    assert results[("EUR", "TRY")]["success"] is True
    assert results[("EUR", "TRY")]["rate"] == 37.25
    assert results[("EUR", "USD")]["success"] is False
    assert results[("EUR", "USD")]["error"]
    assert ("USDTRY=X", "1d", None) in provider.bar_requests
    assert ("EURTRY=X", "1d", None) in provider.bar_requests
    assert ("EURUSD=X", "1d", None) in provider.bar_requests

    rates = client.get(f"{BASE}/fx-rates").json()
    assert [(row["base_currency"], row["quote_currency"]) for row in rates] == [
        ("EUR", "TRY"),
        ("USD", "TRY"),
    ]
    usd_try = next(row for row in rates if row["base_currency"] == "USD")
    assert usd_try["rate"] == 34.5
    assert usd_try["as_of_date"] == "2026-06-03"

    # Empty provider results are reported as failures, not estimated rates.
    provider.bars_factory = lambda symbol, timeframe, start: []
    empty_refresh = client.post(f"{BASE}/fx-rates/refresh")
    assert empty_refresh.status_code == 200
    assert all(row["success"] is False for row in empty_refresh.json()["results"])


# ---------------------------------------------------------------------------
# Manual assets and append-only valuations
# ---------------------------------------------------------------------------


def test_manual_asset_crud_and_append_only_valuations(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, _factory, _ids = portfolio_context

    created = client.post(
        f"{BASE}/manual-assets",
        json={
            "symbol": "gram-altin",
            "name": "Gram Altın",
            "asset_type": "gold",
            "currency": "TRY",
            "unit": "gram",
            "note": "fiziki",
        },
    )
    assert created.status_code == 201, created.text
    asset = created.json()
    assert asset["symbol"] == "GRAM-ALTIN"
    assert asset["asset_type"] == "gold"
    assert asset["unit"] == "gram"
    assert asset["latest_valuation"] is None

    duplicate = client.post(
        f"{BASE}/manual-assets",
        json={
            "symbol": "Gram-Altin",
            "name": "Kopya",
            "asset_type": "gold",
            "currency": "TRY",
        },
    )
    assert duplicate.status_code == 409

    for payload in (
        {
            "symbol": "X",
            "name": "Geçersiz tür",
            "asset_type": "silver",
            "currency": "TRY",
        },
        {
            "symbol": "Y",
            "name": "Geçersiz kur",
            "asset_type": "other",
            "currency": "GBP",
        },
    ):
        assert client.post(f"{BASE}/manual-assets", json=payload).status_code == 422

    first_valuation = client.post(
        f"{BASE}/manual-assets/{asset['id']}/valuations",
        json={"valuation_date": "2026-01-01", "unit_price": 3000, "note": "ocak"},
    )
    assert first_valuation.status_code == 201, first_valuation.text
    assert first_valuation.json()["source"] == "manual"
    assert first_valuation.json()["unit_price"] == 3000

    duplicate_date = client.post(
        f"{BASE}/manual-assets/{asset['id']}/valuations",
        json={"valuation_date": "2026-01-01", "unit_price": 3500},
    )
    assert duplicate_date.status_code == 409

    second_valuation = client.post(
        f"{BASE}/manual-assets/{asset['id']}/valuations",
        json={"valuation_date": "2026-02-01", "unit_price": 3200},
    )
    assert second_valuation.status_code == 201

    valuations = client.get(f"{BASE}/manual-assets/{asset['id']}/valuations")
    assert valuations.status_code == 200
    rows = valuations.json()
    assert [row["valuation_date"] for row in rows] == ["2026-02-01", "2026-01-01"]
    assert [row["unit_price"] for row in rows] == [3200, 3000]

    listed = client.get(f"{BASE}/manual-assets").json()
    assert len(listed) == 1
    assert listed[0]["latest_valuation"]["unit_price"] == 3200

    blocked_currency = client.patch(f"{BASE}/manual-assets/{asset['id']}", json={"currency": "USD"})
    assert blocked_currency.status_code == 409

    renamed = client.patch(
        f"{BASE}/manual-assets/{asset['id']}",
        json={"name": "Çeyrek Altın", "note": "güncel"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Çeyrek Altın"

    blocked_delete = client.delete(f"{BASE}/manual-assets/{asset['id']}")
    assert blocked_delete.status_code == 409

    unused = client.post(
        f"{BASE}/manual-assets",
        json={
            "symbol": "ppf",
            "name": "PPF",
            "asset_type": "ppf",
            "currency": "TRY",
            "unit": "pay",
        },
    ).json()
    changed_currency = client.patch(
        f"{BASE}/manual-assets/{unused['id']}", json={"currency": "USD"}
    )
    assert changed_currency.status_code == 200
    assert changed_currency.json()["currency"] == "USD"
    assert client.delete(f"{BASE}/manual-assets/{unused['id']}").status_code == 204
    assert client.delete(f"{BASE}/manual-assets/{unused['id']}").status_code == 404

    assert client.get(f"{BASE}/manual-assets/9999/valuations").status_code == 404
    assert (
        client.post(
            f"{BASE}/manual-assets/9999/valuations",
            json={"valuation_date": "2026-01-01", "unit_price": 1},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"{BASE}/manual-assets/{asset['id']}/valuations",
            json={"valuation_date": "2026-03-01", "unit_price": 0},
        ).status_code
        == 422
    )


def test_manual_asset_positions_use_latest_valuation_and_flag_missing(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, _factory, _ids = portfolio_context
    account = make_account(client, "Manuel Kasa", "TRY")
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="DEPOSIT",
        executed_at="2026-01-01T10:00:00",
        quantity=50000,
        currency="TRY",
    )
    gold = client.post(
        f"{BASE}/manual-assets",
        json={
            "symbol": "GRAM",
            "name": "Gram Altın",
            "asset_type": "gold",
            "currency": "TRY",
            "unit": "gram",
        },
    ).json()
    client.post(
        f"{BASE}/manual-assets/{gold['id']}/valuations",
        json={"valuation_date": "2026-01-01", "unit_price": 3000},
    )
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="BUY",
        executed_at="2026-01-05T10:00:00",
        quantity=5,
        unit_price=3000,
        currency="TRY",
        manual_asset_id=gold["id"],
    )

    overview = get_overview(client, "TRY")
    position = next(row for row in overview["positions"] if row["symbol"] == "GRAM")
    assert position["asset_kind"] == "manual_asset"
    assert position["manual_asset_id"] == gold["id"]
    assert position["current_price"] == 3000
    assert position["price_source"] == "manual"
    assert position["market_value"] == 15000
    assert position["unrealized_pnl"] == 0
    assert position["warnings"] == []
    assert overview["summary"]["total_value"] == 35000 + 15000

    client.post(
        f"{BASE}/manual-assets/{gold['id']}/valuations",
        json={"valuation_date": "2026-02-01", "unit_price": 3300},
    )
    updated = get_overview(client, "TRY")
    position = next(row for row in updated["positions"] if row["symbol"] == "GRAM")
    assert position["current_price"] == 3300
    assert position["market_value"] == 16500
    assert position["unrealized_pnl"] == 1500
    # Old valuation remains stored.
    history = client.get(f"{BASE}/manual-assets/{gold['id']}/valuations").json()
    assert [row["unit_price"] for row in history] == [3300, 3000]

    # Manual asset referenced by a transaction cannot be deleted.
    assert client.delete(f"{BASE}/manual-assets/{gold['id']}").status_code == 409

    # Second manual asset without any valuation -> missing price, no estimate.
    unvalued = client.post(
        f"{BASE}/manual-assets",
        json={
            "symbol": "PPF",
            "name": "PPF Hesabı",
            "asset_type": "ppf",
            "currency": "TRY",
            "unit": "pay",
        },
    ).json()
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="BUY",
        executed_at="2026-01-06T10:00:00",
        quantity=10,
        unit_price=100,
        currency="TRY",
        manual_asset_id=unvalued["id"],
    )
    missing = get_overview(client, "TRY")
    missing_position = next(row for row in missing["positions"] if row["symbol"] == "PPF")
    assert missing_position["current_price"] is None
    assert missing_position["market_value"] is None
    assert missing_position["unrealized_pnl"] is None
    assert "missing_price" in missing_position["warnings"]
    assert missing["summary"]["missing_price_count"] >= 1
    assert missing["summary"]["total_value"] is None
    assert "missing_price" in missing["summary"]["warnings"]


# ---------------------------------------------------------------------------
# Missing price / missing FX / latest complete bar
# ---------------------------------------------------------------------------


def test_missing_price_and_missing_fx_states_are_explicit(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, ids = portfolio_context
    account = make_account(client, "USD Kasa", "USD")
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="DEPOSIT",
        executed_at="2026-01-01T10:00:00",
        quantity=100,
        currency="USD",
    )
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="BUY",
        executed_at="2026-01-05T10:00:00",
        quantity=1,
        unit_price=100,
        currency="USD",
        instrument_id=ids["AAPL"],
    )

    # No bar, no FX: both missing flags appear; totals stay None, never estimated.
    missing_all = get_overview(client, "TRY")
    position = missing_all["positions"][0]
    assert position["current_price"] is None
    assert position["market_value_display"] is None
    assert position["cost_basis_display"] is None
    assert position["warnings"] == ["missing_price", "missing_fx"]
    assert missing_all["summary"]["total_value"] is None
    assert missing_all["summary"]["missing_price_count"] == 1
    assert missing_all["summary"]["missing_fx_count"] == 1
    assert set(missing_all["summary"]["warnings"]) == {"missing_price", "missing_fx"}

    # Display in account currency needs no FX and shows only missing price.
    missing_price_only = get_overview(client, "USD")
    usd_position = missing_price_only["positions"][0]
    assert usd_position["cost_basis_display"] == 100
    assert usd_position["market_value_display"] is None
    assert usd_position["warnings"] == ["missing_price"]
    assert missing_price_only["summary"]["missing_fx_count"] == 0
    assert missing_price_only["summary"]["total_value"] is None

    # Latest complete 1d bar is used; a future incomplete bar is ignored.
    insert_daily_bar(factory, ids["AAPL"], date(2026, 6, 3), 110.0)
    insert_daily_bar(factory, ids["AAPL"], utc_now_naive().date() + timedelta(days=2), 999.0)
    with_fx_less_usd = get_overview(client, "USD")
    assert with_fx_less_usd["positions"][0]["current_price"] == 110
    assert with_fx_less_usd["summary"]["total_value"] == 110

    try_again = get_overview(client, "TRY")
    assert try_again["summary"]["total_value"] is None
    assert try_again["summary"]["missing_fx_count"] == 1

    add_fx(client, "USD", "TRY", 30, "2026-06-03")
    converted = get_overview(client, "TRY")
    assert converted["positions"][0]["current_price"] == 110
    assert converted["positions"][0]["market_value_display"] == 3300
    assert converted["summary"]["total_value"] == 3300
    assert converted["summary"]["missing_price_count"] == 0
    assert converted["summary"]["missing_fx_count"] == 0
    assert converted["summary"]["warnings"] == []


def test_partial_update_and_inactive_account_are_reported(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, _factory, _ids = portfolio_context
    account = make_account(client, "Pasif Hesap", "TRY")
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="DEPOSIT",
        executed_at="2026-01-01T10:00:00",
        quantity=100,
        currency="TRY",
    )
    client.patch(f"{BASE}/accounts/{account['id']}", json={"is_active": False})
    overview = get_overview(client, "TRY")
    assert overview["accounts"][0]["is_active"] is False
    assert overview["summary"]["total_value"] == 100
    # Invalid display currency is still rejected on a populated portfolio.
    assert client.get(f"{BASE}", params={"display_currency": "JPY"}).status_code == 422
