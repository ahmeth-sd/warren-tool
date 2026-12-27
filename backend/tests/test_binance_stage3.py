"""M10 Stage 3 Binance atomic import: Small Asset, rewards, overlap, audit, rollback."""

from __future__ import annotations

import csv
import io
import json
import os
from collections.abc import Generator
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.time import utc_now_naive
from app.db.models import (
    ImportBatch,
    ImportCandidateMatch,
    ImportSourceRow,
    Instrument,
    OHLCVBar,
    PortfolioAccount,
    PortfolioTransaction,
)
from app.main import create_app
from app.services import import_audit
from app.services.portfolio import PortfolioValidationError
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


def test_reward_missing_valuation_becomes_pending_audit_without_invented_value(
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
    assert body["binance"]["commit_blocked_reasons"] == []
    assert body["binance"]["auto_pending_summary"]["by_status"] == {
        "PENDING_REWARD_VALUATION": 2
    }

    payload = base_payload(body, account["id"])
    response = commit_csv(client, content, payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 0
    assert result["by_type"] == {}
    assert result["pending_count"] == 2
    assert result["candidate_matches_count"] == 2
    assert result["batch_status"] == "partial"
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PortfolioTransaction)) == 0
        assert session.scalar(select(func.count()).select_from(Instrument)) == 0
        audits = session.scalars(select(ImportSourceRow)).all()
        assert len(audits) == 2
        assert {row.action for row in audits} == {"pending"}
        assert {row.status for row in audits} == {"PENDING_REWARD_VALUATION"}
        matches = session.scalars(select(ImportCandidateMatch)).all()
        assert len(matches) == 2
        assert {match.status for match in matches} == {"PENDING_REWARD_VALUATION"}
        assert {match.kind for match in matches} == {"REWARD"}


def test_reward_explicit_zero_cost_and_manual_value_still_supported(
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
    payload = base_payload(body, account["id"])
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
    account = make_account(client)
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
    assert event["status"] == "pending_review"
    assert event["auto_action"] == "pending"
    assert event["pending_status"] == "PENDING_SMALL_ASSET_PAIRING"
    assert "small_asset_pairing_ambiguous" in event["decision_codes"]
    assert body["binance"]["summary"]["swap_events"] == 0
    assert body["binance"]["commit_blocked_reasons"] == []
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 0
    assert result["pending_count"] == 2
    assert result["candidate_matches_count"] == 1
    with factory() as session:
        assert session.scalar(
            select(func.count()).select_from(PortfolioTransaction)
        ) == 0
        match = session.scalar(select(ImportCandidateMatch))
        assert match is not None
        assert match.kind == "SMALL_ASSET_EXCHANGE"
        assert match.status == "PENDING_SMALL_ASSET_PAIRING"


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


def test_partial_event_overlap_becomes_pending_audit_without_blocking(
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
    assert events[0]["auto_action"] == "pending"
    assert "event_overlap_decision_required" in events[0]["decision_codes"]
    assert body2["binance"]["overlap"]["partial_overlap_events"] == 1
    assert body2["binance"]["commit_blocked_reasons"] == []

    pending = commit_csv(client, content2, base_payload(body2, account["id"]))
    assert pending.status_code == 200, pending.text
    result = pending.json()
    assert result["created_count"] == 0
    assert result["pending_count"] == 1
    assert result["candidate_matches_count"] == 1
    assert result["batch_status"] == "partial"
    with factory() as session:
        imported = session.scalars(
            select(PortfolioTransaction).where(PortfolioTransaction.transaction_type == "BUY")
        ).all()
        assert len(imported) == 1
        audits = session.scalars(
            select(ImportSourceRow).where(ImportSourceRow.batch_id == result["batch_id"])
        ).all()
        by_index = {audit.source_index: audit for audit in audits}
        assert by_index[1].action == "already_imported"
        assert by_index[2].action == "already_imported"
        assert by_index[3].action == "pending"
        match = session.scalar(select(ImportCandidateMatch))
        assert match is not None and match.source_rows == [3]


def test_partial_event_overlap_explicit_skip_still_supported(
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


def test_token_migration_unverified_pairing_becomes_pending_audit(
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
    assert event["status"] == "pending_review"
    assert event["auto_action"] == "pending"
    assert event["pending_status"] == "PENDING_TOKEN_MIGRATION_VERIFICATION"
    assert body["binance"]["commit_blocked_reasons"] == []
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 0
    assert result["pending_count"] == 2
    assert result["candidate_matches_count"] == 1
    assert result["batch_status"] == "partial"
    with factory() as session:
        assert session.scalar(
            select(func.count())
            .select_from(PortfolioTransaction)
            .where(
                PortfolioTransaction.transaction_type.in_(
                    ["TOKEN_MIGRATION_OUT", "TOKEN_MIGRATION_IN"]
                )
            )
        ) == 0
        assert session.scalar(
            select(func.count()).select_from(Instrument).where(Instrument.symbol == "NEW")
        ) == 0
        audit = session.scalar(
            select(ImportSourceRow).where(ImportSourceRow.action == "pending")
        )
        assert audit is not None
        assert audit.status == "PENDING_TOKEN_MIGRATION_VERIFICATION"


def test_token_migration_explicit_confirm_still_carries_cost(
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


def _thirdparty_content() -> bytes:
    return make_csv(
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


def test_thirdparty_transfer_unverified_counterparty_becomes_pending_audit(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = _thirdparty_content()
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
    assert event["kind"] == "ASSET_TRANSFER"
    assert event["status"] == "pending_review"
    assert event["auto_action"] == "pending"
    assert event["pending_status"] == "PENDING_THIRDPARTY_TRANSFER_VERIFICATION"
    assert event["decision_codes"] == ["transfer_counterparty_decision_required"]
    assert body["binance"]["commit_blocked_reasons"] == []
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 0
    assert result["pending_count"] == 1
    assert result["candidate_matches_count"] == 1
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PortfolioTransaction)) == 0
        audit = session.scalar(select(ImportSourceRow))
        assert audit is not None
        assert audit.action == "pending"
        assert audit.status == "PENDING_THIRDPARTY_TRANSFER_VERIFICATION"
        all_rows = session.execute(text("SELECT * FROM import_source_rows")).mappings().all()
        serialized = json.dumps([dict(row) for row in all_rows], default=str)
        assert SECRET_REF not in serialized
        assert SECRET_USER not in serialized


def test_thirdparty_transfer_explicit_confirm_keeps_unknown_cost(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = _thirdparty_content()
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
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


def test_dual_savings_pending_unmatched_audit_without_ledger_reward(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = make_csv(
        [["2023-03-31 12:42:09", "Spot", "Dual Savings Settlement", "BNB", "0.0000057", ""]]
    )
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
    assert event["kind"] == "DUAL_INVESTMENT_PENDING"
    assert event["status"] == "UNRESOLVED_DECISION"
    assert event["pending_kind"] == "unmatched_dual_savings"
    assert body["binance"]["classification_counts"].get("REWARD", 0) == 0
    assert body["binance"]["classification_counts"]["DUAL_SAVINGS_PENDING"] == 1
    assert body["binance"]["summary"]["pending_rows"] == 1
    assert body["binance"]["commit_blocked_reasons"] == []
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 0
    assert result["by_type"] == {}
    assert result["pending_count"] == 1
    assert result["batch_status"] == "partial"
    with factory() as session:
        batch = session.scalar(select(ImportBatch))
        assert batch is not None
        assert batch.completed_at is not None
        assert session.scalar(select(func.count()).select_from(PortfolioTransaction)) == 0
        audit = session.scalar(select(ImportSourceRow))
        assert audit is not None
        assert audit.action == "pending"
        assert audit.status == "UNRESOLVED_DECISION"
        assert audit.transaction_id is None
        match = session.scalar(select(ImportCandidateMatch))
        assert match is not None
        assert match.kind == "unmatched_dual_savings"
        assert match.status == "UNRESOLVED_DECISION"


def _convert_busd_content() -> bytes:
    return make_csv(
        [
            ["2024-01-04 15:24:13", "Spot", "Binance Convert", "BUSD", "-0.88150161", ""],
            ["2024-01-04 15:24:13", "Spot", "Binance Convert", "FDUSD", "0.88150161", ""],
        ]
    )


def test_convert_busd_fdusd_without_verified_price_becomes_pending(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    seed_opening(client, factory, account["id"], "BUSD", "0.88150161", "0.88150161")
    content = _convert_busd_content()
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
    assert event["kind"] == "SWAP"
    assert event["status"] == "needs_valuation"
    assert event["auto_action"] == "pending"
    assert event["pending_status"] == "PENDING_CONVERT_VALUATION"
    assert event["decision_codes"] == ["convert_valuation_not_1to1"]
    assert body["binance"]["commit_blocked_reasons"] == []
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 0
    assert result["pending_count"] == 2
    assert result["candidate_matches_count"] == 1
    with factory() as session:
        assert session.scalar(
            select(func.count())
            .select_from(PortfolioTransaction)
            .where(PortfolioTransaction.transaction_type == "SWAP")
        ) == 0
        match = session.scalar(select(ImportCandidateMatch))
        assert match is not None
        assert match.kind == "SWAP"
        assert match.status == "PENDING_CONVERT_VALUATION"
    positions = overview_positions(client)
    assert positions["BUSD"]["quantity"] == pytest.approx(0.88150161)
    assert "FDUSD" not in positions


def test_convert_busd_fdusd_explicit_valuation_not_one_to_one(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    seed_opening(client, factory, account["id"], "BUSD", "0.88150161", "0.88150161")
    content = _convert_busd_content()
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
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


def _multi_leg_convert_content() -> bytes:
    return make_csv(
        [
            ["2026-09-22 13:03:20", "Spot", "Binance Convert", "USDT", "10", ""],
            ["2026-09-22 13:03:20", "Spot", "Binance Convert", "USDT", "20", ""],
            ["2026-09-22 13:03:21", "Spot", "Binance Convert", "COINA", "-1", ""],
            ["2026-09-22 13:03:21", "Spot", "Binance Convert", "COINB", "-2", ""],
        ]
    )


def test_multi_leg_convert_without_certain_pairing_becomes_pending(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = _multi_leg_convert_content()
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
    assert event["status"] == "pending_review"
    assert event["auto_action"] == "pending"
    assert event["pending_status"] == "PENDING_CONVERT_PAIRING"
    assert event["decision_codes"] == ["convert_pairing_ambiguous"]
    assert body["binance"]["commit_blocked_reasons"] == []
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 0
    assert result["pending_count"] == 4
    assert result["candidate_matches_count"] == 1
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PortfolioTransaction)) == 0
        match = session.scalar(select(ImportCandidateMatch))
        assert match is not None
        assert match.status == "PENDING_CONVERT_PAIRING"


def test_multi_leg_convert_explicit_skip_still_supported(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = _multi_leg_convert_content()
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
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
    other_account = make_account(client, name="Other USD", currency="USD")
    seed_opening(client, factory, other_account["id"], "MISSING", "1", "1")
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
    assert body["binance"]["events"][0]["auto_action"] == "import"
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
        bnb_instruments = session.scalar(
            select(func.count()).select_from(Instrument).where(Instrument.symbol == "BNB")
        )
        assert bnb_instruments == 0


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


# ---------------------------------------------------------------------------
# M10 Stage 3.2 pending DI / Dual Savings audit + partial import
# ---------------------------------------------------------------------------


def _bnb_candidate_rows() -> list[list[str]]:
    return [
        [
            "2023-01-20 12:33:22",
            "Earn",
            "Dual Investment - Subscription",
            "BNB",
            "0.001",
            "Dual",
        ],
        [
            "2023-03-31 12:14:29",
            "Earn",
            "Dual Investment - Settlement",
            "BNB",
            "-0.0010057",
            "Dual",
        ],
        ["2023-03-31 12:42:09", "Spot", "Dual Savings Settlement", "BNB", "0.0000057", ""],
    ]


def test_pending_candidate_cycle_audited_without_ledger_and_verified_rows_import(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = make_csv(
        [
            *_bnb_candidate_rows(),
            ["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "1", ""],
        ]
    )
    body = get_preview(client, content)
    b = body["binance"]
    assert b["summary"]["pending_rows"] == 3
    assert b["summary"]["candidate_pending_events"] == 1
    assert b["summary"]["unresolved_pending_events"] == 0
    pending_event = next(e for e in b["events"] if e["kind"] == "DUAL_INVESTMENT_PENDING")
    assert pending_event["status"] == "CANDIDATE_PENDING_MODEL_AND_MAPPING_DECISION"
    assert pending_event["pending_kind"] == "candidate_cycle"
    assert pending_event["principal_quantity"] == "0.001"
    assert pending_event["settlement_quantity"] == "0.0010057"
    assert pending_event["yield_quantity"] == "0.0000057"
    assert pending_event["raw_signed_net"] == "0"
    assert pending_event["decision_codes"] == []
    assert pending_event["warnings"]
    assert not any(
        row["status"] == "CANDIDATE_PENDING_MODEL_AND_MAPPING_DECISION"
        and row["ledger_effect"] != "PENDING_REVIEW"
        for row in body["rows"]
    )
    # Reward valuation remains independent: without a valuation the reward
    # becomes pending audit, while explicit valuation imports it with DI pending.
    assert b["commit_blocked_reasons"] == []
    by_status = b["auto_pending_summary"]["by_status"]
    assert by_status["PENDING_REWARD_VALUATION"] == 1
    assert by_status["CANDIDATE_PENDING_MODEL_AND_MAPPING_DECISION"] == 1

    payload = base_payload(body, account["id"])
    payload["valuations"] = [
        {"source_index": 4, "total_value": 1, "valuation_method": "manual_value"}
    ]
    response = commit_csv(client, content, payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 1
    assert result["by_type"] == {"REWARD": 1}
    assert result["pending_count"] == 3
    assert result["pending_source_rows"] == 3
    assert result["candidate_matches_count"] == 1
    assert result["batch_status"] == "partial"
    assert result["audit_row_count"] == 4
    with factory() as session:
        txs = session.scalars(select(PortfolioTransaction)).all()
        assert len(txs) == 1
        assert txs[0].transaction_type == "REWARD"
        assert txs[0].instrument_id is not None
        audits = session.scalars(
            select(ImportSourceRow).order_by(ImportSourceRow.source_index)
        ).all()
        assert len(audits) == 4
        pending_audits = [row for row in audits if row.action == "pending"]
        assert len(pending_audits) == 3
        assert {row.status for row in pending_audits} == {
            "CANDIDATE_PENDING_MODEL_AND_MAPPING_DECISION"
        }
        assert all(row.transaction_id is None for row in pending_audits)
        assert [row.source_account for row in pending_audits] == ["Earn", "Earn", "Spot"]
        assert [row.operation for row in pending_audits] == [
            "Dual Investment - Subscription",
            "Dual Investment - Settlement",
            "Dual Savings Settlement",
        ]
        reward_audit = next(row for row in audits if row.action == "imported")
        assert reward_audit.transaction_id == txs[0].id
        match = session.scalar(select(ImportCandidateMatch))
        assert match is not None
        assert match.kind == "candidate_cycle"
        assert match.status == "CANDIDATE_PENDING_MODEL_AND_MAPPING_DECISION"
        assert match.coin == "BNB"
        assert match.principal_quantity == "0.001"
        assert match.settlement_quantity == "0.0010057"
        assert match.yield_quantity == "0.0000057"
        assert match.source_rows == [1, 2, 3]
        assert match.details["raw_signed_net"] == "0"
        batch = session.scalar(select(ImportBatch))
        assert batch is not None
        assert batch.status == "partial"
        assert batch.pending_count == 3
        assert batch.created_count == 1
        # No principal/yield/opening transactions or DI/DS instruments created.
        assert session.scalar(
            select(func.count()).select_from(Instrument).where(Instrument.symbol == "BNB")
        ) == 0
    # Same partial file is blocked on re-import; no duplicate ledger rows.
    body2 = get_preview(client, content)
    assert body2["binance"]["overlap"]["same_file_imported"] is True
    reimport = commit_csv(client, content, base_payload(body2, account["id"]))
    assert reimport.status_code == 422
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PortfolioTransaction)) == 1
        assert session.scalar(select(func.count()).select_from(ImportBatch)) == 1
        assert session.scalar(select(func.count()).select_from(ImportCandidateMatch)) == 1


def test_unresolved_pending_groups_keep_statuses_and_create_no_ledger(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = make_csv(
        [
            # BNB anomaly (settlement == DS != P + Y)
            [
                "2023-07-07 12:02:12",
                "Earn",
                "Dual Investment - Subscription",
                "BNB",
                "0.001",
                "Dual",
            ],
            [
                "2023-07-18 12:11:55",
                "Earn",
                "Dual Investment - Settlement",
                "BNB",
                "-0.00081697",
                "Dual",
            ],
            ["2023-07-18 12:41:35", "Spot", "Dual Savings Settlement", "BNB", "0.00081697", ""],
            # BUSD unmatched settlement + DS
            [
                "2023-07-11 11:41:30",
                "Earn",
                "Dual Investment - Settlement",
                "BUSD",
                "-0.2452205",
                "Dual",
            ],
            ["2023-07-11 12:12:06", "Spot", "Dual Savings Settlement", "BUSD", "0.0452205", ""],
            # BUSD open subscription
            [
                "2023-07-14 11:58:18",
                "Earn",
                "Dual Investment - Subscription",
                "BUSD",
                "0.2",
                "Dual",
            ],
        ]
    )
    body = get_preview(client, content)
    b = body["binance"]
    assert b["summary"]["pending_rows"] == 6
    assert b["summary"]["candidate_pending_events"] == 0
    assert b["summary"]["unresolved_pending_events"] == 3
    assert b["summary"]["unsupported"] == 0
    assert b["commit_blocked_reasons"] == []
    pending_events = [e for e in b["events"] if e["kind"] == "DUAL_INVESTMENT_PENDING"]
    assert len(pending_events) == 3
    assert {e["status"] for e in pending_events} == {"UNRESOLVED_DECISION"}
    assert {e["pending_kind"] for e in pending_events} == {
        "anomaly",
        "unmatched_settlement",
        "open_subscription",
    }
    assert {item["pending_status"] for item in b["pending_items"]} == {"UNRESOLVED_DECISION"}
    assert len(b["pending_items"]) == 3
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 0
    assert result["by_type"] == {}
    assert result["pending_count"] == 6
    assert result["candidate_matches_count"] == 3
    assert result["batch_status"] == "partial"
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PortfolioTransaction)) == 0
        assert session.scalar(select(func.count()).select_from(Instrument)) == 0
        audits = session.scalars(select(ImportSourceRow)).all()
        assert len(audits) == 6
        assert {row.action for row in audits} == {"pending"}
        assert {row.status for row in audits} == {"UNRESOLVED_DECISION"}
        matches = session.scalars(select(ImportCandidateMatch)).all()
        assert len(matches) == 3
        assert {match.kind for match in matches} == {
            "anomaly",
            "unmatched_settlement",
            "open_subscription",
        }
        assert {match.status for match in matches} == {"UNRESOLVED_DECISION"}


def test_pending_audit_commit_rolls_back_atomically_with_ledger_failure(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    other_account = make_account(client, name="Other USD", currency="USD")
    seed_opening(client, factory, other_account["id"], "MISSING", "1", "1")
    content = make_csv(
        [
            *_bnb_candidate_rows(),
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
    assert body["binance"]["summary"]["pending_rows"] == 3
    small_asset_event = next(
        e for e in body["binance"]["events"] if e["kind"] == "SMALL_ASSET_EXCHANGE"
    )
    assert small_asset_event["auto_action"] == "import"
    with factory() as session:
        before_batches = session.scalar(select(func.count()).select_from(ImportBatch))
        before_audit = session.scalar(select(func.count()).select_from(ImportSourceRow))
        before_matches = session.scalar(select(func.count()).select_from(ImportCandidateMatch))
        before_tx = session.scalar(select(func.count()).select_from(PortfolioTransaction))
        before_inst = session.scalar(select(func.count()).select_from(Instrument))
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 422
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(ImportBatch)) == before_batches
        assert session.scalar(select(func.count()).select_from(ImportSourceRow)) == before_audit
        assert (
            session.scalar(select(func.count()).select_from(ImportCandidateMatch))
            == before_matches
        )
        assert (
            session.scalar(select(func.count()).select_from(PortfolioTransaction)) == before_tx
        )
        assert session.scalar(select(func.count()).select_from(Instrument)) == before_inst
        assert session.scalar(
            select(func.count()).select_from(PortfolioTransaction).where(
                PortfolioTransaction.transaction_type == "OPENING_BALANCE"
            )
        ) == 1


def test_pending_exact_overlap_prevents_duplicate_pending_audit_and_candidate(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    first_content = make_csv(_bnb_candidate_rows())
    body1 = get_preview(client, first_content)
    first = commit_csv(client, first_content, base_payload(body1, account["id"]))
    assert first.status_code == 200, first.text
    assert first.json()["pending_count"] == 3
    assert first.json()["candidate_matches_count"] == 1
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(ImportCandidateMatch)) == 1

    # Different file hash, same DI/Dual Savings rows (plus an unrelated internal row).
    second_content = make_csv(
        [
            *_bnb_candidate_rows(),
            [
                "2023-02-01 00:00:00",
                "Spot",
                "Simple Earn Flexible Subscription",
                "USDT",
                "-1",
                "Binance Earn",
            ],
        ]
    )
    body2 = get_preview(client, second_content)
    pending_event = next(
        event
        for event in body2["binance"]["events"]
        if event["kind"] == "DUAL_INVESTMENT_PENDING"
    )
    assert pending_event["overlap_status"] == "already_pending"
    assert body2["binance"]["pending_summary"]["already_pending_events"] == 1
    assert body2["binance"]["pending_summary"]["new_pending_events"] == 0
    assert body2["binance"]["pending_items"] == []
    repeat_pending = body2["binance"]["pending_summary"]
    repeat_summary = body2["binance"]["summary"]
    assert repeat_summary["pending_rows"] == 0
    assert repeat_pending["di_ds_pending_rows"] == 3
    assert repeat_pending["di_ds_candidate_events"] == 1
    assert repeat_pending["new_pending_source_rows"] == 0
    assert repeat_pending["partial_new_pending_source_rows"] == 0
    assert repeat_pending["already_pending_source_rows"] == 3
    assert repeat_pending["total_pending_source_rows"] == 3
    assert repeat_pending["new_pending_event_count"] == 0
    assert repeat_pending["already_pending_event_count"] == 1
    assert repeat_pending["total_pending_events"] == 1
    second = commit_csv(client, second_content, base_payload(body2, account["id"]))
    assert second.status_code == 200, second.text
    result = second.json()
    assert result["created_count"] == 0
    assert result["pending_count"] == 0
    assert result["candidate_matches_count"] == 0
    assert result["batch_status"] == "committed"
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(ImportCandidateMatch)) == 1
        second_audits = session.scalars(
            select(ImportSourceRow).where(ImportSourceRow.batch_id == result["batch_id"])
        ).all()
        pending_ops = [
            row
            for row in second_audits
            if row.operation
            in {
                "Dual Investment - Subscription",
                "Dual Investment - Settlement",
                "Dual Savings Settlement",
            }
        ]
        assert len(pending_ops) == 3
        assert {row.action for row in pending_ops} == {"already_imported"}
        assert {row.status for row in pending_ops} == {"already_imported"}


def _partial_pending_content() -> bytes:
    return make_csv(
        [
            [
                "2023-01-20 12:33:22",
                "Earn",
                "Dual Investment - Subscription",
                "BNB",
                "0.001",
                "Dual",
            ],
            [
                "2023-03-31 12:14:29",
                "Earn",
                "Dual Investment - Settlement",
                "BNB",
                "-0.0010057",
                "Dual",
            ],
            ["2023-03-31 12:42:09", "Spot", "Dual Savings Settlement", "BNB", "0.0000099", ""],
        ]
    )


def test_pending_partial_overlap_becomes_pending_audit_without_blocking(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    first_content = make_csv(_bnb_candidate_rows())
    body1 = get_preview(client, first_content)
    first = commit_csv(client, first_content, base_payload(body1, account["id"]))
    assert first.status_code == 200, first.text

    second_content = _partial_pending_content()
    body2 = get_preview(client, second_content)
    b = body2["binance"]
    pending_event = next(
        event for event in b["events"] if event["kind"] == "DUAL_INVESTMENT_PENDING"
    )
    assert pending_event["overlap_status"] == "partial"
    assert pending_event["auto_action"] == "pending"
    assert pending_event["pending_status"] == "PENDING_EVENT_OVERLAP"
    assert "event_overlap_decision_required" in pending_event["decision_codes"]
    assert pending_event["overlap_matched_rows"] == [1, 2]
    assert b["pending_summary"]["partial_pending_events"] == 1
    partial_pending = b["pending_summary"]
    assert partial_pending["new_pending_source_rows"] == 1
    assert partial_pending["partial_new_pending_source_rows"] == 1
    assert partial_pending["already_pending_source_rows"] == 2
    assert partial_pending["total_pending_source_rows"] == 3
    assert partial_pending["new_pending_event_count"] == 1
    assert partial_pending["already_pending_event_count"] == 0
    assert partial_pending["total_pending_events"] == 1
    assert partial_pending["di_ds_pending_rows"] == 3
    assert partial_pending["di_ds_candidate_events"] == 0
    assert partial_pending["di_ds_unresolved_events"] == 1
    assert partial_pending["di_ds_unresolved_rows"] == 3
    assert b["summary"]["total_pending_source_rows"] == 3
    assert b["auto_pending_summary"]["total_pending_source_rows"] == 3
    assert b["auto_pending_summary"]["partial_new_pending_source_rows"] == 1
    assert any(
        item["decision_code"] == "event_overlap_decision_required" for item in b["decision_items"]
    )
    assert b["commit_blocked_reasons"] == []
    response = commit_csv(client, second_content, base_payload(body2, account["id"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 0
    assert result["pending_count"] == 1
    assert result["candidate_matches_count"] == 1
    with factory() as session:
        matches = session.scalars(select(ImportCandidateMatch)).all()
        assert len(matches) == 2
        audits = session.scalars(
            select(ImportSourceRow).where(ImportSourceRow.batch_id == result["batch_id"])
        ).all()
        by_index = {row.source_index: row for row in audits}
        assert by_index[1].action == "already_imported"
        assert by_index[2].action == "already_imported"
        assert by_index[3].action == "pending"
        assert by_index[3].status == "PENDING_EVENT_OVERLAP"
        new_match = next(match for match in matches if match.batch_id == result["batch_id"])
        assert new_match.source_rows == [3]
        assert new_match.status == "PENDING_EVENT_OVERLAP"


def test_pending_partial_overlap_explicit_skip_still_supported(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    first_content = make_csv(_bnb_candidate_rows())
    body1 = get_preview(client, first_content)
    first = commit_csv(client, first_content, base_payload(body1, account["id"]))
    assert first.status_code == 200, first.text
    second_content = _partial_pending_content()
    body2 = get_preview(client, second_content)
    b = body2["binance"]
    pending_event = next(
        event for event in b["events"] if event["kind"] == "DUAL_INVESTMENT_PENDING"
    )
    payload = base_payload(body2, account["id"])
    payload["event_decisions"] = [
        {
            "event_group_id": pending_event["event_group_id"],
            "decision_code": "event_overlap_decision_required",
            "action": "skip",
        }
    ]
    skipped = commit_csv(client, second_content, payload)
    assert skipped.status_code == 200, skipped.text
    result = skipped.json()
    assert result["created_count"] == 0
    assert result["pending_count"] == 0
    assert result["candidate_matches_count"] == 0
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(ImportCandidateMatch)) == 1
        audits = session.scalars(
            select(ImportSourceRow).where(ImportSourceRow.batch_id == result["batch_id"])
        ).all()
        by_index = {row.source_index: row for row in audits}
        assert by_index[1].action == "already_imported"
        assert by_index[2].action == "already_imported"
        assert by_index[3].action == "skipped"


def test_candidate_match_rejects_invalid_source_row_indexes(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    _client, factory = ctx
    with factory() as session:
        batch = import_audit.create_import_batch(
            session,
            broker="BINANCE",
            format_type="transaction_history",
            file_hash="a" * 64,
            status="partial",
            total_rows=2,
            pending_count=1,
        )
        import_audit.add_import_source_rows(
            session,
            batch,
            [
                {
                    "source_index": 1,
                    "status": "CANDIDATE_PENDING_MODEL_AND_MAPPING_DECISION",
                    "decision_codes": [],
                    "warnings": [],
                    "errors": [],
                    "action": "pending",
                },
                {
                    "source_index": 2,
                    "status": "skipped",
                    "decision_codes": [],
                    "warnings": [],
                    "errors": [],
                    "action": "skipped",
                },
            ],
        )
        session.commit()
        batch_id = batch.id
    with factory() as session:
        batch = session.get(ImportBatch, batch_id)
        assert batch is not None
        base = {
            "event_group_id": "evt-candidate",
            "kind": "candidate_cycle",
            "status": "CANDIDATE_PENDING_MODEL_AND_MAPPING_DECISION",
            "coin": "BNB",
            "principal_quantity": "0.001",
            "settlement_quantity": "0.0010057",
            "yield_quantity": "0.0000057",
            "details": {},
        }
        invalid_cases = ([-1, 1], [1, 1], [1, 99], [2], [0])
        for position, bad_rows in enumerate(invalid_cases):
            with pytest.raises(PortfolioValidationError):
                import_audit.add_import_candidate_matches(
                    session,
                    batch,
                    [
                        {
                            **base,
                            "candidate_key": format(position + 1, "064x"),
                            "source_rows": bad_rows,
                        }
                    ],
                )
            assert session.scalar(select(func.count()).select_from(ImportCandidateMatch)) == 0
        created = import_audit.add_import_candidate_matches(
            session,
            batch,
            [
                {
                    **base,
                    "candidate_key": format(99, "064x"),
                    "source_rows": [1],
                }
            ],
        )
        session.commit()
        assert len(created) == 1
        assert created[0].source_rows == [1]


def test_sell_without_inventory_remains_pending_without_synthetic_opening(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = make_csv(
        [
            ["2024-01-01 00:00:00", "Spot", "Transaction Sold", "BTC", "-0.5", ""],
            ["2024-01-01 00:00:00", "Spot", "Transaction Revenue", "USDT", "100", ""],
            ["2024-01-01 00:00:00", "Spot", "Transaction Fee", "USDT", "-0.1", ""],
        ]
    )
    body = get_preview(client, content)
    openings = {item["coin"]: item for item in body["binance"]["opening_balances"]}
    assert openings["BTC"]["quantity"] is None
    assert openings["BTC"]["action"] == "pending"
    assert openings["BTC"]["status"] == "PENDING_OPENING_BALANCE"
    event = body["binance"]["events"][0]
    assert event["auto_action"] == "pending"
    assert event["pending_status"] == "PENDING_TRADE_INVENTORY"
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 0
    assert result["by_type"] == {}
    assert result["pending_count"] == 3
    assert result["candidate_matches_count"] == 2
    with factory() as session:
        assert session.scalar(
            select(func.count()).select_from(PortfolioTransaction)
        ) == 0
        assert session.scalar(
            select(func.count())
            .select_from(PortfolioTransaction)
            .where(PortfolioTransaction.transaction_type == "OPENING_BALANCE")
        ) == 0
        matches = session.scalars(select(ImportCandidateMatch)).all()
        assert {match.kind for match in matches} == {"OPENING_BALANCE", "SELL"}


def test_buy_spending_usdt_without_inventory_remains_pending_without_opening(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = make_csv(
        [
            ["2024-01-01 00:00:00", "Spot", "Transaction Buy", "BTC", "0.01", ""],
            ["2024-01-01 00:00:00", "Spot", "Transaction Spend", "USDT", "-100", ""],
        ]
    )
    body = get_preview(client, content)
    openings = {item["coin"]: item for item in body["binance"]["opening_balances"]}
    assert openings["USDT"]["quantity"] is None
    assert openings["USDT"]["action"] == "pending"
    event = body["binance"]["events"][0]
    assert event["auto_action"] == "pending"
    assert event["pending_status"] == "PENDING_TRADE_INVENTORY"
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 0
    assert result["by_type"] == {}
    assert result["pending_count"] == 2
    assert result["candidate_matches_count"] == 2
    with factory() as session:
        assert session.scalar(
            select(func.count()).select_from(PortfolioTransaction)
        ) == 0
        assert session.scalar(
            select(func.count()).select_from(Instrument)
        ) == 0
        matches = session.scalars(select(ImportCandidateMatch)).all()
        assert {match.kind for match in matches} == {"BUY", "OPENING_BALANCE"}


def test_small_asset_source_without_inventory_becomes_pending_without_opening(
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
                "SRC",
                "-1",
                "SRC to BNB",
            ],
            [
                "2024-04-02 00:42:02",
                "Spot",
                "Small Assets Exchange BNB",
                "BNB",
                "0.01",
                "SRC to BNB",
            ],
        ]
    )
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
    assert event["kind"] == "SMALL_ASSET_EXCHANGE"
    assert event["auto_action"] == "pending"
    assert event["pending_status"] == "PENDING_SOURCE_INVENTORY"
    assert body["binance"]["opening_balances"] == []
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 0
    assert result["pending_count"] == 2
    assert result["candidate_matches_count"] == 1
    with factory() as session:
        assert session.scalar(
            select(func.count()).select_from(Instrument)
        ) == 0
        audit = session.scalar(
            select(ImportSourceRow).where(ImportSourceRow.action == "pending")
        )
        assert audit is not None
        assert audit.status == "PENDING_SOURCE_INVENTORY"


def test_internal_earn_staking_and_funding_rows_skipped_without_ledger(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = make_csv(
        [
            [
                "2024-01-01 00:00:00",
                "Spot",
                "Simple Earn Flexible Subscription",
                "USDT",
                "-10",
                "",
            ],
            [
                "2024-01-02 00:00:00",
                "Spot",
                "Simple Earn Flexible Redemption",
                "USDT",
                "10",
                "",
            ],
            ["2024-01-03 00:00:00", "Spot", "Staking Purchase", "ATOM", "-1", ""],
            ["2024-01-04 00:00:00", "Spot", "Staking Redemption", "ATOM", "1", ""],
            [
                "2024-01-05 00:00:00",
                "Spot",
                "Transfer Between Spot and Funding",
                "USDT",
                "-5",
                "",
            ],
            [
                "2024-01-05 00:00:00",
                "Funding",
                "Transfer Between Spot and Funding",
                "USDT",
                "5",
                "",
            ],
        ]
    )
    body = get_preview(client, content)
    b = body["binance"]
    assert b["summary"]["internal_no_ledger"] == 6
    assert b["commit_blocked_reasons"] == []
    assert b["opening_balances"] == []
    assert b["auto_pending_summary"]["pending_events"] == 0
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 0
    assert result["pending_count"] == 0
    assert result["skipped_rows"] == 6
    assert result["batch_status"] == "committed"
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PortfolioTransaction)) == 0
        assert session.scalar(select(func.count()).select_from(Instrument)) == 0
        audits = session.scalars(select(ImportSourceRow)).all()
        assert len(audits) == 6
        assert {row.action for row in audits} == {"skipped"}


def test_single_convert_with_verified_price_auto_imports(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    busd_id = ensure_crypto_instrument(factory, "BUSD")
    insert_daily_bar(factory, busd_id, date(2024, 1, 4), 0.9)
    seed_opening(client, factory, account["id"], "BUSD", "1", "0.9")
    content = _convert_busd_content()
    body = get_preview(client, content)
    event = body["binance"]["events"][0]
    assert event["auto_action"] == "import"
    assert event["status"] == "classified"
    assert event["auto_total_value"] == "0.79335145"
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    assert response.json()["by_type"] == {"SWAP": 1}
    positions = overview_positions(client)
    assert positions["BUSD"]["quantity"] == pytest.approx(0.11849839)
    assert positions["FDUSD"]["quantity"] == pytest.approx(0.88150161)
    assert positions["FDUSD"]["cost_basis"] == pytest.approx(0.79335145)


def test_busd_opening_without_reliable_quantity_stays_pending(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = _convert_busd_content()
    body = get_preview(client, content)
    openings = {
        item["coin"]: item for item in body["binance"]["opening_balances"]
    }
    assert openings["BUSD"]["action"] == "pending"
    assert openings["BUSD"]["quantity"] is None
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 0
    assert result["pending_count"] == 2
    assert result["candidate_matches_count"] == 2
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PortfolioTransaction)) == 0
        matches = session.scalars(select(ImportCandidateMatch)).all()
        assert {match.kind for match in matches} == {"OPENING_BALANCE", "SWAP"}
        assert {match.status for match in matches} == {
            "PENDING_CONVERT_VALUATION",
            "PENDING_OPENING_BALANCE",
        }


def test_trade_with_unknown_cost_fee_asset_becomes_pending(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    seed_opening(client, factory, account["id"], "SRC", "10", "100")
    seed_opening(client, factory, account["id"], "BTC", "1", "1000")
    content = make_csv(
        [
            [
                "2024-01-01 00:00:00",
                "Spot",
                "Small Assets Exchange BNB",
                "SRC",
                "-1",
                "SRC to BNB",
            ],
            [
                "2024-01-01 00:00:00",
                "Spot",
                "Small Assets Exchange BNB",
                "BNB",
                "0.01",
                "SRC to BNB",
            ],
            ["2024-01-02 00:00:00", "Spot", "Transaction Sold", "BTC", "-0.1", ""],
            ["2024-01-02 00:00:00", "Spot", "Transaction Revenue", "USDT", "50", ""],
            ["2024-01-02 00:00:00", "Spot", "Transaction Fee", "BNB", "-0.001", ""],
        ]
    )
    body = get_preview(client, content)
    events = body["binance"]["events"]
    small = next(e for e in events if e["kind"] == "SMALL_ASSET_EXCHANGE")
    sell = next(e for e in events if e["kind"] == "SELL")
    assert small["auto_action"] == "import"
    assert sell["auto_action"] == "pending"
    assert sell["pending_status"] == "PENDING_FEE_COST_BASIS"
    assert sell["decision_codes"] == ["fee_asset_cost_basis_unknown"]
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 1
    assert result["by_type"] == {"SMALL_ASSET_EXCHANGE": 1}
    assert result["pending_count"] == 3
    assert result["candidate_matches_count"] == 1
    with factory() as session:
        match = session.scalar(select(ImportCandidateMatch))
        assert match is not None
        assert match.kind == "SELL"
        assert match.status == "PENDING_FEE_COST_BASIS"


def test_verified_binance_tr_external_transfers_auto_import_unknown_cost(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    content = make_csv(
        [
            [
                "2022-04-12 14:45:49",
                "Spot",
                "Thirdparty Wallet Transfer",
                "AVAX",
                "0.34946",
                "",
            ],
            [
                "2022-04-14 15:32:31",
                "Spot",
                "Thirdparty Wallet Transfer",
                "USDT",
                "142.1668585",
                "",
            ],
        ]
    )
    body = get_preview(client, content)
    events = body["binance"]["events"]
    assert len(events) == 2
    assert all(event["auto_action"] == "import" for event in events)
    assert all(event["external_transfer_source"] == "Binance TR" for event in events)
    assert body["binance"]["auto_pending_summary"]["pending_events"] == 0
    assert body["binance"]["auto_pending_summary"]["planned_import_by_kind"] == {
        "ASSET_TRANSFER": 2
    }
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 2
    assert result["by_type"] == {"EXTERNAL_TRANSFER_IN": 2}
    with factory() as session:
        txs = session.scalars(
            select(PortfolioTransaction).order_by(PortfolioTransaction.executed_at)
        ).all()
        assert len(txs) == 2
        assert all(tx.transaction_type == "EXTERNAL_TRANSFER_IN" for tx in txs)
        assert all(tx.total_value is None for tx in txs)
        assert all(tx.valuation_method is None for tx in txs)
        assert all("source=Binance TR" in (tx.note or "") for tx in txs)
        assert [tx.quantity for tx in txs] == [
            Decimal("0.34946"),
            Decimal("142.1668585"),
        ]
        assert len(session.scalars(select(PortfolioAccount)).all()) == 1
        audits = session.scalars(select(ImportSourceRow)).all()
        assert len(audits) == 2
        assert {audit.action for audit in audits} == {"imported"}
    positions = overview_positions(client)
    assert positions["AVAX"]["quantity"] == pytest.approx(0.34946)
    assert positions["AVAX"]["cost_basis"] is None
    assert positions["AVAX"]["avg_cost"] is None
    assert positions["USDT"]["quantity"] == pytest.approx(142.1668585)
    assert positions["USDT"]["cost_basis"] is None

    # Same source rows cannot be imported twice: same file hash is blocked.
    preview2 = get_preview(client, content)
    assert preview2["binance"]["overlap"]["same_file_imported"] is True
    assert preview2["binance"]["overlap"]["already_imported_source_rows"] == 2
    assert preview2["binance"]["overlap"]["already_imported_transactions"] == 2
    blocked = commit_csv(client, content, base_payload(preview2, account["id"]))
    assert blocked.status_code == 422


def test_rollback_binance_batch_then_reimport_same_file(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    from app.services.binance_rollback import rollback_binance_batch

    client, factory = ctx
    account = make_account(client)
    seed_opening(client, factory, account["id"], "USDT", "1000", "1000")
    content = make_csv(
        [
            ["2024-01-01 00:00:00", "Spot", "Transaction Buy", "BTC", "0.01", ""],
            ["2024-01-01 00:00:00", "Spot", "Transaction Spend", "USDT", "-100", ""],
        ]
    )
    body = get_preview(client, content)
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 1
    batch_id = result["batch_id"]
    with factory() as session:
        batch = session.get(ImportBatch, batch_id)
        assert batch is not None
        assert batch.completed_at is not None
        rollback = rollback_binance_batch(
            session,
            batch_id=batch_id,
            file_hash=result["file_hash"],
        )
        session.commit()
    assert rollback["deleted_source_rows"] == 2
    assert rollback["deleted_candidate_matches"] == 0
    assert rollback["deleted_transaction_count"] == 1
    assert len(rollback["deleted_instrument_ids"]) == 1
    with factory() as session:
        assert session.get(ImportBatch, batch_id) is None
        assert session.scalar(select(func.count()).select_from(ImportSourceRow)) == 0
        assert session.scalar(select(func.count()).select_from(ImportCandidateMatch)) == 0
        txs = session.scalars(select(PortfolioTransaction)).all()
        assert len(txs) == 1
        assert txs[0].transaction_type == "OPENING_BALANCE"
        symbols = set(session.scalars(select(Instrument.symbol)).all())
        assert "USDT" in symbols
        assert "BTC" not in symbols

    # Rolled-back file hash must not block a fresh import.
    preview2 = get_preview(client, content)
    assert preview2["binance"]["overlap"]["same_file_imported"] is False
    again = commit_csv(client, content, base_payload(preview2, account["id"]))
    assert again.status_code == 200, again.text
    assert again.json()["created_count"] == 1
    third = commit_csv(client, content, base_payload(preview2, account["id"]))
    assert third.status_code == 422


REAL_CSV_STAGE32 = os.environ.get("BINANCE_REAL_CSV_PATH", "")




def test_non_di_pending_overlap_is_not_duplicated_across_files(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    first_content = make_csv(
        [["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "1", ""]]
    )
    body1 = get_preview(client, first_content)
    first = commit_csv(client, first_content, base_payload(body1, account["id"]))
    assert first.status_code == 200, first.text
    assert first.json()["pending_count"] == 1

    second_content = make_csv(
        [
            ["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "1", ""],
            ["2024-01-02 00:00:00", "Spot", "Cash Voucher", "USDT", "2", ""],
        ]
    )
    body2 = get_preview(client, second_content)
    b = body2["binance"]
    reward_events = [e for e in b["events"] if e["kind"] == "REWARD"]
    assert reward_events[0]["auto_action"] == "already_pending"
    assert reward_events[0]["overlap_status"] == "already_pending"
    assert reward_events[1]["auto_action"] == "pending"
    assert b["auto_pending_summary"]["pending_events"] == 1
    assert b["auto_pending_summary"]["pending_rows"] == 1
    non_di_pending = b["pending_summary"]
    assert non_di_pending["di_ds_pending_rows"] == 0
    assert non_di_pending["new_pending_source_rows"] == 1
    assert non_di_pending["partial_new_pending_source_rows"] == 0
    assert non_di_pending["already_pending_source_rows"] == 1
    assert non_di_pending["total_pending_source_rows"] == 2
    assert non_di_pending["new_pending_event_count"] == 1
    assert non_di_pending["already_pending_event_count"] == 1
    assert non_di_pending["total_pending_events"] == 2
    assert b["summary"]["pending_rows"] == 0
    second = commit_csv(client, second_content, base_payload(body2, account["id"]))
    assert second.status_code == 200, second.text
    result = second.json()
    assert result["created_count"] == 0
    assert result["pending_count"] == 1
    assert result["candidate_matches_count"] == 1
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(ImportCandidateMatch)) == 2
        audits = session.scalars(
            select(ImportSourceRow).where(ImportSourceRow.batch_id == result["batch_id"])
        ).all()
        by_index = {row.source_index: row for row in audits}
        assert by_index[1].action == "already_imported"
        assert by_index[2].action == "pending"
        match = session.scalar(
            select(ImportCandidateMatch).where(
                ImportCandidateMatch.batch_id == result["batch_id"]
            )
        )
        assert match is not None and match.source_rows == [2]


def test_pending_totals_mix_new_and_previously_pending_without_double_count(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    old_reward = ["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "1", ""]
    new_reward = ["2024-01-02 00:00:00", "Spot", "Cash Voucher", "USDT", "2", ""]
    first_content = make_csv([*_bnb_candidate_rows(), old_reward])
    body1 = get_preview(client, first_content)
    b1 = body1["binance"]
    assert b1["summary"]["pending_rows"] == 3
    assert b1["pending_summary"]["di_ds_pending_rows"] == 3
    assert b1["pending_summary"]["di_ds_candidate_events"] == 1
    assert b1["pending_summary"]["new_pending_source_rows"] == 4
    assert b1["pending_summary"]["already_pending_source_rows"] == 0
    assert b1["pending_summary"]["total_pending_source_rows"] == 4
    assert b1["pending_summary"]["new_pending_event_count"] == 2
    assert b1["pending_summary"]["already_pending_event_count"] == 0
    assert b1["pending_summary"]["total_pending_events"] == 2
    first = commit_csv(client, first_content, base_payload(body1, account["id"]))
    assert first.status_code == 200, first.text
    assert first.json()["pending_count"] == 4

    second_content = make_csv([*_bnb_candidate_rows(), old_reward, new_reward])
    body2 = get_preview(client, second_content)
    b2 = body2["binance"]
    p2 = b2["pending_summary"]
    assert b2["summary"]["pending_rows"] == 0
    assert p2["di_ds_pending_rows"] == 3
    assert p2["di_ds_candidate_events"] == 1
    assert p2["new_pending_source_rows"] == 1
    assert p2["partial_new_pending_source_rows"] == 0
    assert p2["already_pending_source_rows"] == 4
    assert p2["total_pending_source_rows"] == 5
    assert p2["new_pending_event_count"] == 1
    assert p2["already_pending_event_count"] == 2
    assert p2["total_pending_events"] == 3
    second = commit_csv(client, second_content, base_payload(body2, account["id"]))
    assert second.status_code == 200, second.text
    assert second.json()["pending_count"] == 1
    assert second.json()["candidate_matches_count"] == 1

    body3 = get_preview(client, second_content)
    b3 = body3["binance"]
    p3 = b3["pending_summary"]
    assert b3["summary"]["pending_rows"] == 0
    assert p3["new_pending_source_rows"] == 0
    assert p3["already_pending_source_rows"] == 5
    assert p3["total_pending_source_rows"] == 5
    assert p3["new_pending_event_count"] == 0
    assert p3["already_pending_event_count"] == 3
    assert p3["total_pending_events"] == 3
    assert p3["di_ds_pending_rows"] == 3
    assert p3["partial_new_pending_source_rows"] == 0


def test_verified_external_transfer_overlap_remark_duplicate_and_row_order(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    transfer_row = [
        "2022-04-12 14:45:49",
        "Spot",
        "Thirdparty Wallet Transfer",
        "AVAX",
        "0.34946",
        "",
    ]
    reward_row = ["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "1", ""]
    first_content = make_csv([transfer_row, reward_row])
    body1 = get_preview(client, first_content)
    first = commit_csv(client, first_content, base_payload(body1, account["id"]))
    assert first.status_code == 200, first.text
    assert first.json()["created_count"] == 1
    assert first.json()["pending_count"] == 1

    # Remark change + row order change in a different file must not duplicate.
    changed_remark = [*transfer_row[:5], "changed remark"]
    second_content = make_csv([reward_row, changed_remark])
    body2 = get_preview(client, second_content)
    b = body2["binance"]
    assert b["auto_pending_summary"]["planned_import_events"] == 0
    assert b["auto_pending_summary"]["planned_import_rows"] == 0
    assert b["auto_pending_summary"]["pending_events"] == 0
    assert b["overlap"]["already_imported_transactions"] == 1
    second = commit_csv(client, second_content, base_payload(body2, account["id"]))
    assert second.status_code == 200, second.text
    result = second.json()
    assert result["created_count"] == 0
    assert result["pending_count"] == 0
    assert result["candidate_matches_count"] == 0
    with factory() as session:
        txs = session.scalars(select(PortfolioTransaction)).all()
        assert len(txs) == 1
        assert txs[0].transaction_type == "EXTERNAL_TRANSFER_IN"
        audits = session.scalars(
            select(ImportSourceRow).where(ImportSourceRow.batch_id == result["batch_id"])
        ).all()
        assert {row.action for row in audits} == {"already_imported"}

    # A duplicate identical economic transfer inside the same file: only one ledger row.
    fresh_account = make_account(client, name="Binance Duplicate Check", currency="USD")
    usdt_transfer_row = [
        "2022-04-14 15:32:31",
        "Spot",
        "Thirdparty Wallet Transfer",
        "USDT",
        "142.1668585",
        "",
    ]
    duplicate_content = make_csv(
        [
            usdt_transfer_row,
            [*usdt_transfer_row[:5], "same-file duplicate remark variant"],
        ]
    )
    body3 = get_preview(client, duplicate_content)
    b3 = body3["binance"]
    assert b3["auto_pending_summary"]["planned_import_events"] == 1
    third = commit_csv(client, duplicate_content, base_payload(body3, fresh_account["id"]))
    assert third.status_code == 200, third.text
    assert third.json()["created_count"] == 1
    assert third.json()["already_imported_count"] == 1
    with factory() as session:
        external = session.scalars(
            select(PortfolioTransaction).where(
                PortfolioTransaction.account_id == fresh_account["id"],
                PortfolioTransaction.transaction_type == "EXTERNAL_TRANSFER_IN",
            )
        ).all()
        assert len(external) == 1


def test_trade_peg_assumption_and_fee_audit_are_recorded_without_double_count(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    seed_opening(client, factory, account["id"], "USDT", "1000", "1000")
    content = make_csv(
        [
            ["2023-01-01 10:00:00", "Spot", "Transaction Buy", "TWT", "10", ""],
            ["2023-01-01 10:00:00", "Spot", "Transaction Spend", "USDT", "-10.601", ""],
            ["2023-01-01 10:00:00", "Spot", "Transaction Fee", "TWT", "-0.01", ""],
        ]
    )
    body = get_preview(client, content)
    response = commit_csv(client, content, base_payload(body, account["id"]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 1
    with factory() as session:
        buy = session.scalar(
            select(PortfolioTransaction).where(PortfolioTransaction.transaction_type == "BUY")
        )
        assert buy is not None
        assert buy.quantity == Decimal("9.99")
        assert buy.fee == Decimal("0")
        assert buy.settlement_conversion_method == "PEG_ASSUMPTION"
        assert buy.fee_audit_json is not None
        assert len(buy.fee_audit_json) == 1
        audit = buy.fee_audit_json[0]
        assert audit["symbol"] == "TWT"
        assert audit["quantity"] == "0.01"
        assert audit["treatment"] == "netted_base"
    tx_response = client.get(f"{BASE}/transactions", params={"limit": 100})
    assert tx_response.status_code == 200, tx_response.text
    buy_row = next(tx for tx in tx_response.json() if tx["transaction_type"] == "BUY")
    assert buy_row["settlement_conversion_method"] == "PEG_ASSUMPTION"
    assert buy_row["fee_audits"][0]["symbol"] == "TWT"
    positions = overview_positions(client)
    assert positions["TWT"]["quantity"] == pytest.approx(9.99)
    assert positions["TWT"]["cost_basis"] == pytest.approx(10.601)


def test_pending_quantity_and_partial_portfolio_totals_are_separate(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    seed_opening(client, factory, account["id"], "USDT", "100", "100")
    seed_opening(client, factory, account["id"], "BTC", "1", "1000")
    usdt_id = ensure_crypto_instrument(factory, "USDT")
    yesterday = utc_now_naive().date() - timedelta(days=1)
    insert_daily_bar(factory, usdt_id, yesterday, 1.0)

    pending_content = make_csv(
        [["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "5", ""]]
    )
    body = get_preview(client, pending_content)
    commit = commit_csv(client, pending_content, base_payload(body, account["id"]))
    assert commit.status_code == 200, commit.text
    assert commit.json()["pending_count"] == 1

    # Simulate the same semantic pending key appearing in another batch
    # (legacy duplicate audit). Display quantities must count it only once.
    with factory() as session:
        original = session.scalar(
            select(ImportSourceRow).where(ImportSourceRow.action == "pending")
        )
        assert original is not None and original.source_event_candidate_key
        duplicate_batch = import_audit.create_import_batch(
            session,
            broker="BINANCE",
            format_type="transaction_history",
            file_hash="f" * 64,
            status="partial",
            total_rows=1,
            pending_count=1,
        )
        import_audit.add_import_source_rows(
            session,
            duplicate_batch,
            [
                {
                    "source_index": 1,
                    "operation": original.operation,
                    "coin": original.coin,
                    "change_text": original.change_text,
                    "classification": original.classification,
                    "ledger_effect": original.ledger_effect,
                    "status": original.status,
                    "decision_codes": original.decision_codes,
                    "warnings": original.warnings,
                    "errors": original.errors,
                    "operation_known": original.operation_known,
                    "source_event_candidate_key": original.source_event_candidate_key,
                    "action": "pending",
                }
            ],
        )
        session.commit()

    response = client.get(f"{BASE}", params={"reporting_currency": "USD"})
    assert response.status_code == 200, response.text
    overview = response.json()
    positions = {pos["symbol"]: pos for pos in overview["positions"]}
    assert positions["USDT"]["quantity"] == pytest.approx(100)
    assert positions["USDT"]["pending_quantity"] == pytest.approx(5)
    assert positions["USDT"]["pending_source_row_count"] == 1
    assert positions["USDT"]["quantity_status"] == "partial"
    assert "pending_import_quantities" in positions["USDT"]["warnings"]
    assert positions["USDT"]["cost_basis"] == pytest.approx(100)
    assert positions["BTC"]["pending_quantity"] == pytest.approx(0)
    assert positions["BTC"]["quantity_status"] == "complete"
    summary = overview["summary"]
    assert summary["pending_import_source_rows"] == 1
    assert summary["pending_import_position_count"] == 1
    assert summary["total_value_reporting"] is None
    assert summary["total_value_complete"] is False
    assert summary["unvalued_position_count"] == 1
    assert summary["valued_positions_value_reporting"] == pytest.approx(100)
    assert summary["partial_total_value_reporting"] == pytest.approx(100)
    assert summary["total_value_reporting"] != summary["partial_total_value_reporting"]



@pytest.mark.skipif(
    not REAL_CSV_STAGE32 or not Path(REAL_CSV_STAGE32).is_file(),
    reason="Gerçek Binance CSV yolu BINANCE_REAL_CSV_PATH ile verilmedi",
)
def test_real_binance_pending_audit_rows_commit_safely_with_verified_reward(
    ctx: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, factory = ctx
    account = make_account(client)
    path = Path(REAL_CSV_STAGE32)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        records = list(csv.reader(handle))
    header = records[0]
    index = {name: i for i, name in enumerate(header)}
    operations = {
        "Dual Investment - Subscription",
        "Dual Investment - Settlement",
        "Dual Savings Settlement",
    }
    selected: list[list[str]] = []
    reward_row_added = False
    for row in records[1:]:
        if len(row) <= index["Operation"]:
            continue
        operation = row[index["Operation"]]
        if operation in operations:
            selected.append(row)
        elif not reward_row_added and operation == "Cash Voucher":
            selected.append(row)
            reward_row_added = True
    assert len(selected) == 97
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(selected)
    content = buffer.getvalue().encode("utf-8-sig")
    body = get_preview(client, content)
    b = body["binance"]
    assert b["summary"]["pending_rows"] == 96
    assert b["summary"]["candidate_pending_events"] == 30
    assert b["summary"]["unresolved_pending_events"] == 3
    assert b["summary"]["unsupported"] == 0
    reward_row = next(row for row in body["rows"] if row["operation"] == "Cash Voucher")
    payload = base_payload(body, account["id"])
    payload["valuations"] = [
        {
            "source_index": reward_row["index"],
            "total_value": 1.5,
            "valuation_method": "manual_value",
        }
    ]
    response = commit_csv(client, content, payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["created_count"] == 1
    assert result["by_type"] == {"REWARD": 1}
    assert result["pending_count"] == 96
    assert result["candidate_matches_count"] == 33
    assert result["batch_status"] == "partial"
    assert result["audit_row_count"] == 97
    with factory() as session:
        txs = session.scalars(select(PortfolioTransaction)).all()
        assert len(txs) == 1
        assert txs[0].transaction_type == "REWARD"
        audits = session.scalars(select(ImportSourceRow)).all()
        assert len(audits) == 97
        pending = [row for row in audits if row.action == "pending"]
        assert len(pending) == 96
        assert {row.status for row in pending} == {
            "CANDIDATE_PENDING_MODEL_AND_MAPPING_DECISION",
            "UNRESOLVED_DECISION",
        }
        assert all(row.source_account in {"Earn", "Spot"} for row in pending)
        matches = session.scalars(select(ImportCandidateMatch)).all()
        assert len(matches) == 33
        assert sum(
            1
            for match in matches
            if match.status == "CANDIDATE_PENDING_MODEL_AND_MAPPING_DECISION"
        ) == 30
        assert sum(1 for match in matches if match.status == "UNRESOLVED_DECISION") == 3
