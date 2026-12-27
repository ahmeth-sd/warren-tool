"""M10 Stage 3 Binance atomic import: Small Asset, rewards, overlap, audit, rollback."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Generator
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.time import utc_now_naive
from app.db.models import (
    ImportBatch,
    ImportSourceRow,
    Instrument,
    OHLCVBar,
    PortfolioTransaction,
)
from app.main import create_app
from tests.support import FakeProvider

BASE = "/api/portfolio"
HEADER = "User ID,Time,Account,Operation,Coin,Change,Remark"
SECRET_USER = "SECRET-USER-STAGE3"
SECRET_REF = "walletsecretstage3ref123456"
SECRET_CAMPAIGN = "P_STAGE3SECRET"


def make_csv(rows: list[list[str]], *, user_id: str = SECRET_USER) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["User ID", "Time", "Account", "Operation", "Coin", "Change", "Remark"])
    for row in rows:
        writer.writerow([user_id, *row])
    return buffer.getvalue().encode("utf-8-sig")


def preview_csv(
    client: TestClient,
    content: bytes,
    filename: str = "Binance-Transaction-History-202612221934(UTC+3)-part1-of1.csv",
):
    return client.post(
        f"{BASE}/import/preview",
        files={"file": (filename, content, "text/csv")},
    )


def commit_csv(
    client: TestClient,
    content: bytes,
    payload: dict,
    filename: str = "Binance-Transaction-History-202612221934(UTC+3)-part1-of1.csv",
):
    return client.post(
        f"{BASE}/import/commit",
        files={"file": (filename, content, "text/csv")},
        data={"payload": json.dumps(payload)},
    )


@pytest.fixture()
def ctx(
    migrated_database: tuple[sessionmaker[Session], str],
) -> Generator[tuple[TestClient, sessionmaker[Session]], None, None]:
    factory, url = migrated_database
    settings = Settings(
        _env_file=None,
        app_env="test",
        log_level="INFO",
        database_url=url,
        gemini_api_key=None,
    )
    app = create_app(settings=settings, market_data_provider=FakeProvider())
    with TestClient(app) as client:
        yield client, factory


def make_account(
    client: TestClient, name: str = "Binance USD", currency: str = "USD"
) -> dict:
    response = client.post(
        f"{BASE}/accounts",
        json={
            "name": name,
            "currency": currency,
            "broker": "Binance",
            "account_type": "crypto",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def ensure_crypto_instrument(factory: sessionmaker[Session], symbol: str) -> int:
    with factory() as session:
        existing = session.scalar(
            select(Instrument).where(
                Instrument.symbol == symbol,
                Instrument.exchange == "CRYPTO",
                Instrument.currency == "USD",
            )
        )
        if existing is not None:
            return existing.id
        instrument = Instrument(
            symbol=symbol,
            exchange="CRYPTO",
            currency="USD",
            asset_type="crypto",
            name=symbol,
            timezone="UTC",
            is_active=True,
        )
        session.add(instrument)
        session.commit()
        return instrument.id


def seed_opening(
    client: TestClient,
    factory: sessionmaker[Session],
    account_id: int,
    symbol: str,
    quantity: str,
    total_value: str | None,
    *,
    executed_at: str = "2020-01-01T00:00:00",
) -> int:
    instrument_id = ensure_crypto_instrument(factory, symbol)
    payload: dict = {
        "account_id": account_id,
        "transaction_type": "OPENING_BALANCE",
        "executed_at": executed_at,
        "quantity": quantity,
        "unit_price": 0,
        "fee": 0,
        "currency": "USD",
        "fx_rate": 1,
        "instrument_id": instrument_id,
    }
    if total_value is not None:
        payload["total_value"] = total_value
        payload["valuation_method"] = "cost_basis"
    response = client.post(f"{BASE}/transactions", json=payload)
    assert response.status_code == 201, response.text
    return instrument_id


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
                open=close,
                high=close,
                low=close,
                close=close,
                adj_close=close,
                volume=1000,
                source_provider="test",
                fetched_at=utc_now_naive(),
            )
        )
        session.commit()


def base_payload(preview_body: dict, account_id: int) -> dict:
    return {
        "file_hash": preview_body["file_hash"],
        "plan_hash": preview_body["plan_hash"],
        "account_by_currency": {"USD": account_id},
        "rows": [],
        "allow_duplicate_indexes": [],
        "event_decisions": [],
        "valuations": [],
    }


def get_preview(client: TestClient, content: bytes) -> dict:
    response = preview_csv(client, content)
    assert response.status_code == 200, response.text
    return response.json()


def overview_positions(client: TestClient) -> dict[str, dict]:
    response = client.get(f"{BASE}", params={"display_currency": "USD"})
    assert response.status_code == 200, response.text
    return {item["symbol"]: item for item in response.json()["positions"]}


# ---------------------------------------------------------------------------
# Preview / plan / reward valuation
# ---------------------------------------------------------------------------


def test_preview_plan_hash_commit_equality_and_no_preview_writes(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = make_csv(
        [
            ["2023-06-22 04:43:22", "Spot", "Staking Rewards", "AVAX", "2", ""],
        ]
    )
    with factory() as session:
        before_batches = session.scalar(select(func.count()).select_from(ImportBatch))
        before_tx = session.scalar(select(func.count()).select_from(PortfolioTransaction))
        before_inst = session.scalar(select(func.count()).select_from(Instrument))
    body = get_preview(client, content)
    assert body["binance"]["stage1_read_only"] is False
    assert body["binance"]["commit_enabled"] is True
    assert body["plan_hash"] == body["binance"]["plan_hash"]
    assert body["currencies"] == ["USD"]
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(ImportBatch)) == before_batches
        assert session.scalar(select(func.count()).select_from(PortfolioTransaction)) == before_tx
        assert session.scalar(select(func.count()).select_from(Instrument)) == before_inst

    payload = base_payload(body, account["id"])
    payload["valuations"] = [
        {
            "source_index": 1,
            "total_value": 10,
            "valuation_method": "manual_value",
        }
    ]
    response = commit_csv(client, content, payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["plan_hash"] == body["plan_hash"]
    assert result["created_count"] == 1
    assert result["by_type"] == {"REWARD": 1}
    assert result["audit_row_count"] == 1
    tx_payload = None
    with factory() as session:
        tx = session.scalar(select(PortfolioTransaction))
        assert tx is not None
        tx_payload = tx
        assert tx.transaction_type == "REWARD"
        assert tx.total_value == Decimal("10")
        assert tx.valuation_method == "manual_value"
        audit = session.scalar(select(ImportSourceRow))
        assert audit is not None
        assert audit.action == "imported"
        assert audit.transaction_id == tx.id
    assert tx_payload is not None


def test_reward_missing_valuation_blocks_commit_and_explicit_zero_cost_works(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = make_csv(
        [
            ["2023-07-11 20:42:58", "Spot", "Staking Rewards", "AVAX", "2", ""],
            ["2023-07-11 20:42:59", "Spot", "Referral Commission", "USDC", "3", ""],
        ]
    )
    body = get_preview(client, content)
    assert body["binance"]["status_counts"].get("needs_valuation") == 2
    assert body["binance"]["summary"]["reward_valuation_required"] == 2
    codes = {item["decision_code"] for item in body["binance"]["decision_items"]}
    assert "reward_valuation_required" in codes
    assert body["binance"]["reward_summary"]["by_category"]["staking"] == 1
    assert body["binance"]["reward_summary"]["by_category"]["referral_commission"] == 1

    payload = base_payload(body, account["id"])
    blocked = commit_csv(client, content, payload)
    assert blocked.status_code == 422
    assert "değer" in blocked.json()["detail"].lower()
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PortfolioTransaction)) == 0
        assert session.scalar(select(func.count()).select_from(ImportBatch)) == 0

    # Automatic zero_cost is forbidden; explicit zero_cost with total 0 is allowed.
    payload["valuations"] = [
        {
            "source_index": 1,
            "total_value": 0,
            "valuation_method": "zero_cost",
        },
        {
            "source_index": 2,
            "total_value": 0,
            "valuation_method": "manual_value",
        },
    ]
    invalid_zero = commit_csv(client, content, payload)
    assert invalid_zero.status_code == 422
    payload["valuations"][1] = {
        "source_index": 2,
        "total_value": 30,
        "valuation_method": "manual_value",
    }
    response = commit_csv(client, content, payload)
    assert response.status_code == 200, response.text
    assert response.json()["by_type"] == {"REWARD": 2}
    with factory() as session:
        txs = session.scalars(
            select(PortfolioTransaction).order_by(PortfolioTransaction.executed_at)
        ).all()
        assert len(txs) == 2
        assert txs[0].valuation_method == "zero_cost"
        assert txs[0].total_value == 0
        assert txs[1].valuation_method == "manual_value"
        assert txs[1].total_value == Decimal("30")
        assert txs[0].fee == 0 and txs[1].fee == 0


def test_verified_stored_ohlcv_price_auto_values_reward(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    avax_id = ensure_crypto_instrument(factory, "AVAX")
    insert_daily_bar(factory, avax_id, date(2023, 6, 22), 12.5)
    content = make_csv(
        [["2023-06-22 04:43:22", "Spot", "Simple Earn Flexible Interest", "AVAX", "2", ""]]
    )
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
    assert event["kind"] == "REWARD"
    assert event["valuation_status"] == "verified_price"
    assert event["valuation_method"] == "verified_price"
    assert event["total_value"] == "25"
    assert body["binance"]["summary"]["reward_valuation_required"] == 0
    payload = base_payload(body, account["id"])
    response = commit_csv(client, content, payload)
    assert response.status_code == 200, response.text
    assert response.json()["by_type"] == {"REWARD": 1}
    with factory() as session:
        tx = session.scalar(select(PortfolioTransaction))
        assert tx is not None
        assert tx.total_value == Decimal("25")
        assert tx.valuation_method == "verified_price"
        assert tx.unit_price == 0


# ---------------------------------------------------------------------------
# Small Assets Exchange
# ---------------------------------------------------------------------------


def test_small_asset_known_value_realizes_source_pnl_and_sets_bnb_cost(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    seed_opening(client, factory, account["id"], "MYCOIN", "10", "100")
    content = make_csv(
        [
            [
                "2024-04-02 00:42:02",
                "Spot",
                "Small Assets Exchange BNB",
                "MYCOIN",
                "-10",
                "MYCOIN to BNB",
            ],
            [
                "2024-04-02 00:42:02",
                "Spot",
                "Small Assets Exchange BNB",
                "BNB",
                "0.001",
                "MYCOIN to BNB",
            ],
        ]
    )
    body = get_preview(client, content)
    assert body["binance"]["classification_counts"]["SMALL_ASSET_EXCHANGE"] == 2
    assert body["binance"]["summary"]["swap_events"] == 0
    event = body["binance"]["events"][0]
    assert event["kind"] == "SMALL_ASSET_EXCHANGE"
    assert event["source_coin"] == "MYCOIN"
    assert event["valuation_status"] == "unknown"
    payload = base_payload(body, account["id"])
    payload["valuations"] = [
        {
            "event_group_id": event["event_group_id"],
            "total_value": 120,
            "valuation_method": "manual_value",
        }
    ]
    response = commit_csv(client, content, payload)
    assert response.status_code == 200, response.text
    assert response.json()["by_type"] == {"SMALL_ASSET_EXCHANGE": 1}
    with factory() as session:
        tx = session.scalar(
            select(PortfolioTransaction).where(
                PortfolioTransaction.transaction_type == "SMALL_ASSET_EXCHANGE"
            )
        )
        assert tx is not None
        assert tx.quantity == Decimal("10")
        assert tx.unit_price == Decimal("1")
        assert tx.fee == 0
        assert tx.total_value == Decimal("120")
        assert tx.valuation_method == "manual_value"
        assert tx.secondary_instrument_id is not None
        secondary = session.get(Instrument, tx.secondary_instrument_id)
        assert secondary is not None and secondary.symbol == "BNB"
        audits = session.scalars(select(ImportSourceRow)).all()
        assert len(audits) == 2
        assert {audit.action for audit in audits} == {"imported"}
        assert {audit.transaction_id for audit in audits} == {tx.id}
        assert all(audit.remark_masked != "MYCOIN to BNB" for audit in audits)
    positions = overview_positions(client)
    assert "MYCOIN" not in positions  # fully closed position is omitted from open positions
    assert positions["BNB"]["quantity"] == pytest.approx(0.001)
    assert positions["BNB"]["cost_basis"] == pytest.approx(120)
    overview = client.get(f"{BASE}", params={"display_currency": "USD"}).json()
    assert overview["summary"]["realized_pnl"] == pytest.approx(20)


def test_small_asset_unknown_value_removes_proportional_wac_and_nulls_pnl_and_bnb_cost(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    seed_opening(client, factory, account["id"], "SRC", "10", "100")
    content = make_csv(
        [
            [
                "2024-04-02 00:42:02",
                "Spot",
                "Small Assets Exchange BNB",
                "SRC",
                "-4",
                "SRC to BNB",
            ],
            [
                "2024-04-02 00:42:02",
                "Spot",
                "Small Assets Exchange BNB",
                "BNB",
                "0.002",
                "SRC to BNB",
            ],
        ]
    )
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
    assert event["valuation_status"] == "unknown"
    assert body["binance"]["summary"]["small_asset_unknown_value"] == 1
    payload = base_payload(body, account["id"])
    response = commit_csv(client, content, payload)
    assert response.status_code == 200, response.text
    with factory() as session:
        tx = session.scalar(
            select(PortfolioTransaction).where(
                PortfolioTransaction.transaction_type == "SMALL_ASSET_EXCHANGE"
            )
        )
        assert tx is not None
        assert tx.total_value is None
        assert tx.valuation_method is None
        audits = session.scalars(select(ImportSourceRow)).all()
        assert len(audits) == 2
        assert {audit.transaction_id for audit in audits} == {tx.id}
        assert (
            session.scalar(
                select(func.count())
                .select_from(PortfolioTransaction)
                .where(PortfolioTransaction.transaction_type == "OPENING_BALANCE")
            )
            == 1
        )
    positions = overview_positions(client)
    assert positions["SRC"]["quantity"] == pytest.approx(6)
    assert positions["SRC"]["cost_basis"] == pytest.approx(60)
    assert positions["SRC"]["realized_pnl"] is None
    assert positions["BNB"]["quantity"] == pytest.approx(0.002)
    assert positions["BNB"]["cost_basis"] is None
    assert positions["BNB"]["avg_cost"] is None
    assert "unknown_cost_basis" in positions["BNB"]["warnings"]


def test_small_asset_verified_stored_price_auto_values_exchange(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    seed_opening(client, factory, account["id"], "SRC", "10", "100")
    src_id = ensure_crypto_instrument(factory, "SRC")
    insert_daily_bar(factory, src_id, date(2024, 4, 2), 15)
    content = make_csv(
        [
            [
                "2024-04-02 00:42:02",
                "Spot",
                "Small Assets Exchange BNB",
                "SRC",
                "-4",
                "SRC to BNB",
            ],
            [
                "2024-04-02 00:42:02",
                "Spot",
                "Small Assets Exchange BNB",
                "BNB",
                "0.002",
                "SRC to BNB",
            ],
        ]
    )
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
    assert event["valuation_status"] == "verified_price"
    assert event["total_value"] == "60"
    payload = base_payload(body, account["id"])
    response = commit_csv(client, content, payload)
    assert response.status_code == 200, response.text
    with factory() as session:
        tx = session.scalar(
            select(PortfolioTransaction).where(
                PortfolioTransaction.transaction_type == "SMALL_ASSET_EXCHANGE"
            )
        )
        assert tx is not None
        assert tx.total_value == Decimal("60")
        assert tx.valuation_method == "verified_price"
    positions = overview_positions(client)
    assert positions["SRC"]["quantity"] == pytest.approx(6)
    assert positions["SRC"]["cost_basis"] == pytest.approx(60)
    assert positions["SRC"]["realized_pnl"] == pytest.approx(20)
    assert positions["BNB"]["cost_basis"] == pytest.approx(60)


def test_small_asset_pairing_ambiguity_not_automatically_swapped(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    _account = make_account(client)
    content = make_csv(
        [
            [
                "2024-04-02 00:42:02",
                "Spot",
                "Small Assets Exchange BNB",
                "SRC",
                "-4",
                "OTHER to BNB",
            ],
            [
                "2024-04-02 00:42:02",
                "Spot",
                "Small Assets Exchange BNB",
                "BNB",
                "0.002",
                "OTHER to BNB",
            ],
        ]
    )
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
    assert event["kind"] == "SMALL_ASSET_EXCHANGE"
    assert event["status"] == "needs_user_decision"
    assert "small_asset_pairing_ambiguous" in event["decision_codes"]
    assert body["binance"]["summary"]["swap_events"] == 0


# ---------------------------------------------------------------------------
# Overlap
# ---------------------------------------------------------------------------


def test_same_file_reimport_blocked_and_exact_overlap_audited(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = make_csv(
        [["2023-06-22 04:43:22", "Spot", "Staking Rewards", "AVAX", "2", ""]]
    )
    body = get_preview(client, content)
    payload = base_payload(body, account["id"])
    payload["valuations"] = [
        {"coin": "AVAX", "date": "2023-06-22", "price": 5, "valuation_method": "manual_value"}
    ]
    first = commit_csv(client, content, payload)
    assert first.status_code == 200, first.text
    first_batch_id = first.json()["batch_id"]

    # Same file hash is blocked even with a fresh preview/plan hash.
    body2 = get_preview(client, content)
    assert body2["binance"]["overlap"]["same_file_imported"] is True
    payload2 = base_payload(body2, account["id"])
    payload2["valuations"] = payload["valuations"]
    blocked = commit_csv(client, content, payload2)
    assert blocked.status_code == 422
    assert "daha önce" in blocked.json()["detail"].lower()
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(ImportBatch)) == 1
        assert session.scalar(select(func.count()).select_from(PortfolioTransaction)) == 1
        assert session.scalar(select(func.count()).select_from(ImportSourceRow)) == 1
        assert session.get(ImportBatch, first_batch_id) is not None

    # Different file with same source row + a new row: old audited already_imported.
    different = make_csv(
        [
            ["2023-06-22 04:43:22", "Spot", "Staking Rewards", "AVAX", "2", ""],
            ["2023-06-23 04:43:22", "Spot", "Staking Rewards", "AVAX", "3", ""],
        ]
    )
    body3 = get_preview(client, different)
    assert body3["binance"]["overlap"]["exact_overlap_rows"] == 1
    assert body3["binance"]["overlap"]["same_file_imported"] is False
    events = body3["binance"]["events"]
    assert any(event.get("overlap_status") == "already_imported" for event in events)
    payload3 = base_payload(body3, account["id"])
    payload3["valuations"] = [
        {"coin": "AVAX", "date": "2023-06-23", "price": 6, "valuation_method": "manual_value"}
    ]
    second = commit_csv(client, different, payload3)
    assert second.status_code == 200, second.text
    assert second.json()["created_count"] == 1
    assert second.json()["already_imported_count"] == 1
    with factory() as session:
        audits = session.scalars(
            select(ImportSourceRow).where(ImportSourceRow.batch_id == second.json()["batch_id"])
        ).all()
        by_index = {audit.source_index: audit for audit in audits}
        assert by_index[1].action == "already_imported"
        assert by_index[2].action == "imported"
        assert session.scalar(select(func.count()).select_from(PortfolioTransaction)) == 2


def test_legitimate_repeated_rows_preserved_by_occurrence_ordinal(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = make_csv(
        [
            ["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "1", ""],
            ["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "1", ""],
        ]
    )
    body = get_preview(client, content)
    assert body["binance"]["summary"]["event_count"] == 2
    payload = base_payload(body, account["id"])
    payload["valuations"] = [
        {"coin": "USDT", "date": "2024-01-01", "price": 1, "valuation_method": "manual_value"}
    ]
    response = commit_csv(client, content, payload)
    assert response.status_code == 200, response.text
    assert response.json()["created_count"] == 2
    with factory() as session:
        txs = session.scalars(select(PortfolioTransaction)).all()
        assert len(txs) == 2
        assert {tx.transaction_type for tx in txs} == {"REWARD"}
        assert {tx.total_value for tx in txs} == {Decimal("1")}

    repeated_once_more = make_csv(
        [
            ["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "1", ""],
            ["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "1", ""],
            ["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "1", ""],
        ]
    )
    body2 = get_preview(client, repeated_once_more)
    assert body2["binance"]["overlap"]["exact_overlap_rows"] == 2
    payload2 = base_payload(body2, account["id"])
    payload2["valuations"] = [
        {"coin": "USDT", "date": "2024-01-01", "price": 1, "valuation_method": "manual_value"}
    ]
    second = commit_csv(client, repeated_once_more, payload2)
    assert second.status_code == 200, second.text
    assert second.json()["created_count"] == 1
    assert second.json()["already_imported_count"] == 2
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PortfolioTransaction)) == 3


def test_partial_event_overlap_blocks_until_explicit_skip_decision(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    seed_opening(client, factory, account["id"], "USDT", "1000", "1000")
    first_rows = [
        ["2026-10-29 23:47:16", "Spot", "Transaction Spend", "USDT", "-10", ""],
        ["2026-10-29 23:47:16", "Spot", "Transaction Buy", "BTC", "0.0002", ""],
    ]
    content1 = make_csv(first_rows)
    body1 = get_preview(client, content1)
    first = commit_csv(client, content1, base_payload(body1, account["id"]))
    assert first.status_code == 200, first.text

    second_rows = [
        *first_rows,
        ["2026-10-29 23:47:16", "Spot", "Transaction Fee", "BNB", "-0.0001", ""],
    ]
    content2 = make_csv(second_rows)
    body2 = get_preview(client, content2)
    events = body2["binance"]["events"]
    assert len(events) == 1
    assert events[0]["overlap_status"] == "partial"
    assert "event_overlap_decision_required" in events[0]["decision_codes"]
    assert body2["binance"]["overlap"]["partial_overlap_events"] == 1

    blocked = commit_csv(client, content2, base_payload(body2, account["id"]))
    assert blocked.status_code == 422
    assert "karar" in blocked.json()["detail"].lower()
    payload2 = base_payload(body2, account["id"])
    payload2["event_decisions"] = [
        {
            "event_group_id": events[0]["event_group_id"],
            "decision_code": "event_overlap_decision_required",
            "action": "skip",
        }
    ]
    skipped = commit_csv(client, content2, payload2)
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["created_count"] == 0
    with factory() as session:
        imported = session.scalars(
            select(PortfolioTransaction).where(PortfolioTransaction.transaction_type == "BUY")
        ).all()
        assert len(imported) == 1
        audits = session.scalars(
            select(ImportSourceRow).where(ImportSourceRow.batch_id == skipped.json()["batch_id"])
        ).all()
        by_index = {audit.source_index: audit for audit in audits}
        assert by_index[1].action == "already_imported"
        assert by_index[2].action == "already_imported"
        assert by_index[3].action == "skipped"


# ---------------------------------------------------------------------------
# Token migration, thirdparty, Dual Savings, Convert
# ---------------------------------------------------------------------------


def test_token_migration_requires_confirmation_and_carries_cost(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    seed_opening(client, factory, account["id"], "OLD", "1", "100")
    content = make_csv(
        [
            ["2025-09-30 15:11:11", "Spot", "Asset Recovery", "OLD", "-1", ""],
            ["2025-10-01 05:22:02", "Spot", "Token Swap - Distribution", "NEW", "2", ""],
        ]
    )
    body = get_preview(client, content)
    event = next(e for e in body["binance"]["events"] if e["kind"] == "TOKEN_MIGRATION")
    assert event["status"] == "needs_user_decision"
    blocked = commit_csv(client, content, base_payload(body, account["id"]))
    assert blocked.status_code == 422

    payload = base_payload(body, account["id"])
    payload["event_decisions"] = [
        {
            "event_group_id": event["event_group_id"],
            "decision_code": "token_migration_confirmation_required",
            "action": "confirm",
        }
    ]
    response = commit_csv(client, content, payload)
    assert response.status_code == 200, response.text
    assert response.json()["by_type"] == {"TOKEN_MIGRATION_OUT": 1, "TOKEN_MIGRATION_IN": 1}
    with factory() as session:
        txs = session.scalars(
            select(PortfolioTransaction)
            .where(
                PortfolioTransaction.transaction_type.in_(
                    ["TOKEN_MIGRATION_OUT", "TOKEN_MIGRATION_IN"]
                )
            )
            .order_by(PortfolioTransaction.executed_at)
        ).all()
        assert [tx.transaction_type for tx in txs] == [
            "TOKEN_MIGRATION_OUT",
            "TOKEN_MIGRATION_IN",
        ]
        assert txs[0].transfer_group_id is not None
        assert txs[0].transfer_group_id == txs[1].transfer_group_id
        assert txs[0].fee == 0 and txs[1].fee == 0
        assert txs[0].unit_price == 1 and txs[1].unit_price == 1
    positions = overview_positions(client)
    assert "OLD" not in positions
    assert positions["NEW"]["quantity"] == pytest.approx(2)
    assert positions["NEW"]["cost_basis"] == pytest.approx(100)


def test_thirdparty_transfer_incoming_unknown_cost_and_no_auto_ibkr_match(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = make_csv(
        [
            [
                "2026-09-22 12:06:15",
                "Spot",
                "Thirdparty Wallet Transfer",
                "BTC",
                "0.00265529",
                f"Ref - {SECRET_REF}",
            ]
        ]
    )
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
    assert event["kind"] == "ASSET_TRANSFER"
    assert event["decision_codes"] == ["transfer_counterparty_decision_required"]
    blocked = commit_csv(client, content, base_payload(body, account["id"]))
    assert blocked.status_code == 422
    payload = base_payload(body, account["id"])
    payload["event_decisions"] = [
        {
            "event_group_id": event["event_group_id"],
            "decision_code": "transfer_counterparty_decision_required",
            "action": "confirm",
        }
    ]
    response = commit_csv(client, content, payload)
    assert response.status_code == 200, response.text
    assert response.json()["by_type"] == {"EXTERNAL_TRANSFER_IN": 1}
    with factory() as session:
        tx = session.scalar(select(PortfolioTransaction))
        assert tx is not None
        assert tx.transaction_type == "EXTERNAL_TRANSFER_IN"
        assert tx.total_value is None
        assert tx.valuation_method is None
        audit = session.scalar(select(ImportSourceRow))
        assert audit is not None
        assert audit.action == "imported"
        assert SECRET_REF not in json.dumps(audit.remark_masked or "")
        assert audit.remark_masked != f"Ref - {SECRET_REF}"
        all_rows = session.execute(text("SELECT * FROM import_source_rows")).mappings().all()
        serialized = json.dumps([dict(row) for row in all_rows], default=str)
        assert SECRET_REF not in serialized
        assert SECRET_USER not in serialized
    positions = overview_positions(client)
    assert positions["BTC"]["quantity"] == pytest.approx(0.00265529)
    assert positions["BTC"]["cost_basis"] is None
    assert positions["BTC"]["avg_cost"] is None


def test_dual_savings_never_auto_reward_and_requires_decision(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = make_csv(
        [["2023-03-31 12:42:09", "Spot", "Dual Savings Settlement", "BNB", "0.0000057", ""]]
    )
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
    assert event["kind"] == "UNCERTAIN_REWARD"
    assert body["binance"]["classification_counts"].get("REWARD", 0) == 0
    assert body["binance"]["classification_counts"]["UNCERTAIN_REWARD"] == 1
    blocked = commit_csv(client, content, base_payload(body, account["id"]))
    assert blocked.status_code == 422
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PortfolioTransaction)) == 0

    skip_payload = base_payload(body, account["id"])
    skip_payload["event_decisions"] = [
        {
            "event_group_id": event["event_group_id"],
            "decision_code": "dual_savings_confirmation_required",
            "action": "skip",
        }
    ]
    skipped = commit_csv(client, content, skip_payload)
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["created_count"] == 0


def test_dual_savings_explicit_reward_requires_valuation(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = make_csv(
        [["2023-03-31 12:42:09", "Spot", "Dual Savings Settlement", "BNB", "0.0000057", ""]]
    )
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
    reward_payload = base_payload(body, account["id"])
    reward_payload["event_decisions"] = [
        {
            "event_group_id": event["event_group_id"],
            "decision_code": "dual_savings_confirmation_required",
            "action": "classify_reward",
        }
    ]
    missing_value = commit_csv(client, content, reward_payload)
    assert missing_value.status_code == 422
    reward_payload["valuations"] = [
        {"source_index": 1, "total_value": 2, "valuation_method": "manual_value"}
    ]
    response = commit_csv(client, content, reward_payload)
    assert response.status_code == 200, response.text
    assert response.json()["by_type"] == {"REWARD": 1}
    with factory() as session:
        tx = session.scalar(
            select(PortfolioTransaction).where(PortfolioTransaction.transaction_type == "REWARD")
        )
        assert tx is not None
        assert tx.total_value == Decimal("2")


def test_convert_busd_fdusd_requires_explicit_valuation_not_one_to_one(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    seed_opening(client, factory, account["id"], "BUSD", "0.88150161", "0.88150161")
    content = make_csv(
        [
            ["2024-01-04 15:24:13", "Spot", "Binance Convert", "BUSD", "-0.88150161", ""],
            ["2024-01-04 15:24:13", "Spot", "Binance Convert", "FDUSD", "0.88150161", ""],
        ]
    )
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
    assert event["kind"] == "SWAP"
    assert event["decision_codes"] == ["convert_valuation_not_1to1"]
    blocked = commit_csv(client, content, base_payload(body, account["id"]))
    assert blocked.status_code == 422
    payload = base_payload(body, account["id"])
    payload["event_decisions"] = [
        {
            "event_group_id": event["event_group_id"],
            "decision_code": "convert_valuation_not_1to1",
            "action": "classify_swap",
            "valuation": 0.90,
            "valuation_method": "manual_value",
        }
    ]
    response = commit_csv(client, content, payload)
    assert response.status_code == 200, response.text
    with factory() as session:
        tx = session.scalar(
            select(PortfolioTransaction).where(PortfolioTransaction.transaction_type == "SWAP")
        )
        assert tx is not None
        assert tx.transaction_type == "SWAP"
        assert tx.total_value is None
        expected_price = (Decimal("0.90") / Decimal("0.88150161")).quantize(
            Decimal("0.00000001")
        )
        assert tx.unit_price == expected_price
        assert tx.unit_price != 1
    positions = overview_positions(client)
    assert "BUSD" not in positions
    assert positions["FDUSD"]["quantity"] == pytest.approx(0.88150161)
    assert positions["FDUSD"]["cost_basis"] == pytest.approx(0.90)


def test_multi_leg_convert_requires_pairing_and_supports_skip(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = make_csv(
        [
            ["2026-09-22 13:03:20", "Spot", "Binance Convert", "USDT", "10", ""],
            ["2026-09-22 13:03:20", "Spot", "Binance Convert", "USDT", "20", ""],
            ["2026-09-22 13:03:21", "Spot", "Binance Convert", "COINA", "-1", ""],
            ["2026-09-22 13:03:21", "Spot", "Binance Convert", "COINB", "-2", ""],
        ]
    )
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
    assert event["decision_codes"] == ["convert_pairing_ambiguous"]
    blocked = commit_csv(client, content, base_payload(body, account["id"]))
    assert blocked.status_code == 422
    payload = base_payload(body, account["id"])
    payload["event_decisions"] = [
        {
            "event_group_id": event["event_group_id"],
            "decision_code": "convert_pairing_ambiguous",
            "action": "skip",
        }
    ]
    response = commit_csv(client, content, payload)
    assert response.status_code == 200, response.text
    assert response.json()["created_count"] == 0


# ---------------------------------------------------------------------------
# Trades / fees / atomicity
# ---------------------------------------------------------------------------


def test_trade_fee_in_third_asset_uses_fee_asset_fields(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    seed_opening(client, factory, account["id"], "USDT", "1000", "1000")
    seed_opening(client, factory, account["id"], "BNB", "1", "300")
    content = make_csv(
        [
            ["2023-01-01 10:00:00", "Spot", "Transaction Buy", "BTC", "0.01", ""],
            ["2023-01-01 10:00:00", "Spot", "Transaction Spend", "USDT", "-100", ""],
            ["2023-01-01 10:00:00", "Spot", "Transaction Fee", "BNB", "-0.001", ""],
        ]
    )
    body = get_preview(client, content)
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    assert response.json()["by_type"] == {"BUY": 1}
    with factory() as session:
        tx = session.scalar(
            select(PortfolioTransaction).where(PortfolioTransaction.transaction_type == "BUY")
        )
        assert tx is not None
        assert tx.transaction_type == "BUY"
        assert tx.fee == 0
        assert tx.fee_instrument_id is not None
        assert tx.fee_quantity == Decimal("0.001")
        audits = session.scalars(select(ImportSourceRow)).all()
        assert len(audits) == 3
        assert {audit.action for audit in audits} == {"imported"}
        assert len({audit.transaction_id for audit in audits}) == 1
    positions = overview_positions(client)
    assert positions["BTC"]["quantity"] == pytest.approx(0.01)
    assert positions["BTC"]["cost_basis"] == pytest.approx(100.3)
    assert positions["BNB"]["quantity"] == pytest.approx(0.999)
    assert positions["BNB"]["cost_basis"] == pytest.approx(299.7)


def test_atomic_rollback_leaves_no_instrument_batch_or_audit(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = make_csv(
        [
            [
                "2024-04-02 00:42:02",
                "Spot",
                "Small Assets Exchange BNB",
                "MISSING",
                "-1",
                "MISSING to BNB",
            ],
            [
                "2024-04-02 00:42:02",
                "Spot",
                "Small Assets Exchange BNB",
                "BNB",
                "0.01",
                "MISSING to BNB",
            ],
        ]
    )
    body = get_preview(client, content)
    with factory() as session:
        before_inst = session.scalar(select(func.count()).select_from(Instrument))
        before_batches = session.scalar(select(func.count()).select_from(ImportBatch))
        before_audit = session.scalar(select(func.count()).select_from(ImportSourceRow))
        before_tx = session.scalar(select(func.count()).select_from(PortfolioTransaction))
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 422
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(Instrument)) == before_inst
        assert session.scalar(select(func.count()).select_from(ImportBatch)) == before_batches
        assert session.scalar(select(func.count()).select_from(ImportSourceRow)) == before_audit
        assert (
            session.scalar(select(func.count()).select_from(PortfolioTransaction)) == before_tx
        )
        missing_instruments = session.scalar(
            select(func.count()).select_from(Instrument).where(Instrument.symbol == "MISSING")
        )
        assert missing_instruments == 0


def test_plan_hash_change_between_preview_and_commit_rejected(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = make_csv(
        [["2023-06-22 04:43:22", "Spot", "Staking Rewards", "ZTEST", "2", ""]]
    )
    body = get_preview(client, content)
    # Insert a stored verified price after preview; plan hash must change on commit.
    instrument_id = ensure_crypto_instrument(factory, "ZTEST")
    insert_daily_bar(factory, instrument_id, date(2023, 6, 22), 99)
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 422
    assert "plan" in response.json()["detail"].lower()
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PortfolioTransaction)) == 0
        assert session.scalar(select(func.count()).select_from(ImportBatch)) == 0
