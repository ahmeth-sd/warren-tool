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
from app.db.models import FxRate, Instrument, OHLCVBar, PortfolioTransaction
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


def recent_day(days_ago: int = 1) -> date:
    return utc_now_naive().date() - timedelta(days=days_ago)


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

    price_day = recent_day()
    add_fx(client, "USD", "TRY", 32, price_day.isoformat())
    insert_daily_bar(factory, ids["AAPL"], price_day, 120.0)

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
    price_day = recent_day()
    add_fx(client, "USD", "TRY", 32, price_day.isoformat())
    insert_daily_bar(factory, ids["AAPL"], price_day, 120.0)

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


def test_fx_refresh_backfills_history_for_trade_date_reporting_cost(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, provider, factory, ids = portfolio_context
    account = make_account(client, "USD Broker", "USD")
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="DEPOSIT",
        executed_at="2026-01-09T10:00:00",
        quantity=10000,
        currency="USD",
    )
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="BUY",
        executed_at="2026-01-12T10:00:00",
        quantity=10,
        unit_price=100,
        currency="USD",
        instrument_id=ids["AAPL"],
    )
    price_day = recent_day()
    insert_daily_bar(factory, ids["AAPL"], price_day, 120.0)

    def fx_bars(symbol: str, timeframe: str, start: date | None) -> list[ProviderBar]:
        assert timeframe == "1d"
        if symbol == "USDTRY=X":
            closes = [
                (date(2026, 1, 9), 29.0),
                (date(2026, 1, 12), 30.0),
                (price_day, 33.0),
            ]
        elif symbol == "EURTRY=X":
            closes = [(price_day, 39.0)]
        else:
            assert symbol == "EURUSD=X"
            closes = [(price_day, 1.18)]
        return [
            ProviderBar(
                bar_date=bar_date,
                open=close,
                high=close,
                low=close,
                close=close,
                adj_close=close,
                volume=1,
            )
            for bar_date, close in closes
        ]

    provider.bars_factory = fx_bars
    refreshed = client.post(f"{BASE}/fx-rates/refresh")
    assert refreshed.status_code == 200, refreshed.text
    results = {
        (row["base_currency"], row["quote_currency"]): row for row in refreshed.json()["results"]
    }
    assert results[("USD", "TRY")]["success"] is True
    assert results[("USD", "TRY")]["rate"] == 33.0
    assert results[("USD", "TRY")]["as_of_date"] == price_day.isoformat()

    with factory() as session:
        usd_try_dates = sorted(
            session.scalars(
                select(FxRate.as_of_date).where(
                    FxRate.base_currency == "USD",
                    FxRate.quote_currency == "TRY",
                )
            ).all()
        )
    assert usd_try_dates == [date(2026, 1, 9), date(2026, 1, 12), price_day]

    overview = get_overview(client, "TRY")
    position = overview["positions"][0]
    assert position["cost_basis_reporting"] == 30000
    assert position["market_value_reporting"] == 39600
    assert position["unrealized_pnl_reporting"] == 9600
    assert position["price_effect_reporting"] == 6600
    assert position["fx_effect_reporting"] == 3000
    assert position["warnings"] == []
    assert overview["summary"]["missing_historical_fx_count"] == 0
    assert "missing_historical_fx" not in overview["summary"]["warnings"]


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
    first_val_date = recent_day(2).isoformat()
    second_val_date = recent_day(1).isoformat()
    client.post(
        f"{BASE}/manual-assets/{gold['id']}/valuations",
        json={"valuation_date": first_val_date, "unit_price": 3000},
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
    assert position["cost_basis_reporting"] == 15000
    assert position["market_value_reporting"] == 15000
    assert position["price_effect_reporting"] == 0
    assert position["fx_effect_reporting"] == 0
    assert position["warnings"] == []
    assert overview["summary"]["total_value"] == 35000 + 15000

    client.post(
        f"{BASE}/manual-assets/{gold['id']}/valuations",
        json={"valuation_date": second_val_date, "unit_price": 3300},
    )
    updated = get_overview(client, "TRY")
    position = next(row for row in updated["positions"] if row["symbol"] == "GRAM")
    assert position["current_price"] == 3300
    assert position["market_value"] == 16500
    assert position["unrealized_pnl"] == 1500
    assert position["market_value_reporting"] == 16500
    assert position["price_effect_reporting"] == 1500
    assert position["fx_effect_reporting"] == 0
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

    # No bar, no FX: missing price + missing historical FX are explicit.
    missing_all = get_overview(client, "TRY")
    position = missing_all["positions"][0]
    assert position["current_price"] is None
    assert position["market_value_display"] is None
    assert position["cost_basis_display"] is None
    assert position["warnings"] == ["missing_price", "missing_historical_fx", "missing_fx"]
    detail = position["warning_details"][0]
    assert detail["code"] == "missing_historical_fx"
    assert detail["base_currency"] == "USD"
    assert detail["quote_currency"] == "TRY"
    assert detail["required_date"] == "2026-01-05"
    assert missing_all["summary"]["total_value"] is None
    assert missing_all["summary"]["missing_price_count"] == 1
    assert missing_all["summary"]["missing_fx_count"] == 1
    assert missing_all["summary"]["missing_historical_fx_count"] == 1
    assert missing_all["summary"]["missing_current_fx_count"] == 0
    assert set(missing_all["summary"]["warnings"]) == {
        "missing_price",
        "missing_historical_fx",
        "missing_fx",
    }

    # Display/reporting in account currency needs no FX and shows only missing price.
    missing_price_only = get_overview(client, "USD")
    usd_position = missing_price_only["positions"][0]
    assert usd_position["cost_basis_display"] == 100
    assert usd_position["market_value_display"] is None
    assert usd_position["warnings"] == ["missing_price"]
    assert missing_price_only["summary"]["missing_fx_count"] == 0
    assert missing_price_only["summary"]["total_value"] is None

    # Latest complete 1d bar is used; a future incomplete bar is ignored.
    price_day = recent_day()
    insert_daily_bar(factory, ids["AAPL"], price_day, 110.0)
    insert_daily_bar(factory, ids["AAPL"], utc_now_naive().date() + timedelta(days=2), 999.0)
    with_fx_less_usd = get_overview(client, "USD")
    assert with_fx_less_usd["positions"][0]["current_price"] == 110
    assert with_fx_less_usd["summary"]["total_value"] == 110
    assert with_fx_less_usd["summary"]["stale_price_count"] == 0

    try_again = get_overview(client, "TRY")
    # Current and historical trade-date FX are both missing.
    assert try_again["positions"][0]["warnings"] == [
        "missing_historical_fx",
        "missing_current_fx",
        "missing_fx",
    ]
    current_detail = next(
        row
        for row in try_again["positions"][0]["warning_details"]
        if row["code"] == "missing_current_fx"
    )
    assert current_detail["base_currency"] == "USD"
    assert current_detail["quote_currency"] == "TRY"
    assert current_detail["required_date"] == utc_now_naive().date().isoformat()
    assert try_again["summary"]["total_value"] is None
    assert try_again["summary"]["missing_fx_count"] == 1
    assert try_again["summary"]["missing_historical_fx_count"] == 1
    assert try_again["summary"]["missing_current_fx_count"] == 1

    add_fx(client, "USD", "TRY", 30, price_day.isoformat())
    converted = get_overview(client, "TRY")
    assert converted["positions"][0]["current_price"] == 110
    assert converted["positions"][0]["market_value_display"] == 3300
    assert converted["positions"][0]["market_value_reporting"] == 3300
    # Current FX exists, but the trade-date (2026-01-05) historical rate is
    # still missing for the reporting-currency cost basis: never estimated.
    assert converted["positions"][0]["cost_basis_reporting"] is None
    assert converted["positions"][0]["warnings"] == ["missing_historical_fx", "missing_fx"]
    assert converted["summary"]["missing_fx_count"] == 1
    assert converted["summary"]["missing_historical_fx_count"] == 1
    assert converted["summary"]["missing_current_fx_count"] == 0
    add_fx(client, "USD", "TRY", 28, "2026-01-05")
    converted_historical = get_overview(client, "TRY")
    position_hist = converted_historical["positions"][0]
    assert position_hist["cost_basis_reporting"] == 2800
    assert position_hist["market_value_reporting"] == 3300
    assert position_hist["unrealized_pnl_reporting"] == 500
    assert position_hist["price_effect_reporting"] == 300
    assert position_hist["fx_effect_reporting"] == 200
    assert position_hist["warnings"] == []
    assert converted_historical["summary"]["total_value"] == 3300
    assert converted_historical["summary"]["missing_price_count"] == 0
    assert converted_historical["summary"]["missing_fx_count"] == 0
    assert converted_historical["summary"]["missing_historical_fx_count"] == 0
    assert converted_historical["summary"]["missing_current_fx_count"] == 0
    assert converted_historical["summary"]["warnings"] == []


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
    assert client.get(f"{BASE}", params={"reporting_currency": "GBP"}).status_code == 422


# ---------------------------------------------------------------------------
# M8.2 reporting currency integration
# ---------------------------------------------------------------------------


def test_reporting_currency_example_try_usd_eur_with_identities(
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
    post_tx(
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
    price_day = recent_day()
    add_fx(client, "USD", "TRY", 32, price_day.isoformat())
    insert_daily_bar(factory, ids["AAPL"], price_day, 120.0)

    default = client.get(BASE)
    assert default.status_code == 200, default.text
    try_overview = default.json()
    assert try_overview["display_currency"] == "TRY"
    assert try_overview["reporting_currency"] == "TRY"
    try_position = try_overview["positions"][0]
    assert try_position["quantity"] == 10
    assert try_position["avg_cost"] == 100.5
    assert try_position["cost_basis"] == 1005
    assert try_position["market_value"] == 1200
    assert try_position["unrealized_pnl"] == 195
    assert try_position["cost_basis_reporting"] == 30150
    assert try_position["market_value_reporting"] == 38400
    assert try_position["price_effect_reporting"] == 6240
    assert try_position["fx_effect_reporting"] == 2010
    assert try_position["unrealized_pnl_reporting"] == 8250
    assert try_position["return_pct_reporting"] == pytest.approx(8250 / 30150 * 100)
    assert try_position["unrealized_pnl_reporting"] == pytest.approx(
        try_position["price_effect_reporting"] + try_position["fx_effect_reporting"]
    )
    assert try_position["market_value_reporting"] - try_position[
        "cost_basis_reporting"
    ] == pytest.approx(try_position["unrealized_pnl_reporting"])
    try_summary = try_overview["summary"]
    assert try_summary["reporting_currency"] == "TRY"
    assert try_summary["total_value_reporting"] == 38400 + 69850
    assert try_summary["total_cost_basis_reporting"] == 30150
    assert try_summary["unrealized_pnl_reporting"] == 8250
    assert try_summary["unrealized_price_effect_reporting"] == 6240
    assert try_summary["unrealized_fx_effect_reporting"] == 2010
    assert try_summary["return_pct_reporting"] == pytest.approx(8250 / 30150 * 100)
    try_used_fx = {
        (row["base_currency"], row["quote_currency"]): row for row in try_summary["used_fx_rates"]
    }
    assert set(try_used_fx) == {("USD", "TRY")}
    assert try_used_fx[("USD", "TRY")]["as_of_date"] == price_day.isoformat()
    assert try_used_fx[("USD", "TRY")]["stale"] is False
    assert try_summary["stale_fx_pair_count"] == 0
    assert try_summary["stale_price_count"] == 0
    assert try_position["price_date"] == price_day.isoformat()
    cash_try = {row["currency"]: row for row in try_summary["cash_balances"]}
    assert cash_try["TRY"]["cash_balance"] == 69850
    assert cash_try["TRY"]["cash_balance_reporting"] == 69850

    usd_overview = get_overview(client, "USD")
    usd_summary = usd_overview["summary"]
    usd_position = usd_overview["positions"][0]
    assert usd_overview["reporting_currency"] == "USD"
    assert usd_position["cost_basis_reporting"] == 1005
    assert usd_position["market_value_reporting"] == 1200
    assert usd_position["price_effect_reporting"] == 195
    assert usd_position["fx_effect_reporting"] == 0
    assert usd_position["unrealized_pnl_reporting"] == 195
    assert usd_summary["total_positions_value_reporting"] == 1200
    assert usd_summary["total_cost_basis_reporting"] == 1005
    assert usd_summary["unrealized_pnl_reporting"] == 195
    assert usd_summary["unrealized_fx_effect_reporting"] == 0
    assert usd_summary["unrealized_pnl_reporting"] == pytest.approx(
        usd_summary["unrealized_price_effect_reporting"]
        + usd_summary["unrealized_fx_effect_reporting"]
    )
    assert usd_summary["total_positions_value_reporting"] - usd_summary[
        "total_cost_basis_reporting"
    ] == pytest.approx(usd_summary["unrealized_pnl_reporting"])
    assert usd_summary["total_cash_value_reporting"] == pytest.approx(69850 / 32)
    assert usd_summary["total_value_reporting"] == pytest.approx(1200 + 69850 / 32)

    add_fx(client, "USD", "EUR", 0.9, "2026-01-10")
    add_fx(client, "USD", "EUR", 0.92, price_day.isoformat())
    eur_response = client.get(BASE, params={"reporting_currency": "EUR"})
    assert eur_response.status_code == 200, eur_response.text
    eur_overview = eur_response.json()
    eur_summary = eur_overview["summary"]
    eur_position = eur_overview["positions"][0]
    assert eur_overview["reporting_currency"] == "EUR"
    assert eur_position["cost_basis_reporting"] == pytest.approx(904.5)
    assert eur_position["market_value_reporting"] == pytest.approx(1104)
    assert eur_position["price_effect_reporting"] == pytest.approx(179.4)
    assert eur_position["fx_effect_reporting"] == pytest.approx(20.1)
    assert eur_position["unrealized_pnl_reporting"] == pytest.approx(199.5)
    assert eur_position["unrealized_pnl_reporting"] == pytest.approx(
        eur_position["price_effect_reporting"] + eur_position["fx_effect_reporting"]
    )
    assert eur_position["market_value_reporting"] - eur_position[
        "cost_basis_reporting"
    ] == pytest.approx(eur_position["unrealized_pnl_reporting"])
    assert eur_position["return_pct_reporting"] == pytest.approx(199.5 / 904.5 * 100)
    assert eur_summary["total_cost_basis_reporting"] == pytest.approx(904.5)
    assert eur_summary["unrealized_pnl_reporting"] == pytest.approx(199.5)
    assert eur_summary["unrealized_price_effect_reporting"] == pytest.approx(179.4)
    assert eur_summary["unrealized_fx_effect_reporting"] == pytest.approx(20.1)
    assert eur_summary["unrealized_pnl_reporting"] == pytest.approx(
        eur_summary["unrealized_price_effect_reporting"]
        + eur_summary["unrealized_fx_effect_reporting"]
    )
    assert eur_summary["total_cash_value_reporting"] == pytest.approx(69850 * 0.92 / 32)
    eur_used_fx = {
        (row["base_currency"], row["quote_currency"]): row for row in eur_summary["used_fx_rates"]
    }
    assert set(eur_used_fx) == {("USD", "TRY"), ("USD", "EUR")}
    for row in eur_used_fx.values():
        assert row["as_of_date"] == price_day.isoformat()
        assert row["stale"] is False
    assert eur_position["warnings"] == []


def test_reporting_currency_missing_historical_fx_is_explicit(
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
    post_tx(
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
    price_day = recent_day()
    add_fx(client, "USD", "TRY", 32, price_day.isoformat())
    add_fx(client, "USD", "EUR", 0.92, price_day.isoformat())
    insert_daily_bar(factory, ids["AAPL"], price_day, 120.0)

    overview = client.get(BASE, params={"reporting_currency": "EUR"}).json()
    position = overview["positions"][0]
    assert position["market_value_reporting"] == pytest.approx(1104)
    assert position["cost_basis_reporting"] is None
    assert position["unrealized_pnl_reporting"] is None
    assert position["price_effect_reporting"] is None
    assert position["fx_effect_reporting"] is None
    assert position["warnings"] == ["missing_historical_fx", "missing_fx"]
    hist_detail = next(
        row for row in position["warning_details"] if row["code"] == "missing_historical_fx"
    )
    assert hist_detail["base_currency"] == "USD"
    assert hist_detail["quote_currency"] == "EUR"
    assert hist_detail["required_date"] == "2026-01-10"
    assert overview["summary"]["total_cost_basis_reporting"] is None
    assert overview["summary"]["unrealized_pnl_reporting"] is None
    assert overview["summary"]["missing_fx_count"] == 1
    assert overview["summary"]["missing_historical_fx_count"] == 1
    assert overview["summary"]["missing_current_fx_count"] == 0
    assert len(position["warning_details"]) == 2
    assert {
        (row["base_currency"], row["quote_currency"]) for row in position["warning_details"]
    } == {("USD", "EUR"), ("TRY", "EUR")}
    assert {
        (row["code"], row["base_currency"], row["quote_currency"], row["required_date"])
        for row in overview["summary"]["warning_details"]
    } == {
        ("missing_historical_fx", "USD", "EUR", "2026-01-10"),
        ("missing_historical_fx", "TRY", "EUR", "2026-01-10"),
    }

    # Only a rate on or before the trade date makes historical cost known.
    add_fx(client, "USD", "EUR", 0.9, "2026-01-09")
    overview_after = client.get(BASE, params={"reporting_currency": "EUR"}).json()
    position_after = overview_after["positions"][0]
    assert position_after["cost_basis_reporting"] == pytest.approx(904.5)
    assert position_after["market_value_reporting"] == pytest.approx(1104)
    assert position_after["unrealized_pnl_reporting"] == pytest.approx(199.5)
    assert position_after["price_effect_reporting"] == pytest.approx(179.4)
    assert position_after["fx_effect_reporting"] == pytest.approx(20.1)
    assert position_after["warnings"] == []
    assert overview_after["summary"]["missing_fx_count"] == 0
    assert overview_after["summary"]["missing_historical_fx_count"] == 0
    assert overview_after["summary"]["missing_current_fx_count"] == 0


def test_reporting_multiple_buys_and_partial_sell_api(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, ids = portfolio_context
    account = make_account(client, "TRY Broker", "TRY")
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="BUY",
        executed_at="2026-01-01T10:00:00",
        quantity=10,
        unit_price=100,
        fee=10,
        currency="USD",
        fx_rate=30,
        instrument_id=ids["AAPL"],
    )
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="BUY",
        executed_at="2026-01-02T10:00:00",
        quantity=10,
        unit_price=120,
        fee=10,
        currency="USD",
        fx_rate=32,
        instrument_id=ids["AAPL"],
    )
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="SELL",
        executed_at="2026-01-03T10:00:00",
        quantity=5,
        unit_price=130,
        fee=5,
        currency="USD",
        fx_rate=31,
        instrument_id=ids["AAPL"],
    )
    price_day = recent_day()
    add_fx(client, "USD", "TRY", 33, price_day.isoformat())
    insert_daily_bar(factory, ids["AAPL"], price_day, 125.0)

    overview = get_overview(client, "TRY")
    position = overview["positions"][0]
    assert position["quantity"] == 15
    assert position["avg_cost"] == 111
    assert position["cost_basis_reporting"] == 51765
    assert position["market_value_reporting"] == 61875
    assert position["price_effect_reporting"] == 6930
    assert position["fx_effect_reporting"] == 3180
    assert position["unrealized_pnl_reporting"] == 10110
    assert position["unrealized_pnl_reporting"] == pytest.approx(
        position["price_effect_reporting"] + position["fx_effect_reporting"]
    )
    assert position["market_value_reporting"] - position["cost_basis_reporting"] == pytest.approx(
        position["unrealized_pnl_reporting"]
    )
    summary = overview["summary"]
    assert summary["total_cost_basis_reporting"] == 51765
    assert summary["unrealized_pnl_reporting"] == 10110
    assert summary["unrealized_price_effect_reporting"] == 6930
    assert summary["unrealized_fx_effect_reporting"] == 3180
    assert summary["realized_pnl_reporting"] == 2740
    assert summary["realized_price_effect_reporting"] == 2790
    assert summary["realized_fx_effect_reporting"] == -50
    assert summary["unrealized_pnl_reporting"] == pytest.approx(
        summary["unrealized_price_effect_reporting"] + summary["unrealized_fx_effect_reporting"]
    )
    assert summary["total_positions_value_reporting"] - summary[
        "total_cost_basis_reporting"
    ] == pytest.approx(summary["unrealized_pnl_reporting"])
    assert position["warnings"] == []
    assert summary["warnings"] == []
    assert summary["realized_pnl_reporting"] == pytest.approx(
        summary["realized_price_effect_reporting"] + summary["realized_fx_effect_reporting"]
    )


def test_used_fx_pairs_have_own_dates_and_stale_fx_price_are_explicit(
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
    post_tx(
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
        transaction_type="BUY",
        executed_at="2026-01-10T10:05:00",
        quantity=5,
        unit_price=50,
        fee=2,
        currency="USD",
        fx_rate=30,
        instrument_id=ids["MSFT"],
    )
    fresh_day = recent_day(1)
    stale_day = recent_day(10)
    # USD/TRY is fresh, USD/EUR latest quote is stale. A historical USD/EUR
    # quote on the trade date still makes reporting cost known.
    add_fx(client, "USD", "TRY", 32, fresh_day.isoformat())
    add_fx(client, "USD", "EUR", 0.9, "2026-01-10")
    add_fx(client, "USD", "EUR", 0.92, stale_day.isoformat())
    insert_daily_bar(factory, ids["AAPL"], fresh_day, 120.0)
    insert_daily_bar(factory, ids["MSFT"], stale_day, 60.0)

    overview = client.get(BASE, params={"reporting_currency": "EUR"}).json()
    summary = overview["summary"]
    assert "latest_fx_date" not in summary
    assert "latest_price_date" not in summary
    used = {(row["base_currency"], row["quote_currency"]): row for row in summary["used_fx_rates"]}
    assert set(used) == {("USD", "TRY"), ("USD", "EUR")}
    assert used[("USD", "TRY")]["as_of_date"] == fresh_day.isoformat()
    assert used[("USD", "TRY")]["stale"] is False
    assert used[("USD", "EUR")]["as_of_date"] == stale_day.isoformat()
    assert used[("USD", "EUR")]["stale"] is True
    assert used[("USD", "EUR")]["age_days"] == (utc_now_naive().date() - stale_day).days
    assert summary["stale_fx_pair_count"] == 1
    assert summary["stale_price_count"] == 1
    assert "stale_fx" in summary["warnings"]
    assert "stale_price" in summary["warnings"]

    positions = {row["symbol"]: row for row in overview["positions"]}
    assert positions["AAPL"]["price_date"] == fresh_day.isoformat()
    assert "stale_price" not in positions["AAPL"]["warnings"]
    assert "stale_fx" in positions["AAPL"]["warnings"]
    assert positions["MSFT"]["price_date"] == stale_day.isoformat()
    assert "stale_price" in positions["MSFT"]["warnings"]
    assert "stale_fx" in positions["MSFT"]["warnings"]
    assert any(
        detail["code"] == "stale_price" and detail["observed_date"] == stale_day.isoformat()
        for detail in positions["MSFT"]["warning_details"]
    )
    assert any(
        detail["code"] == "stale_fx"
        and detail["base_currency"] == "USD"
        and detail["quote_currency"] == "EUR"
        and detail["observed_date"] == stale_day.isoformat()
        for detail in positions["AAPL"]["warning_details"]
    )
    assert "stale_fx" in overview["accounts"][0]["warnings"]


def test_missing_current_fx_with_historical_cost_known(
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
    post_tx(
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
    price_day = recent_day()
    insert_daily_bar(factory, ids["AAPL"], price_day, 120.0)
    # No stored USD/TRY: historical reporting cost is known from tx.fx_rate
    # because the account currency equals the reporting currency, but current
    # market valuation needs a current USD/TRY rate that is missing.
    overview = get_overview(client, "TRY")
    position = overview["positions"][0]
    assert position["cost_basis_reporting"] == 30150
    assert position["market_value_reporting"] is None
    assert position["unrealized_pnl_reporting"] is None
    assert position["price_effect_reporting"] is None
    assert position["fx_effect_reporting"] is None
    assert position["warnings"] == ["missing_current_fx", "missing_fx"]
    detail = position["warning_details"][0]
    assert detail == {
        "code": "missing_current_fx",
        "base_currency": "USD",
        "quote_currency": "TRY",
        "required_date": utc_now_naive().date().isoformat(),
        "observed_date": None,
        "context": "market_valuation",
    }
    summary = overview["summary"]
    assert summary["missing_historical_fx_count"] == 0
    assert summary["missing_current_fx_count"] == 1
    assert summary["missing_fx_count"] == 1
    assert "missing_historical_fx" not in summary["warnings"]


def test_three_currency_trade_fx_cross_uses_tx_rate_direction(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, ids = portfolio_context
    account = make_account(client, "USD Broker", "USD")
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="DEPOSIT",
        executed_at="2026-01-01T10:00:00",
        quantity=10000,
        currency="USD",
    )
    # Asset EUR, account USD, reporting TRY. tx.fx_rate = 1.10 USD per 1 EUR.
    # Historical stored rates: only USD/TRY=30 on trade date and EUR/USD only
    # on the current date, so direct historical EUR->TRY is unavailable and
    # the exact cross must be 1.10 * 30 = 33 TRY/EUR (not inverse).
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="BUY",
        executed_at="2026-01-10T10:00:00",
        quantity=10,
        unit_price=100,
        fee=5,
        currency="EUR",
        fx_rate=1.1,
        instrument_id=ids["VWCE"],
    )
    price_day = recent_day()
    add_fx(client, "USD", "TRY", 30, "2026-01-10")
    add_fx(client, "USD", "TRY", 32, price_day.isoformat())
    add_fx(client, "EUR", "USD", 1.2, price_day.isoformat())
    insert_daily_bar(factory, ids["VWCE"], price_day, 120.0)

    overview = get_overview(client, "TRY")
    position = overview["positions"][0]
    # 1005 EUR * (1.10 USD/EUR * 30 TRY/USD) = 33165 TRY
    assert position["cost_basis_reporting"] == 33165
    # Current EUR->TRY = 1.2 * 32 = 38.4; MV = 1200 EUR * 38.4 = 46080 TRY
    assert position["market_value_reporting"] == 46080
    assert position["price_effect_reporting"] == 7488
    assert position["fx_effect_reporting"] == 5427
    assert position["unrealized_pnl_reporting"] == 12915
    assert position["unrealized_pnl_reporting"] == (
        position["price_effect_reporting"] + position["fx_effect_reporting"]
    )
    assert (
        position["market_value_reporting"] - position["cost_basis_reporting"]
        == (position["unrealized_pnl_reporting"])
    )
    used = {
        (row["base_currency"], row["quote_currency"]): row
        for row in overview["summary"]["used_fx_rates"]
    }
    assert set(used) == {("USD", "TRY"), ("EUR", "USD")}
    assert all(row["as_of_date"] == price_day.isoformat() for row in used.values())


def test_three_currency_cross_requires_both_real_rates(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, ids = portfolio_context
    account = make_account(client, "USD Broker", "USD")
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="BUY",
        executed_at="2026-01-10T10:00:00",
        quantity=10,
        unit_price=100,
        fee=5,
        currency="EUR",
        fx_rate=1.1,
        instrument_id=ids["VWCE"],
    )
    price_day = recent_day()
    # Current rates exist, but no historical USD->TRY on/before trade date and
    # no historical EUR->TRY: cross cannot be produced.
    add_fx(client, "USD", "TRY", 32, price_day.isoformat())
    add_fx(client, "EUR", "USD", 1.2, price_day.isoformat())
    insert_daily_bar(factory, ids["VWCE"], price_day, 120.0)

    overview = get_overview(client, "TRY")
    position = overview["positions"][0]
    assert position["cost_basis_reporting"] is None
    assert position["unrealized_pnl_reporting"] is None
    assert "missing_historical_fx" in position["warnings"]
    assert "missing_current_fx" not in position["warnings"]
    details = {
        (row["base_currency"], row["quote_currency"], row["required_date"])
        for row in position["warning_details"]
        if row["code"] == "missing_historical_fx"
    }
    assert ("EUR", "TRY", "2026-01-10") in details
    assert ("USD", "TRY", "2026-01-10") in details
    assert overview["summary"]["missing_historical_fx_count"] == 1
    assert overview["summary"]["missing_current_fx_count"] == 0


def test_inverse_historical_fx_and_rounding_identities_api(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, ids = portfolio_context
    account = make_account(client, "USD Broker", "USD")
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="BUY",
        executed_at="2026-01-10T10:00:00",
        quantity=3,
        unit_price=100,
        fee=1,
        currency="USD",
        instrument_id=ids["AAPL"],
    )
    price_day = recent_day()
    # Stored pair is EUR/USD (1 EUR = 1.1 then 1.2 USD); USD->EUR must invert.
    add_fx(client, "EUR", "USD", 1.1, "2026-01-10")
    add_fx(client, "EUR", "USD", 1.2, price_day.isoformat())
    insert_daily_bar(factory, ids["AAPL"], price_day, 120.0)

    overview = client.get(BASE, params={"reporting_currency": "EUR"}).json()
    position = overview["positions"][0]
    assert position["cost_basis_reporting"] == pytest.approx(301 / 1.1, abs=1e-8)
    assert position["market_value_reporting"] == pytest.approx(300, abs=1e-8)
    assert position["price_effect_reporting"] == pytest.approx(49.16666667, abs=1e-8)
    assert position["unrealized_pnl_reporting"] == pytest.approx(26.36363636, abs=1e-8)
    price_plus_fx = position["price_effect_reporting"] + position["fx_effect_reporting"]
    assert round(price_plus_fx - position["unrealized_pnl_reporting"], 8) == 0
    mv_minus_cost = position["market_value_reporting"] - position["cost_basis_reporting"]
    assert round(mv_minus_cost - position["unrealized_pnl_reporting"], 8) == 0
    summary = overview["summary"]
    assert (
        round(
            summary["unrealized_price_effect_reporting"]
            + summary["unrealized_fx_effect_reporting"]
            - summary["unrealized_pnl_reporting"],
            8,
        )
        == 0
    )
    assert (
        round(
            summary["total_positions_value_reporting"]
            - summary["total_cost_basis_reporting"]
            - summary["unrealized_pnl_reporting"],
            8,
        )
        == 0
    )


def test_cash_only_transactions_do_not_change_position_performance(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, ids = portfolio_context
    account = make_account(client, "TRY Broker", "TRY")
    usd_account = make_account(client, "USD Kasa", "USD")
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="DEPOSIT",
        executed_at="2026-01-01T10:00:00",
        quantity=100000,
        currency="TRY",
    )
    post_tx(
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
        executed_at="2026-01-11T10:00:00",
        quantity=2,
        unit_price=110,
        fee=2,
        currency="USD",
        fx_rate=31,
        instrument_id=ids["AAPL"],
    )
    price_day = recent_day()
    add_fx(client, "USD", "TRY", 32, price_day.isoformat())
    insert_daily_bar(factory, ids["AAPL"], price_day, 120.0)
    baseline = get_overview(client, "TRY")
    base_position = baseline["positions"][0]
    base_summary = baseline["summary"]

    post_tx(
        client,
        account_id=account["id"],
        transaction_type="WITHDRAWAL",
        executed_at="2026-01-12T10:00:00",
        quantity=1000,
        currency="TRY",
    )
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="FEE",
        executed_at="2026-01-13T10:00:00",
        quantity=50,
        currency="TRY",
    )
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="DIVIDEND",
        executed_at="2026-01-14T10:00:00",
        quantity=20,
        fee=2,
        currency="USD",
        fx_rate=32,
        instrument_id=ids["AAPL"],
    )
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="TRANSFER",
        executed_at="2026-01-15T10:00:00",
        quantity=500,
        currency="TRY",
        fx_rate=32,
        transfer_account_id=usd_account["id"],
    )
    post_tx(
        client,
        account_id=usd_account["id"],
        transaction_type="DEPOSIT",
        executed_at="2026-01-16T10:00:00",
        quantity=100,
        currency="USD",
    )
    after = get_overview(client, "TRY")
    after_position = after["positions"][0]
    after_summary = after["summary"]
    for field in (
        "quantity",
        "cost_basis_reporting",
        "market_value_reporting",
        "unrealized_pnl_reporting",
        "price_effect_reporting",
        "fx_effect_reporting",
        "return_pct_reporting",
    ):
        assert after_position[field] == base_position[field]
    for field in (
        "total_cost_basis_reporting",
        "total_positions_value_reporting",
        "unrealized_pnl_reporting",
        "unrealized_price_effect_reporting",
        "unrealized_fx_effect_reporting",
        "return_pct_reporting",
        "realized_pnl_reporting",
        "realized_price_effect_reporting",
        "realized_fx_effect_reporting",
    ):
        assert after_summary[field] == base_summary[field]
    assert after_summary["total_cash_value_reporting"] != base_summary["total_cash_value_reporting"]


def test_realized_reporting_recomputes_when_missing_historical_fx_is_added(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, ids = portfolio_context
    account = make_account(client, "USD Broker", "USD")
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="BUY",
        executed_at="2026-01-10T10:00:00",
        quantity=10,
        unit_price=100,
        fee=5,
        currency="USD",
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
        instrument_id=ids["AAPL"],
    )
    price_day = recent_day()
    add_fx(client, "USD", "TRY", 32, price_day.isoformat())
    insert_daily_bar(factory, ids["AAPL"], price_day, 120.0)

    overview = get_overview(client, "TRY")
    assert overview["summary"]["realized_pnl_reporting"] is None
    assert overview["positions"][0]["cost_basis_reporting"] is None
    assert "missing_historical_fx" in overview["positions"][0]["warnings"]

    # Reporting fields are recomputed from the ledger on every overview; adding
    # the missing historical rates makes prior realized P/L known without any
    # transaction rewrite or persisted-state migration.
    add_fx(client, "USD", "TRY", 30, "2026-01-10")
    add_fx(client, "USD", "TRY", 31, "2026-02-10")
    healed = get_overview(client, "TRY")
    position = healed["positions"][0]
    summary = healed["summary"]
    assert position["cost_basis_reporting"] == 18090
    assert position["market_value_reporting"] == 23040
    assert position["unrealized_pnl_reporting"] == 4950
    assert position["price_effect_reporting"] == 3744
    assert position["fx_effect_reporting"] == 1206
    assert summary["realized_pnl_reporting"] == 3998
    assert summary["realized_price_effect_reporting"] == 3596
    assert summary["realized_fx_effect_reporting"] == 402
    assert summary["realized_pnl_reporting"] == (
        summary["realized_price_effect_reporting"] + summary["realized_fx_effect_reporting"]
    )
    assert position["warnings"] == []


# ---------------------------------------------------------------------------
# M10 Stage 2: crypto instrument and dual-asset ledger API
# ---------------------------------------------------------------------------


def _add_crypto_instrument(factory: sessionmaker[Session], symbol: str, name: str) -> int:
    with factory() as session:
        instrument = Instrument(
            symbol=symbol,
            exchange="CRYPTO",
            currency="USD",
            asset_type="crypto",
            name=name,
            timezone="UTC",
            is_active=True,
        )
        session.add(instrument)
        session.commit()
        return instrument.id


def test_crypto_transactions_validate_and_round_trip_api(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, _ids = portfolio_context
    account = make_account(client, "Binance USD", "USD")
    btc_id = _add_crypto_instrument(factory, "BTC", "Bitcoin")
    usdt_id = _add_crypto_instrument(factory, "USDT", "Tether")
    bnb_id = _add_crypto_instrument(factory, "BNB", "BNB")

    base = {
        "account_id": account["id"],
        "currency": "USD",
        "fee": 0,
    }
    opening_usdt = post_tx(
        client,
        **base,
        transaction_type="OPENING_BALANCE",
        executed_at="2026-01-01T10:00:00",
        quantity=1000,
        unit_price=1,
        instrument_id=usdt_id,
        total_value=990,
        valuation_method="cost_basis",
    )
    assert opening_usdt["total_value"] == pytest.approx(990)
    assert opening_usdt["valuation_method"] == "cost_basis"
    assert opening_usdt["asset_kind"] == "instrument"
    assert opening_usdt["symbol"] == "USDT"
    post_tx(
        client,
        **base,
        transaction_type="OPENING_BALANCE",
        executed_at="2026-01-01T10:05:00",
        quantity=10,
        unit_price=30,
        instrument_id=bnb_id,
        total_value=300,
        valuation_method="cost_basis",
    )

    # Reward cannot be committed without an explicit valuation decision.
    missing_valuation = client.post(
        f"{BASE}/transactions",
        json={
            **base,
            "transaction_type": "REWARD",
            "executed_at": "2026-01-02T10:00:00",
            "quantity": 5,
            "instrument_id": btc_id,
        },
    )
    assert missing_valuation.status_code == 422, missing_valuation.text
    assert "değer" in missing_valuation.json()["detail"].lower()

    zero_reward = post_tx(
        client,
        **base,
        transaction_type="REWARD",
        executed_at="2026-01-02T10:00:00",
        quantity=0.5,
        unit_price=0,
        instrument_id=btc_id,
        total_value=0,
        valuation_method="zero_cost",
    )
    assert zero_reward["valuation_method"] == "zero_cost"
    assert zero_reward["total_value"] == 0

    # Fee asset must differ from both trade legs and fee must be zero there.
    invalid_fee = client.post(
        f"{BASE}/transactions",
        json={
            **base,
            "transaction_type": "BUY",
            "executed_at": "2026-01-03T10:00:00",
            "quantity": 0.1,
            "unit_price": 10000,
            "instrument_id": btc_id,
            "secondary_instrument_id": usdt_id,
            "secondary_quantity": 1000,
            "settlement_conversion_method": "PEG_ASSUMPTION",
            "fee": 5,
            "fee_instrument_id": bnb_id,
            "fee_quantity": 1,
        },
    )
    assert invalid_fee.status_code == 422
    assert "fee 0" in invalid_fee.json()["detail"]

    buy = post_tx(
        client,
        **base,
        transaction_type="BUY",
        executed_at="2026-01-03T10:00:00",
        quantity=0.1,
        unit_price=10000,
        instrument_id=btc_id,
        secondary_instrument_id=usdt_id,
        secondary_quantity=1000,
        settlement_conversion_method="PEG_ASSUMPTION",
        fee_instrument_id=bnb_id,
        fee_quantity=1,
    )
    assert buy["secondary_instrument_id"] == usdt_id
    assert buy["settlement_conversion_method"] == "PEG_ASSUMPTION"
    assert buy["secondary_quantity"] == pytest.approx(1000)
    assert buy["fee_instrument_id"] == bnb_id
    assert buy["fee_quantity"] == pytest.approx(1)

    duplicate = client.post(
        f"{BASE}/transactions",
        json={
            **base,
            "transaction_type": "BUY",
            "executed_at": "2026-01-03T10:00:00",
            "quantity": 0.1,
            "unit_price": 10000,
            "instrument_id": btc_id,
            "secondary_instrument_id": usdt_id,
            "secondary_quantity": 1000,
            "settlement_conversion_method": "PEG_ASSUMPTION",
            "fee_instrument_id": bnb_id,
            "fee_quantity": 1,
        },
    )
    assert duplicate.status_code == 409

    overview = get_overview(client, "USD")
    positions = {position["symbol"]: position for position in overview["positions"]}
    assert positions["BTC"]["quantity"] == pytest.approx(0.6)
    # Zero-cost reward 0.5 @ 0 + BUY 0.1 cost 1000 + fee 30 = 1030 -> 0.6 units.
    assert positions["BTC"]["cost_basis"] == pytest.approx(1030)
    assert positions["BNB"]["quantity"] == pytest.approx(9)
    assert positions["BNB"]["cost_basis"] == pytest.approx(270)
    assert positions["BNB"]["fees"] == pytest.approx(0)
    assert positions["BTC"]["fees"] == pytest.approx(30)
    assert "USDT" not in positions
    assert overview["accounts"][0]["fees_total"] == pytest.approx(30)
    assert overview["accounts"][0]["cash_balance"] == pytest.approx(0)


def test_internal_asset_transfer_pair_is_required_and_paired_through_api(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, _ids = portfolio_context
    source = make_account(client, "Transfer Kaynak USD", "USD")
    destination = make_account(client, "Transfer Hedef USD", "USD")
    old_id = _add_crypto_instrument(factory, "OLD", "Old Token")
    new_id = _add_crypto_instrument(factory, "NEW", "New Token")
    base = {"account_id": source["id"], "currency": "USD", "fee": 0}
    post_tx(
        client,
        **base,
        transaction_type="OPENING_BALANCE",
        executed_at="2026-01-01T10:00:00",
        quantity=10,
        unit_price=1,
        instrument_id=old_id,
        total_value=100,
        valuation_method="cost_basis",
    )
    out_payload = {
        **base,
        "transaction_type": "ASSET_TRANSFER_OUT",
        "executed_at": "2026-01-02T10:00:00",
        "quantity": 10,
        "unit_price": 1,
        "instrument_id": old_id,
        "transfer_group_id": "internal-transfer-1",
    }
    orphan = client.post(f"{BASE}/transactions", json=out_payload)
    assert orphan.status_code == 422
    assert "çifti" in orphan.json()["detail"]

    same_account = client.post(
        f"{BASE}/asset-transfers",
        json={
            "source_account_id": source["id"],
            "destination_account_id": source["id"],
            "out_instrument_id": old_id,
            "out_quantity": 10,
            "in_instrument_id": old_id,
            "in_quantity": 10,
            "out_executed_at": "2026-01-02T10:00:00",
            "in_executed_at": "2026-01-02T10:00:00",
            "currency": "USD",
            "transfer_group_id": "internal-same-account",
        },
    )
    assert same_account.status_code == 422, same_account.text
    assert "farklı hesaplar" in same_account.json()["detail"]

    different_asset = client.post(
        f"{BASE}/asset-transfers",
        json={
            "source_account_id": source["id"],
            "destination_account_id": destination["id"],
            "out_instrument_id": old_id,
            "out_quantity": 10,
            "in_instrument_id": new_id,
            "in_quantity": 10,
            "out_executed_at": "2026-01-02T10:00:00",
            "in_executed_at": "2026-01-02T10:00:00",
            "currency": "USD",
            "transfer_group_id": "internal-different-asset",
        },
    )
    assert different_asset.status_code == 422, different_asset.text
    assert "aynı varlıkla" in different_asset.json()["detail"]

    quantity_mismatch = client.post(
        f"{BASE}/asset-transfers",
        json={
            "source_account_id": source["id"],
            "destination_account_id": destination["id"],
            "out_instrument_id": old_id,
            "out_quantity": 10,
            "in_instrument_id": old_id,
            "in_quantity": 9,
            "out_executed_at": "2026-01-02T10:00:00",
            "in_executed_at": "2026-01-02T10:00:00",
            "currency": "USD",
            "transfer_group_id": "internal-quantity-mismatch",
        },
    )
    assert quantity_mismatch.status_code == 422, quantity_mismatch.text
    assert "miktarları aynı" in quantity_mismatch.json()["detail"]

    pair_response = client.post(
        f"{BASE}/asset-transfers",
        json={
            "source_account_id": source["id"],
            "destination_account_id": destination["id"],
            "out_instrument_id": old_id,
            "out_quantity": 10,
            "in_instrument_id": old_id,
            "in_quantity": 10,
            "out_executed_at": "2026-01-02T10:00:00",
            "in_executed_at": "2026-01-02T10:00:00",
            "currency": "USD",
            "transfer_group_id": "internal-transfer-1",
        },
    )
    assert pair_response.status_code == 201, pair_response.text
    pair = pair_response.json()
    assert pair["out_transaction"]["transaction_type"] == "ASSET_TRANSFER_OUT"
    assert pair["out_transaction"]["account_id"] == source["id"]
    assert pair["out_transaction"]["transfer_group_id"] == "internal-transfer-1"
    assert pair["in_transaction"]["transaction_type"] == "ASSET_TRANSFER_IN"
    assert pair["in_transaction"]["account_id"] == destination["id"]
    assert pair["in_transaction"]["symbol"] == "OLD"

    overview = get_overview(client, "USD")
    positions = {position["symbol"]: position for position in overview["positions"]}
    assert positions["OLD"]["quantity"] == pytest.approx(10)
    assert positions["OLD"]["cost_basis"] == pytest.approx(100)
    assert positions["OLD"]["realized_pnl"] == pytest.approx(0)
    assert all(account["cash_balance"] == pytest.approx(0) for account in overview["accounts"])


def test_token_migration_transfers_total_cost_and_merges_target_wac_via_api(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, _ids = portfolio_context
    account = make_account(client, "Migration USD", "USD")
    old_id = _add_crypto_instrument(factory, "MOLD", "Migration Old")
    new_id = _add_crypto_instrument(factory, "MNEW", "Migration New")
    unknown_old_id = _add_crypto_instrument(factory, "UOLD", "Unknown Old")
    unknown_target_id = _add_crypto_instrument(factory, "UTGT", "Unknown Target")
    base = {"account_id": account["id"], "currency": "USD", "fee": 0}

    post_tx(
        client,
        **base,
        transaction_type="OPENING_BALANCE",
        executed_at="2026-01-01T10:00:00",
        quantity=100,
        unit_price=5,
        instrument_id=old_id,
        total_value=500,
        valuation_method="cost_basis",
    )
    post_tx(
        client,
        **base,
        transaction_type="OPENING_BALANCE",
        executed_at="2026-01-01T10:05:00",
        quantity=20,
        unit_price=5,
        instrument_id=new_id,
        total_value=100,
        valuation_method="cost_basis",
    )
    migration = client.post(
        f"{BASE}/token-migrations",
        json={
            "account_id": account["id"],
            "out_instrument_id": old_id,
            "out_quantity": 40,
            "in_instrument_id": new_id,
            "in_quantity": 50,
            "out_executed_at": "2026-01-02T10:00:00",
            "in_executed_at": "2026-01-02T10:00:00",
            "currency": "USD",
            "transfer_group_id": "k3-migration-known",
        },
    )
    assert migration.status_code == 201, migration.text
    pair = migration.json()
    assert pair["out_transaction"]["transaction_type"] == "TOKEN_MIGRATION_OUT"
    assert pair["in_transaction"]["transaction_type"] == "TOKEN_MIGRATION_IN"
    assert pair["out_transaction"]["total_value"] is None
    assert pair["in_transaction"]["total_value"] is None

    overview = get_overview(client, "USD")
    positions = {position["symbol"]: position for position in overview["positions"]}
    assert positions["MOLD"]["quantity"] == pytest.approx(60)
    assert positions["MOLD"]["cost_basis"] == pytest.approx(300)
    assert positions["MOLD"]["avg_cost"] == pytest.approx(5)
    assert positions["MNEW"]["quantity"] == pytest.approx(70)
    assert positions["MNEW"]["cost_basis"] == pytest.approx(300)
    assert positions["MNEW"]["avg_cost"] == pytest.approx(300 / 70)
    assert positions["MOLD"]["realized_pnl"] == pytest.approx(0)
    assert positions["MNEW"]["realized_pnl"] == pytest.approx(0)
    assert overview["accounts"][0]["cash_balance"] == pytest.approx(0)

    same_asset = client.post(
        f"{BASE}/token-migrations",
        json={
            "account_id": account["id"],
            "out_instrument_id": old_id,
            "out_quantity": 1,
            "in_instrument_id": old_id,
            "in_quantity": 2,
            "out_executed_at": "2026-01-03T10:00:00",
            "in_executed_at": "2026-01-03T10:00:00",
            "currency": "USD",
            "transfer_group_id": "k3-same-asset",
        },
    )
    assert same_asset.status_code == 422, same_asset.text
    assert "farklı varlıklar" in same_asset.json()["detail"]

    forbidden_fee = client.post(
        f"{BASE}/token-migrations",
        json={
            "account_id": account["id"],
            "out_instrument_id": old_id,
            "out_quantity": 1,
            "in_instrument_id": new_id,
            "in_quantity": 1,
            "out_executed_at": "2026-01-03T10:00:00",
            "in_executed_at": "2026-01-03T10:00:00",
            "currency": "USD",
            "transfer_group_id": "k3-fee",
            "fee": 1,
        },
    )
    assert forbidden_fee.status_code == 422, forbidden_fee.text
    forbidden_value = client.post(
        f"{BASE}/token-migrations",
        json={
            "account_id": account["id"],
            "out_instrument_id": old_id,
            "out_quantity": 1,
            "in_instrument_id": new_id,
            "in_quantity": 1,
            "out_executed_at": "2026-01-03T10:00:00",
            "in_executed_at": "2026-01-03T10:00:00",
            "currency": "USD",
            "transfer_group_id": "k3-value",
            "total_value": 10,
        },
    )
    assert forbidden_value.status_code == 422, forbidden_value.text

    post_tx(
        client,
        **base,
        transaction_type="OPENING_BALANCE",
        executed_at="2026-01-04T10:00:00",
        quantity=10,
        unit_price=0,
        instrument_id=unknown_old_id,
    )
    post_tx(
        client,
        **base,
        transaction_type="OPENING_BALANCE",
        executed_at="2026-01-04T10:05:00",
        quantity=5,
        unit_price=10,
        instrument_id=unknown_target_id,
        total_value=50,
        valuation_method="cost_basis",
    )
    unknown_migration = client.post(
        f"{BASE}/token-migrations",
        json={
            "account_id": account["id"],
            "out_instrument_id": unknown_old_id,
            "out_quantity": 4,
            "in_instrument_id": unknown_target_id,
            "in_quantity": 3,
            "out_executed_at": "2026-01-05T10:00:00",
            "in_executed_at": "2026-01-05T10:00:00",
            "currency": "USD",
            "transfer_group_id": "k3-migration-unknown",
        },
    )
    assert unknown_migration.status_code == 201, unknown_migration.text
    after_unknown = get_overview(client, "USD")
    positions = {position["symbol"]: position for position in after_unknown["positions"]}
    assert positions["UOLD"]["quantity"] == pytest.approx(6)
    assert positions["UOLD"]["cost_basis"] is None
    assert positions["UTGT"]["quantity"] == pytest.approx(8)
    assert positions["UTGT"]["cost_basis"] is None
    assert positions["UTGT"]["avg_cost"] is None
    assert positions["UTGT"]["realized_pnl"] == pytest.approx(0)


def test_external_transfers_support_known_zero_unknown_cost_via_api(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, _ids = portfolio_context
    account = make_account(client, "External USD", "USD")
    btc_id = _add_crypto_instrument(factory, "EBTC", "External BTC")
    zero_id = _add_crypto_instrument(factory, "EZERO", "External Zero")
    unknown_id = _add_crypto_instrument(factory, "EUNK", "External Unknown")
    base = {"account_id": account["id"], "currency": "USD", "fee": 0}
    post_tx(
        client,
        **base,
        transaction_type="OPENING_BALANCE",
        executed_at="2026-01-01T10:00:00",
        quantity=10,
        unit_price=10,
        instrument_id=btc_id,
        total_value=100,
        valuation_method="cost_basis",
    )

    out = client.post(
        f"{BASE}/external-transfers",
        json={
            "account_id": account["id"],
            "direction": "out",
            "instrument_id": btc_id,
            "quantity": 4,
            "executed_at": "2026-01-02T10:00:00",
            "currency": "USD",
        },
    )
    assert out.status_code == 201, out.text
    assert out.json()["transaction_type"] == "EXTERNAL_TRANSFER_OUT"
    assert out.json()["transfer_group_id"] is None
    assert out.json()["total_value"] is None

    overview = get_overview(client, "USD")
    position = next(item for item in overview["positions"] if item["symbol"] == "EBTC")
    assert position["quantity"] == pytest.approx(6)
    assert position["cost_basis"] == pytest.approx(60)
    assert position["realized_pnl"] == pytest.approx(0)
    assert overview["accounts"][0]["cash_balance"] == pytest.approx(0)

    known_in = client.post(
        f"{BASE}/external-transfers",
        json={
            "account_id": account["id"],
            "direction": "in",
            "instrument_id": btc_id,
            "quantity": 4,
            "executed_at": "2026-01-03T10:00:00",
            "currency": "USD",
            "total_value": 80,
            "valuation_method": "cost_basis",
        },
    )
    assert known_in.status_code == 201, known_in.text
    assert known_in.json()["transaction_type"] == "EXTERNAL_TRANSFER_IN"
    overview = get_overview(client, "USD")
    position = next(item for item in overview["positions"] if item["symbol"] == "EBTC")
    assert position["quantity"] == pytest.approx(10)
    assert position["cost_basis"] == pytest.approx(140)
    assert position["avg_cost"] == pytest.approx(14)
    assert position["realized_pnl"] == pytest.approx(0)

    unknown_in = client.post(
        f"{BASE}/external-transfers",
        json={
            "account_id": account["id"],
            "direction": "in",
            "instrument_id": btc_id,
            "quantity": 1,
            "executed_at": "2026-01-04T10:00:00",
            "currency": "USD",
        },
    )
    assert unknown_in.status_code == 201, unknown_in.text
    assert unknown_in.json()["total_value"] is None
    assert unknown_in.json()["valuation_method"] is None
    overview = get_overview(client, "USD")
    position = next(item for item in overview["positions"] if item["symbol"] == "EBTC")
    assert position["quantity"] == pytest.approx(11)
    assert position["cost_basis"] is None
    assert position["avg_cost"] is None

    zero_in = client.post(
        f"{BASE}/external-transfers",
        json={
            "account_id": account["id"],
            "direction": "in",
            "instrument_id": zero_id,
            "quantity": 5,
            "executed_at": "2026-01-05T10:00:00",
            "currency": "USD",
            "total_value": 0,
            "valuation_method": "cost_basis",
        },
    )
    assert zero_in.status_code == 201, zero_in.text
    unknown_new = client.post(
        f"{BASE}/external-transfers",
        json={
            "account_id": account["id"],
            "direction": "in",
            "instrument_id": unknown_id,
            "quantity": 5,
            "executed_at": "2026-01-05T10:05:00",
            "currency": "USD",
        },
    )
    assert unknown_new.status_code == 201, unknown_new.text
    overview = get_overview(client, "USD")
    positions = {item["symbol"]: item for item in overview["positions"]}
    assert positions["EZERO"]["cost_basis"] == pytest.approx(0)
    assert positions["EZERO"]["avg_cost"] == pytest.approx(0)
    assert positions["EZERO"]["realized_pnl"] == pytest.approx(0)
    assert positions["EUNK"]["cost_basis"] is None
    assert positions["EUNK"]["avg_cost"] is None
    assert positions["EUNK"]["realized_pnl"] == pytest.approx(0)

    unknown_out = client.post(
        f"{BASE}/external-transfers",
        json={
            "account_id": account["id"],
            "direction": "out",
            "instrument_id": unknown_id,
            "quantity": 2,
            "executed_at": "2026-01-06T10:00:00",
            "currency": "USD",
        },
    )
    assert unknown_out.status_code == 201, unknown_out.text
    overview = get_overview(client, "USD")
    position = next(item for item in overview["positions"] if item["symbol"] == "EUNK")
    assert position["quantity"] == pytest.approx(3)
    assert position["cost_basis"] is None
    assert position["realized_pnl"] == pytest.approx(0)

    missing_method = client.post(
        f"{BASE}/external-transfers",
        json={
            "account_id": account["id"],
            "direction": "in",
            "instrument_id": zero_id,
            "quantity": 1,
            "executed_at": "2026-01-07T10:00:00",
            "currency": "USD",
            "total_value": 10,
        },
    )
    assert missing_method.status_code == 422, missing_method.text
    method_without_value = client.post(
        f"{BASE}/external-transfers",
        json={
            "account_id": account["id"],
            "direction": "in",
            "instrument_id": zero_id,
            "quantity": 1,
            "executed_at": "2026-01-07T10:00:00",
            "currency": "USD",
            "valuation_method": "cost_basis",
        },
    )
    assert method_without_value.status_code == 422, method_without_value.text
    out_with_value = client.post(
        f"{BASE}/external-transfers",
        json={
            "account_id": account["id"],
            "direction": "out",
            "instrument_id": zero_id,
            "quantity": 1,
            "executed_at": "2026-01-07T10:00:00",
            "currency": "USD",
            "total_value": 1,
            "valuation_method": "cost_basis",
        },
    )
    assert out_with_value.status_code == 422, out_with_value.text
    forbidden_group = client.post(
        f"{BASE}/external-transfers",
        json={
            "account_id": account["id"],
            "direction": "in",
            "instrument_id": zero_id,
            "quantity": 1,
            "executed_at": "2026-01-07T10:00:00",
            "currency": "USD",
            "transfer_group_id": "not-allowed",
        },
    )
    assert forbidden_group.status_code == 422, forbidden_group.text


def test_unknown_cost_opening_is_accepted_and_distinct_from_known_zero_via_api(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, _ids = portfolio_context
    account = make_account(client, "Crypto USD", "USD")
    btc_id = _add_crypto_instrument(factory, "BTC", "Bitcoin")
    eth_id = _add_crypto_instrument(factory, "ETH", "Ethereum")
    base = {"account_id": account["id"], "currency": "USD", "fee": 0}

    unknown = post_tx(
        client,
        **base,
        transaction_type="OPENING_BALANCE",
        executed_at="2026-01-01T10:00:00",
        quantity=10,
        unit_price=0,
        instrument_id=btc_id,
    )
    assert unknown["total_value"] is None
    assert unknown["valuation_method"] is None

    known_zero = post_tx(
        client,
        **base,
        transaction_type="OPENING_BALANCE",
        executed_at="2026-01-01T10:05:00",
        quantity=5,
        unit_price=0,
        instrument_id=eth_id,
        total_value=0,
        valuation_method="cost_basis",
    )
    assert known_zero["total_value"] == 0
    assert known_zero["valuation_method"] == "cost_basis"

    bad_combo = client.post(
        f"{BASE}/transactions",
        json={
            **base,
            "transaction_type": "OPENING_BALANCE",
            "executed_at": "2026-01-01T10:10:00",
            "quantity": 1,
            "unit_price": 0,
            "instrument_id": btc_id,
            "valuation_method": "cost_basis",
        },
    )
    assert bad_combo.status_code == 422
    assert "Maliyet tabanı bilinmeyen" in bad_combo.json()["detail"]

    overview = get_overview(client, "USD")
    positions = {position["symbol"]: position for position in overview["positions"]}
    assert positions["BTC"]["quantity"] == pytest.approx(10)
    assert positions["BTC"]["cost_basis"] is None
    assert positions["BTC"]["avg_cost"] is None
    assert positions["BTC"]["unrealized_pnl"] is None
    assert positions["BTC"]["realized_pnl"] == pytest.approx(0)
    assert "unknown_cost_basis" in positions["BTC"]["warnings"]
    assert positions["ETH"]["quantity"] == pytest.approx(5)
    assert positions["ETH"]["cost_basis"] == pytest.approx(0)
    assert positions["ETH"]["avg_cost"] == pytest.approx(0)
    assert "unknown_cost_basis" not in positions["ETH"]["warnings"]
    assert overview["summary"]["total_cost_basis"] is None
    assert overview["summary"]["realized_pnl"] == pytest.approx(0)

    sale = post_tx(
        client,
        **base,
        transaction_type="SELL",
        executed_at="2026-01-02T10:00:00",
        quantity=4,
        unit_price=100,
        instrument_id=btc_id,
    )
    assert sale["transaction_type"] == "SELL"
    after = get_overview(client, "USD")
    btc_after = next(position for position in after["positions"] if position["symbol"] == "BTC")
    assert btc_after["quantity"] == pytest.approx(6)
    assert btc_after["cost_basis"] is None
    assert btc_after["realized_pnl"] is None
    assert after["summary"]["realized_pnl"] is None
    assert after["summary"]["realized_pnl_reporting"] is None
    assert after["accounts"][0]["cash_balance"] == pytest.approx(400)


# ---------------------------------------------------------------------------
# M10 Stage 2.1 — K1 generic edit/delete safety
# ---------------------------------------------------------------------------


def _transaction_from_list(client: TestClient, transaction_id: int) -> dict:
    response = client.get(f"{BASE}/transactions")
    assert response.status_code == 200, response.text
    return next(item for item in response.json() if item["id"] == transaction_id)


def test_generic_transaction_edit_delete_rejects_transfer_and_advanced_records(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, _ids = portfolio_context
    account = make_account(client, "K1 USD", "USD")
    target_account = make_account(client, "K1 Hedef", "USD")
    btc_id = _add_crypto_instrument(factory, "K1BTC", "K1 Bitcoin")
    usdt_id = _add_crypto_instrument(factory, "USDT", "Tether")
    bnb_id = _add_crypto_instrument(factory, "K1BNB", "K1 BNB")
    eth_id = _add_crypto_instrument(factory, "K1ETH", "K1 Ethereum")
    old_id = _add_crypto_instrument(factory, "K1OLD", "K1 Old")
    _add_crypto_instrument(factory, "K1NEW", "K1 New")
    base = {"account_id": account["id"], "currency": "USD", "fee": 0}

    opening_usdt = post_tx(
        client,
        **base,
        transaction_type="OPENING_BALANCE",
        executed_at="2026-01-01T10:00:00",
        quantity=1000,
        unit_price=1,
        instrument_id=usdt_id,
        total_value=990,
        valuation_method="cost_basis",
    )
    opening_bnb = post_tx(
        client,
        **base,
        transaction_type="OPENING_BALANCE",
        executed_at="2026-01-01T10:05:00",
        quantity=10,
        unit_price=30,
        instrument_id=bnb_id,
        total_value=300,
        valuation_method="cost_basis",
    )
    reward = post_tx(
        client,
        **base,
        transaction_type="REWARD",
        executed_at="2026-01-02T10:00:00",
        quantity=0.5,
        unit_price=0,
        instrument_id=btc_id,
        total_value=0,
        valuation_method="zero_cost",
    )
    advanced_buy = post_tx(
        client,
        **base,
        transaction_type="BUY",
        executed_at="2026-01-03T10:00:00",
        quantity=0.1,
        unit_price=10000,
        instrument_id=btc_id,
        secondary_instrument_id=usdt_id,
        secondary_quantity=1000,
        settlement_conversion_method="PEG_ASSUMPTION",
        fee_instrument_id=bnb_id,
        fee_quantity=1,
    )
    advanced_sell = post_tx(
        client,
        **base,
        transaction_type="SELL",
        executed_at="2026-01-04T10:00:00",
        quantity=0.1,
        unit_price=10000,
        instrument_id=btc_id,
        fee_instrument_id=bnb_id,
        fee_quantity=0.5,
    )
    swap = post_tx(
        client,
        **base,
        transaction_type="SWAP",
        executed_at="2026-01-05T10:00:00",
        quantity=0.05,
        unit_price=10000,
        instrument_id=btc_id,
        secondary_instrument_id=eth_id,
        secondary_quantity=0.2,
    )
    opening_old = post_tx(
        client,
        **base,
        transaction_type="OPENING_BALANCE",
        executed_at="2026-01-06T10:00:00",
        quantity=10,
        unit_price=1,
        instrument_id=old_id,
        total_value=100,
        valuation_method="cost_basis",
    )
    pair_response = client.post(
        f"{BASE}/asset-transfers",
        json={
            "source_account_id": account["id"],
            "destination_account_id": target_account["id"],
            "out_instrument_id": old_id,
            "out_quantity": 10,
            "in_instrument_id": old_id,
            "in_quantity": 10,
            "out_executed_at": "2026-01-07T10:00:00",
            "in_executed_at": "2026-01-07T10:00:00",
            "currency": "USD",
            "transfer_group_id": "k1-transfer-1",
        },
    )
    assert pair_response.status_code == 201, pair_response.text
    pair = pair_response.json()
    transfer = post_tx(
        client,
        **base,
        transaction_type="TRANSFER",
        executed_at="2026-01-08T10:00:00",
        quantity=50,
        unit_price=1,
        fx_rate=1,
        transfer_account_id=target_account["id"],
    )

    protected = [
        opening_usdt,
        opening_bnb,
        reward,
        advanced_buy,
        advanced_sell,
        swap,
        opening_old,
        pair["out_transaction"],
        pair["in_transaction"],
        transfer,
    ]
    legacy_replacement = {
        **base,
        "transaction_type": "BUY",
        "executed_at": "2026-02-01T10:00:00",
        "quantity": 1,
        "unit_price": 10,
        "instrument_id": btc_id,
        "note": "genel akıştan değişim denemesi",
    }

    for original in protected:
        before = _transaction_from_list(client, original["id"])
        put_response = client.put(
            f"{BASE}/transactions/{original['id']}",
            json=legacy_replacement,
        )
        assert put_response.status_code == 409, put_response.text
        assert "salt okunur" in put_response.json()["detail"].lower()
        delete_response = client.delete(f"{BASE}/transactions/{original['id']}")
        assert delete_response.status_code == 409, delete_response.text
        assert "salt okunur" in delete_response.json()["detail"].lower()
        after = _transaction_from_list(client, original["id"])
        assert after == before


def test_put_cannot_convert_legacy_transaction_to_transfer_or_advanced_payload(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, _factory, ids = portfolio_context
    account = make_account(client, "K1 USD Simple", "USD")
    target_account = make_account(client, "K1 USD Simple Hedef", "USD")
    simple = post_tx(
        client,
        account_id=account["id"],
        transaction_type="BUY",
        executed_at="2026-01-10T10:00:00",
        quantity=1,
        unit_price=100,
        fee=0,
        currency="USD",
        fx_rate=1,
        instrument_id=ids["AAPL"],
        note="basit alış",
    )
    before = _transaction_from_list(client, simple["id"])
    common = {
        "account_id": account["id"],
        "executed_at": "2026-01-11T10:00:00",
        "quantity": 100,
        "unit_price": 1,
        "fee": 0,
        "currency": "USD",
        "fx_rate": 1,
        "note": "dönüşüm denemesi",
    }

    to_transfer = client.put(
        f"{BASE}/transactions/{simple['id']}",
        json={
            **common,
            "transaction_type": "TRANSFER",
            "transfer_account_id": target_account["id"],
        },
    )
    assert to_transfer.status_code == 409, to_transfer.text
    assert "salt okunur" in to_transfer.json()["detail"].lower()

    to_advanced = client.put(
        f"{BASE}/transactions/{simple['id']}",
        json={
            **common,
            "transaction_type": "BUY",
            "instrument_id": ids["AAPL"],
            "total_value": 0,
            "valuation_method": "cost_basis",
        },
    )
    assert to_advanced.status_code == 409, to_advanced.text
    assert "salt okunur" in to_advanced.json()["detail"].lower()
    assert _transaction_from_list(client, simple["id"]) == before

    deleted = client.delete(f"{BASE}/transactions/{simple['id']}")
    assert deleted.status_code == 204, deleted.text


def test_reward_income_overview_keeps_closed_history_and_zero_distinct(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, _ids = portfolio_context
    account_a = make_account(client, "Reward A USD", "USD")
    account_b = make_account(client, "Reward B USD", "USD")
    btc_id = _add_crypto_instrument(factory, "RWBTC", "Reward Bitcoin")
    eth_id = _add_crypto_instrument(factory, "RWETH", "Reward Ethereum")
    zero_id = _add_crypto_instrument(factory, "RWZERO", "Reward Zero")
    base_a = {"account_id": account_a["id"], "currency": "USD", "fee": 0}
    base_b = {"account_id": account_b["id"], "currency": "USD", "fee": 0}

    post_tx(
        client,
        **base_a,
        transaction_type="REWARD",
        executed_at="2026-01-01T10:00:00",
        quantity=5,
        unit_price=50,
        instrument_id=btc_id,
        total_value=250,
        valuation_method="manual_value",
    )
    post_tx(
        client,
        **base_a,
        transaction_type="REWARD",
        executed_at="2026-01-01T10:05:00",
        quantity=2,
        unit_price=60,
        instrument_id=eth_id,
        total_value=120,
        valuation_method="manual_value",
    )
    post_tx(
        client,
        **base_a,
        transaction_type="REWARD",
        executed_at="2026-01-01T10:10:00",
        quantity=10,
        unit_price=0,
        instrument_id=zero_id,
        total_value=0,
        valuation_method="zero_cost",
    )
    post_tx(
        client,
        **base_b,
        transaction_type="REWARD",
        executed_at="2026-01-01T10:15:00",
        quantity=3,
        unit_price=30,
        instrument_id=btc_id,
        total_value=90,
        valuation_method="manual_value",
    )
    post_tx(
        client,
        **base_a,
        transaction_type="SELL",
        executed_at="2026-01-02T10:00:00",
        quantity=2,
        unit_price=60,
        instrument_id=eth_id,
    )

    overview = get_overview(client, "USD")
    positions = {position["symbol"]: position for position in overview["positions"]}
    accounts = {account["account_id"]: account for account in overview["accounts"]}
    assert "RWETH" not in positions
    assert positions["RWBTC"]["reward_income"] == pytest.approx(340)
    assert positions["RWBTC"]["reward_income_display"] == pytest.approx(340)
    assert positions["RWBTC"]["reward_income_reporting"] == pytest.approx(340)
    assert positions["RWBTC"]["quantity"] == pytest.approx(8)
    assert positions["RWBTC"]["realized_pnl"] == pytest.approx(0)
    assert positions["RWZERO"]["reward_income"] == pytest.approx(0)
    assert positions["RWZERO"]["reward_income_display"] == pytest.approx(0)
    assert positions["RWZERO"]["reward_income_reporting"] == pytest.approx(0)
    assert accounts[account_a["id"]]["reward_income"] == pytest.approx(370)
    assert accounts[account_a["id"]]["reward_income_display"] == pytest.approx(370)
    assert accounts[account_a["id"]]["reward_income_reporting"] == pytest.approx(370)
    assert accounts[account_b["id"]]["reward_income"] == pytest.approx(90)
    summary = overview["summary"]
    assert summary["reward_income"] == pytest.approx(460)
    assert summary["reward_income_reporting"] == pytest.approx(460)
    assert summary["total_cash_value"] == pytest.approx(120)
    assert summary["realized_pnl"] == pytest.approx(0)
    assert summary["dividend_income"] == pytest.approx(0)
    assert summary["reward_income_reporting"] != summary["realized_pnl"]


def test_reward_income_missing_fx_is_null_with_warning_via_api(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, _ids = portfolio_context
    account = make_account(client, "Reward TRY", "TRY")
    btc_id = _add_crypto_instrument(factory, "FXRW", "FX Reward")
    post_tx(
        client,
        account_id=account["id"],
        transaction_type="REWARD",
        executed_at="2026-01-01T10:00:00",
        quantity=5,
        unit_price=20,
        fee=0,
        currency="USD",
        fx_rate=32.5,
        instrument_id=btc_id,
        total_value=100,
        valuation_method="manual_value",
    )

    overview = get_overview(client, "EUR")
    position = overview["positions"][0]
    account_view = overview["accounts"][0]
    summary = overview["summary"]
    assert position["reward_income"] == pytest.approx(100)
    assert position["reward_income_display"] is None
    assert position["reward_income_reporting"] is None
    assert "missing_fx" in position["warnings"]
    assert "missing_historical_fx" in position["warnings"]
    assert account_view["reward_income"] == pytest.approx(3250)
    assert account_view["reward_income_display"] is None
    assert account_view["reward_income_reporting"] is None
    assert "missing_fx" in account_view["warnings"]
    assert "missing_historical_fx" in account_view["warnings"]
    assert summary["reward_income"] is None
    assert summary["reward_income_reporting"] is None
    assert "missing_fx" in summary["warnings"]
    assert "missing_historical_fx" in summary["warnings"]


def test_usdt_settlement_requires_explicit_peg_assumption_without_silent_one_to_one(
    portfolio_context: tuple[TestClient, FakeProvider, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _provider, factory, _ids = portfolio_context
    account = make_account(client, "Binance USD", "USD")
    btc_id = _add_crypto_instrument(factory, "BTC", "Bitcoin")
    usdt_id = _add_crypto_instrument(factory, "USDT", "Tether")
    base_payload = {
        "account_id": account["id"],
        "currency": "USD",
        "fx_rate": 1,
    }
    post_tx(
        client,
        **base_payload,
        transaction_type="OPENING_BALANCE",
        executed_at="2026-01-01T10:00:00",
        quantity=1000,
        unit_price=0,
        instrument_id=usdt_id,
        total_value=1000,
        valuation_method="cost_basis",
    )
    # Without an explicit conversion assumption the ledger must not silently
    # value the USDT leg at 1:1 (or zero).
    missing = client.post(
        f"{BASE}/transactions",
        json={
            **base_payload,
            "transaction_type": "BUY",
            "executed_at": "2026-01-02T10:00:00",
            "quantity": 0.01,
            "unit_price": 10000,
            "instrument_id": btc_id,
            "secondary_instrument_id": usdt_id,
            "secondary_quantity": 100,
            "fee": 0,
        },
    )
    assert missing.status_code == 422, missing.text
    assert "PEG_ASSUMPTION" in missing.json()["detail"]
    with factory() as session:
        transactions = session.scalars(select(PortfolioTransaction)).all()
        assert [tx.transaction_type for tx in transactions] == ["OPENING_BALANCE"]
    response = client.post(
        f"{BASE}/transactions",
        json={
            **base_payload,
            "transaction_type": "BUY",
            "executed_at": "2026-01-02T10:00:00",
            "quantity": 0.01,
            "unit_price": 10000,
            "instrument_id": btc_id,
            "secondary_instrument_id": usdt_id,
            "secondary_quantity": 100,
            "settlement_conversion_method": "PEG_ASSUMPTION",
            "fee": 0,
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["settlement_conversion_method"] == "PEG_ASSUMPTION"
    # A non-USDT method on a trade without a secondary asset is rejected too.
    invalid_method = client.post(
        f"{BASE}/transactions",
        json={
            **base_payload,
            "transaction_type": "BUY",
            "executed_at": "2026-01-03T10:00:00",
            "quantity": 0.01,
            "unit_price": 10000,
            "instrument_id": btc_id,
            "fee": 0,
            "settlement_conversion_method": "PEG_ASSUMPTION",
        },
    )
    assert invalid_method.status_code == 422

    eth_id = _add_crypto_instrument(factory, "ETH", "Ethereum")
    post_tx(
        client,
        **base_payload,
        transaction_type="OPENING_BALANCE",
        executed_at="2026-01-01T11:00:00",
        quantity=1000,
        unit_price=0,
        instrument_id=eth_id,
        total_value=1000,
        valuation_method="cost_basis",
    )
    non_usdt_peg = client.post(
        f"{BASE}/transactions",
        json={
            **base_payload,
            "transaction_type": "BUY",
            "executed_at": "2026-01-03T10:00:00",
            "quantity": 0.01,
            "unit_price": 10000,
            "instrument_id": btc_id,
            "secondary_instrument_id": eth_id,
            "secondary_quantity": 10,
            "settlement_conversion_method": "PEG_ASSUMPTION",
            "fee": 0,
        },
    )
    assert non_usdt_peg.status_code == 422, non_usdt_peg.text
    assert "USDT/USD" in non_usdt_peg.json()["detail"]
    # Legacy non-USDT secondary valuation remains supported without the USDT
    # peg label.
    legacy_non_usdt = client.post(
        f"{BASE}/transactions",
        json={
            **base_payload,
            "transaction_type": "BUY",
            "executed_at": "2026-01-04T10:00:00",
            "quantity": 0.01,
            "unit_price": 10000,
            "instrument_id": btc_id,
            "secondary_instrument_id": eth_id,
            "secondary_quantity": 10,
            "fee": 0,
        },
    )
    assert legacy_non_usdt.status_code == 201, legacy_non_usdt.text
    assert legacy_non_usdt.json()["settlement_conversion_method"] is None
    # A manual asset secondary cannot borrow the USDT peg assumption either.
    manual = client.post(
        f"{BASE}/manual-assets",
        json={
            "symbol": "PEGGED",
            "name": "Manual Pegged Asset",
            "asset_type": "other",
            "currency": "USD",
        },
    )
    assert manual.status_code == 201, manual.text
    manual_id = manual.json()["id"]
    post_tx(
        client,
        **base_payload,
        transaction_type="OPENING_BALANCE",
        executed_at="2026-01-01T12:00:00",
        quantity=1000,
        unit_price=0,
        manual_asset_id=manual_id,
        total_value=1000,
        valuation_method="cost_basis",
    )
    manual_peg = client.post(
        f"{BASE}/transactions",
        json={
            **base_payload,
            "transaction_type": "BUY",
            "executed_at": "2026-01-05T10:00:00",
            "quantity": 0.01,
            "unit_price": 10000,
            "instrument_id": btc_id,
            "secondary_manual_asset_id": manual_id,
            "secondary_quantity": 10,
            "settlement_conversion_method": "PEG_ASSUMPTION",
            "fee": 0,
        },
    )
    assert manual_peg.status_code == 422, manual_peg.text
    assert "USDT/USD" in manual_peg.json()["detail"]
