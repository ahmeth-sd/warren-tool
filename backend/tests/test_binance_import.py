"""M10 Stage 1 Binance CSV parser and read-only preview tests."""

from __future__ import annotations

import csv
import io
import json
import os
from collections import Counter
from collections.abc import Generator
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.models import Instrument, PortfolioAccount, PortfolioTransaction
from app.main import create_app
from app.services import binance_import
from app.services.portfolio import PortfolioValidationError
from tests.support import FakeProvider

BASE = "/api/portfolio"
HEADER = "User ID,Time,Account,Operation,Coin,Change,Remark"
SECRET_USER = "SECRET-USER-123456"
SECRET_REF = "walletsecretref987654"
SECRET_CAMPAIGN = "P_SECRETCAMPAIGN123"


def make_csv(rows: list[list[str]], *, user_id: str = SECRET_USER) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["User ID", "Time", "Account", "Operation", "Coin", "Change", "Remark"])
    for row in rows:
        if len(row) == 7:
            writer.writerow(row)
        else:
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


@pytest.fixture()
def import_context(
    migrated_database: tuple[sessionmaker[Session], str],
) -> Generator[tuple[TestClient, sessionmaker[Session], FakeProvider], None, None]:
    factory, url = migrated_database
    provider = FakeProvider()
    settings = Settings(
        _env_file=None,
        app_env="test",
        log_level="INFO",
        database_url=url,
        gemini_api_key=None,
    )
    app = create_app(settings=settings, market_data_provider=provider)
    with TestClient(app) as client:
        yield client, factory, provider


def db_snapshot(factory: sessionmaker[Session]) -> dict:
    with factory() as session:
        integrity = session.execute(text("PRAGMA integrity_check")).scalar_one()
        counts = {
            "accounts": session.scalar(select(func.count()).select_from(PortfolioAccount)) or 0,
            "transactions": session.scalar(select(func.count()).select_from(PortfolioTransaction))
            or 0,
            "instruments": session.scalar(select(func.count()).select_from(Instrument)) or 0,
        }
    return {"integrity": integrity, **counts}


# ---------------------------------------------------------------------------
# Parser / classification / grouping
# ---------------------------------------------------------------------------


def test_format_detection_and_privacy_redaction() -> None:
    content = make_csv(
        [
            [
                "2024-04-02 01:06:31",
                "Spot",
                "Thirdparty Wallet Transfer",
                "USDT",
                "-9.2752",
                f"Ref - {SECRET_REF}",
            ],
            [
                "2024-11-19 22:36:51",
                "Funding",
                "Campaign Related Reward",
                "USDT",
                "1",
                SECRET_CAMPAIGN,
            ],
        ]
    )
    assert binance_import.is_binance_csv(content)
    parsed, file_hash = binance_import.parse_binance_csv(content)
    assert len(file_hash) == 64
    assert parsed.total_data_rows == 2
    assert parsed.rows[0].identity_strength == "strong_ref_hash"
    assert parsed.rows[0].source_ref_hash is not None
    assert parsed.rows[0].remark_safe == "Güvenilir referans (maskeli)"
    assert parsed.rows[0].decision_codes == ["transfer_counterparty_decision_required"]
    assert parsed.rows[1].remark_safe == "Kampanya referansı (maskeli)"
    # No raw identifiers in the parsed model or serialized preview.
    model_repr = repr(parsed)
    assert SECRET_USER not in model_repr
    assert SECRET_REF not in model_repr
    assert SECRET_CAMPAIGN not in model_repr
    preview = binance_import.build_binance_preview(parsed, file_name="binance.csv")
    serialized = json.dumps(preview, default=str)
    assert SECRET_USER not in serialized
    assert SECRET_REF not in serialized
    assert SECRET_CAMPAIGN not in serialized
    assert "User ID" not in serialized
    assert "source_ref_hash" not in serialized


def test_all_known_operations_and_event_grouping() -> None:
    rows = [
        # BUY group
        ["2026-10-29 23:47:16", "Spot", "Transaction Spend", "USDT", "-100", ""],
        ["2026-10-29 23:47:16", "Spot", "Transaction Buy", "BTC", "0.002", ""],
        ["2026-10-29 23:47:16", "Spot", "Transaction Fee", "BTC", "-0.000002", ""],
        # SELL group with two same-second sells; fees pair by ratio
        ["2026-09-22 16:38:48", "Spot", "Transaction Revenue", "USDT", "100", ""],
        ["2026-09-22 16:38:48", "Spot", "Transaction Sold", "BTC", "-0.002", ""],
        ["2026-09-22 16:38:48", "Spot", "Transaction Fee", "USDT", "-0.1", ""],
        ["2026-09-22 16:38:48", "Spot", "Transaction Revenue", "USDT", "50", ""],
        ["2026-09-22 16:38:48", "Spot", "Transaction Sold", "BTC", "-0.001", ""],
        ["2026-09-22 16:38:48", "Spot", "Transaction Fee", "USDT", "-0.05", ""],
        # Small Assets remark pair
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
        # 2024 single Binance Convert pair (valuation required, no 1:1 assumption)
        ["2024-01-04 15:24:13", "Spot", "Binance Convert", "BUSD", "-1", ""],
        ["2024-01-04 15:24:13", "Spot", "Binance Convert", "FDUSD", "1", ""],
        # Ambiguous multi-leg Binance Convert cluster
        ["2026-09-22 13:03:20", "Spot", "Binance Convert", "USDT", "10", ""],
        ["2026-09-22 13:03:20", "Spot", "Binance Convert", "USDT", "20", ""],
        ["2026-09-22 13:03:21", "Spot", "Binance Convert", "COINA", "-1", ""],
        ["2026-09-22 13:03:21", "Spot", "Binance Convert", "COINB", "-2", ""],
        # Token migration pair
        ["2025-09-30 15:11:11", "Spot", "Asset Recovery", "OLD", "-1", ""],
        ["2025-10-01 05:22:02", "Spot", "Token Swap - Distribution", "NEW", "2", ""],
        # Rewards and uncertain income
        [
            "2023-06-22 04:43:22",
            "Spot",
            "Simple Earn Locked Rewards",
            "AVAX",
            "0.01",
            "Binance Earn",
        ],
        ["2023-07-11 20:42:58", "Spot", "Staking Rewards", "AVAX", "0.01", ""],
        ["2023-07-11 20:42:59", "Spot", "Referral Commission", "USDC", "0.02", ""],
        ["2023-07-11 12:11:09", "Spot", "Dual Savings Settlement", "BNB", "0.0001", ""],
        # Internal transfers
        [
            "2023-07-11 20:43:00",
            "Spot",
            "Simple Earn Flexible Subscription",
            "BNB",
            "-0.01",
            "Binance Earn",
        ],
        ["2026-11-14 12:18:58", "Funding", "Transfer Between Spot and Funding", "USDT", "-1", ""],
        ["2026-11-14 12:18:58", "Spot", "Transfer Between Spot and Funding", "USDT", "1", ""],
        # Third-party transfer with trusted ref
        [
            "2026-09-22 12:06:15",
            "Spot",
            "Thirdparty Wallet Transfer",
            "BTC",
            "0.1",
            f"Ref - {SECRET_REF}",
        ],
    ]
    content = make_csv(rows)
    parsed, _ = binance_import.parse_binance_csv(content)
    preview = binance_import.build_binance_preview(parsed, file_name="binance.csv")
    summary = preview["binance"]["summary"]
    assert summary["total_rows"] == len(rows)
    assert summary["error"] == 0
    assert summary["unsupported"] == 0
    assert summary["operation_count"] == len({row[2] for row in rows})
    assert sum(preview["binance"]["classification_counts"].values()) == len(rows)

    events = preview["binance"]["events"]
    kinds = Counter(event["kind"] for event in events)
    assert kinds["BUY"] == 1
    assert kinds["SELL"] == 2
    assert kinds["SWAP"] == 2  # 2024 convert + 2026 ambiguous convert
    assert kinds["SMALL_ASSET_EXCHANGE"] == 1
    assert kinds["REWARD"] == 3
    assert kinds["TOKEN_MIGRATION"] == 1
    assert kinds["ASSET_TRANSFER"] == 1
    assert kinds["INTERNAL_TRANSFER"] == 1
    assert kinds["DUAL_INVESTMENT_PENDING"] == 1
    pending_event = next(
        event for event in events if event["kind"] == "DUAL_INVESTMENT_PENDING"
    )
    assert pending_event["status"] == "UNRESOLVED_DECISION"
    assert pending_event["pending_kind"] == "unmatched_dual_savings"
    assert preview["binance"]["summary"]["pending_rows"] == 1
    assert preview["binance"]["summary"]["unresolved_pending_events"] == 1

    buy = next(event for event in events if event["kind"] == "BUY")
    assert buy["status"] == "pending_review"
    assert buy["auto_action"] == "pending"
    assert buy["pending_status"] == "PENDING_TRADE_INVENTORY"
    assert buy["base_coin"] == "BTC"
    assert buy["settlement_coin"] == "USDT"
    assert buy["fee_coin"] == "BTC"
    assert Decimal(buy["implied_settlement_per_base"]) == Decimal("50000")
    assert Decimal(buy["fee_ratio_to_base"]) == Decimal("0.001")

    sells = [event for event in events if event["kind"] == "SELL"]
    assert len(sells) == 2
    assert all(event["status"] == "pending_review" for event in sells)
    assert all(event["pending_status"] == "PENDING_TRADE_INVENTORY" for event in sells)
    assert all(
        event["pairing"]["method"].startswith("matched_by_price_invariant") for event in sells
    )
    assert sorted(event["fee_quantity"] for event in sells) == ["0.05", "0.1"]

    small_events = [event for event in events if event["kind"] == "SMALL_ASSET_EXCHANGE"]
    small = small_events[0]
    assert small["status"] == "pending_review"
    assert small["auto_action"] == "pending"
    assert small["pending_status"] == "PENDING_SOURCE_INVENTORY"
    assert small["pairing"]["method"] == "remark_bnb_pair"
    assert small["remark_safe"] == "MYCOIN to BNB"
    assert small["source_coin"] == "MYCOIN"
    assert small["valuation_status"] == "unknown"
    assert preview["binance"]["summary"]["swap_events"] == 2
    swaps = [event for event in events if event["kind"] == "SWAP"]
    ambiguous = next(event for event in swaps if event["pairing"]["ambiguous"])
    assert ambiguous["status"] == "pending_review"
    assert ambiguous["pending_status"] == "PENDING_CONVERT_PAIRING"
    assert ambiguous["decision_codes"] == ["convert_pairing_ambiguous"]
    assert len(ambiguous["source_rows"]) == 4
    single_convert = next(
        event
        for event in swaps
        if event["status"] == "needs_valuation"
        and event["decision_codes"] == ["convert_valuation_not_1to1"]
    )
    assert single_convert["pending_status"] == "PENDING_CONVERT_VALUATION"
    assert single_convert["pairing"]["ambiguous"] is False

    migration = next(event for event in events if event["kind"] == "TOKEN_MIGRATION")
    assert migration["status"] == "pending_review"
    assert migration["pending_status"] == "PENDING_TOKEN_MIGRATION_VERIFICATION"
    assert {leg["coin"] for leg in migration["legs"]} == {"OLD", "NEW"}

    decision_codes = {item["decision_code"] for item in preview["binance"]["decision_items"]}
    assert decision_codes == {
        "convert_pairing_ambiguous",
        "convert_valuation_not_1to1",
        "inventory_due_pending_events",
        "reward_valuation_required",
        "source_inventory_due_pending_events",
        "token_migration_confirmation_required",
        "transfer_counterparty_decision_required",
    }

    rows_out = {row["source_row_number"]: row for row in preview["rows"]}
    # Spend/Revenue/Fee legs are attached to trade events, never separate events.
    spend_row = rows_out[1]
    assert spend_row["classification"] == "TRADE_SPEND"
    assert spend_row["event_group_id"] == buy["event_group_id"]
    assert rows_out[2]["classification"] == "BUY"
    # Internal rows stay visible but are ledger-neutral.
    internal_row = next(
        row for row in preview["rows"] if row["operation"] == "Simple Earn Flexible Subscription"
    )
    assert internal_row["status"] == "internal_no_ledger"
    assert internal_row["ledger_effect"] == "INTERNAL_NO_LEDGER"
    # Timezone hint is shown and no conversion is implied.
    assert preview["binance"]["source_timezone_hint"] == "Belirtilmemiş (dosya adı)"
    assert preview["binance"]["timezone_applied"] is False
    assert preview["binance"]["timezone_confirmation_required"] is False
    assert preview["binance"]["stage1_read_only"] is False
    assert preview["binance"]["commit_enabled"] is True
    assert preview["plan_hash"] == preview["binance"]["plan_hash"]


def test_remark_privacy_masks_arbitrary_values_and_classifies_known_patterns() -> None:
    secret_marker = "PERSONAL-NOTE-wallet-secret-42"
    second_secret = "ANOTHER-PERSONAL-NOTE-99"
    content = make_csv(
        [
            ["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "1", secret_marker],
            ["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "1", second_secret],
            [
                "2024-01-02 00:00:00",
                "Spot",
                "Simple Earn Locked Rewards",
                "USDT",
                "2",
                "Binance Earn",
            ],
            [
                "2024-01-03 00:00:00",
                "Spot",
                "Simple Earn Locked Rewards",
                "USDT",
                "3",
                "Binance Launchpool",
            ],
            ["2024-01-04 00:00:00", "Spot", "Cash Voucher", "USDT", "4", f"Ref - {SECRET_REF}"],
            ["2024-01-05 00:00:00", "Spot", "Cash Voucher", "USDT", "5", SECRET_CAMPAIGN],
            [
                "2024-01-06 00:00:00",
                "Spot",
                "Small Assets Exchange BNB",
                "MYCOIN",
                "-10",
                "MYCOIN to BNB",
            ],
            [
                "2024-01-06 00:00:00",
                "Spot",
                "Small Assets Exchange BNB",
                "BNB",
                "0.001",
                "MYCOIN to BNB",
            ],
        ]
    )
    parsed, _ = binance_import.parse_binance_csv(content)
    first_two = parsed.rows[:2]
    assert all(row.remark_safe == "Açıklama (maskeli)" for row in first_two)
    assert all(row.remark_fingerprint for row in first_two)
    assert first_two[0].source_event_candidate_key != first_two[1].source_event_candidate_key
    assert parsed.rows[2].remark_safe == "Binance Earn"
    assert parsed.rows[3].remark_safe == "Binance Launchpool"
    assert parsed.rows[4].remark_safe == "Güvenilir referans (maskeli)"
    assert parsed.rows[5].remark_safe == "Kampanya referansı (maskeli)"
    assert parsed.rows[6].remark_safe == "MYCOIN to BNB"
    model_repr = repr(parsed)
    assert secret_marker not in model_repr
    assert second_secret not in model_repr
    assert SECRET_REF not in model_repr
    assert SECRET_CAMPAIGN not in model_repr
    preview = binance_import.build_binance_preview(parsed, file_name="binance.csv")
    serialized = json.dumps(preview, default=str)
    assert secret_marker not in serialized
    assert second_secret not in serialized
    assert SECRET_REF not in serialized
    assert SECRET_CAMPAIGN not in serialized
    assert "Ref - " not in serialized
    rows_out = {row["source_row_number"]: row for row in preview["rows"]}
    assert rows_out[1]["description"] == "Açıklama (maskeli)"
    assert rows_out[1]["remark_safe"] == "Açıklama (maskeli)"
    assert rows_out[2]["description"] == "Açıklama (maskeli)"
    small_event = next(
        event for event in preview["binance"]["events"] if event["kind"] == "SMALL_ASSET_EXCHANGE"
    )
    assert small_event["remark_safe"] == "MYCOIN to BNB"
    audit1 = binance_import.row_audit_fields(parsed.rows[0])
    assert secret_marker not in json.dumps(audit1, default=str)
    assert audit1["remark_masked"] == "Açıklama (maskeli)"


def test_malformed_and_unknown_rows_are_kept_not_silently_dropped() -> None:
    content = make_csv(
        [
            ["", "", "", "", "", ""],
            ["bad-date", "Spot", "Transaction Buy", "BTC", "1", ""],
            ["2024-01-01 00:00:00", "Spot", "Transaction Buy", "BTC", "abc", ""],
            ["2024-01-01 00:00:00", "Spot", "Transaction Buy", "BTC", "0", ""],
            ["2024-01-01 00:00:00", "Spot", "Transaction Buy", "BTC", "=1+1", ""],
            ["2024-01-01 00:00:00", "Spot", "Transaction Buy", "BTC", "0.123456789", ""],
            ["2024-01-01 00:00:00", "Spot", "Mystery Operation", "BTC", "1", ""],
            ["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "1", ""],
            ["too", "few", "columns"],
        ]
    )
    parsed, _ = binance_import.parse_binance_csv(content)
    preview = binance_import.build_binance_preview(parsed, file_name="x.csv")
    assert len(preview["rows"]) == 9
    assert preview["binance"]["summary"]["total_rows"] == 9
    statuses = Counter(row["status"] for row in preview["rows"])
    assert statuses["error"] == 7
    assert statuses["needs_valuation"] == 1
    unsupported = [row for row in preview["rows"] if row["status"] == "unsupported"]
    assert len(unsupported) == 1
    assert unsupported[0]["operation"] == "Mystery Operation"
    # Row-level errors do not echo raw input cells.
    serialized = json.dumps(preview, default=str)
    assert SECRET_USER not in serialized


def test_duplicate_candidates_preserve_legitimate_repeats() -> None:
    rows = [
        ["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "1", ""],
        ["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "1", ""],
    ]
    content = make_csv(rows)
    parsed, _ = binance_import.parse_binance_csv(content)
    preview = binance_import.build_binance_preview(parsed, file_name="x.csv")
    assert len(preview["rows"]) == 2
    assert preview["binance"]["summary"]["duplicate_candidate_rows"] == 2
    assert parsed.rows[0].source_event_candidate_key != parsed.rows[1].source_event_candidate_key
    assert all(row["duplicate_kind"] == "content_candidate" for row in preview["rows"])
    assert preview["binance"]["summary"]["unsupported"] == 0
    assert preview["binance"]["summary"]["error"] == 0


def test_invalid_format_limits_and_headers() -> None:
    with pytest.raises(PortfolioValidationError):
        binance_import.parse_binance_csv(b"foo,bar\n1,2\n")
    with pytest.raises(PortfolioValidationError):
        binance_import.parse_binance_csv(b"")
    big = b"User ID,Time,Account,Operation,Coin,Change,Remark\n" + b"x" * (
        binance_import.MAX_IMPORT_BYTES + 1
    )
    with pytest.raises(PortfolioValidationError):
        binance_import.parse_binance_csv(big)


# ---------------------------------------------------------------------------
# API preview: read-only, privacy, no provider call, IBKR route intact
# ---------------------------------------------------------------------------


def test_binance_preview_api_read_only_no_leak_no_network(
    import_context: tuple[TestClient, sessionmaker[Session], FakeProvider],
) -> None:
    client, factory, provider = import_context
    before = db_snapshot(factory)
    content = make_csv(
        [
            ["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "1", ""],
            [
                "2024-01-01 00:01:00",
                "Spot",
                "Thirdparty Wallet Transfer",
                "USDT",
                "-1",
                f"Ref - {SECRET_REF}",
            ],
        ]
    )
    response = preview_csv(client, content)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["broker"] == "Binance"
    assert body["format_type"] == "transaction_history"
    assert body["binance"]["stage1_read_only"] is False
    assert body["binance"]["commit_enabled"] is True
    assert body["plan_hash"] == body["binance"]["plan_hash"]
    assert body["currencies"] == ["USD"]
    assert body["summary"]["total"] == 2
    assert len(body["rows"]) == 2
    assert body["binance"]["source_timezone_hint"] == "UTC+3 (dosya adı)"
    assert body["binance"]["timezone_applied"] is False
    assert body["binance"]["classification_counts"]["REWARD"] == 1
    assert body["binance"]["classification_counts"]["ASSET_TRANSFER_OUT"] == 1
    raw_text = response.text
    assert SECRET_USER not in raw_text
    assert SECRET_REF not in raw_text
    assert "Ref - " not in raw_text
    assert db_snapshot(factory) == before
    assert provider.bar_requests == []
    assert provider.metadata_requests == []


def test_binance_commit_requires_matching_file_hash(
    import_context: tuple[TestClient, sessionmaker[Session], FakeProvider],
) -> None:
    client, factory, _provider = import_context
    before = db_snapshot(factory)
    content = make_csv([["2024-01-01 00:00:00", "Spot", "Cash Voucher", "USDT", "1", ""]])
    payload = {
        "file_hash": "0" * 64,
        "plan_hash": "0" * 64,
        "account_by_currency": {},
        "rows": [],
        "allow_duplicate_indexes": [],
    }
    response = client.post(
        f"{BASE}/import/commit",
        files={"file": ("binance.csv", content, "text/csv")},
        data={"payload": json.dumps(payload)},
    )
    assert response.status_code == 422
    assert "hash" in response.json()["detail"].lower()
    assert db_snapshot(factory) == before


# ---------------------------------------------------------------------------
# Real Binance CSV (local file only; never committed to Git).
def test_build_plan_is_idempotent_for_same_parsed_object() -> None:
    content = make_csv(
        [
            ["2024-01-01 00:00:00", "Spot", "Transaction Buy", "BTC", "0.01", ""],
            ["2024-01-01 00:00:00", "Spot", "Transaction Spend", "USDT", "-100", ""],
        ]
    )
    parsed, file_hash = binance_import.parse_binance_csv(content)
    before = [
        (
            row.status,
            row.ledger_effect,
            tuple(row.decision_codes),
            row.event_group_id,
            row.overlap_status,
        )
        for row in parsed.rows
    ]
    preview1, plan1 = binance_import.build_binance_plan(
        parsed,
        file_name="binance.csv",
        file_hash=file_hash,
        context={},
    )
    preview2, plan2 = binance_import.build_binance_plan(
        parsed,
        file_name="binance.csv",
        file_hash=file_hash,
        context={},
    )
    after = [
        (
            row.status,
            row.ledger_effect,
            tuple(row.decision_codes),
            row.event_group_id,
            row.overlap_status,
        )
        for row in parsed.rows
    ]
    assert before == after
    assert plan1["plan_hash"] == plan2["plan_hash"]
    assert preview1["summary"] == preview2["summary"]
    assert preview1["binance"]["opening_balances"] == preview2["binance"]["opening_balances"]


# Set BINANCE_REAL_CSV_PATH to the user's exported transaction history.
# ---------------------------------------------------------------------------

REAL_CSV = os.environ.get("BINANCE_REAL_CSV_PATH", "")


def _raw_csv_summary(
    path: Path,
) -> tuple[int, set[str], Counter[str], set[str], str, list[str]]:
    text_content = path.read_text(encoding="utf-8-sig")
    records = list(csv.reader(text_content.splitlines()))
    header = records[0]
    index = {name: i for i, name in enumerate(header)}
    data_rows = [row for row in records[1:] if len(row) > index["Operation"]]
    operations = {row[index["Operation"]] for row in data_rows}
    operation_counts = Counter(row[index["Operation"]] for row in data_rows)
    coins = {row[index["Coin"]] for row in data_rows if row[index["Coin"]]}
    user_id = data_rows[0][index["User ID"]] if data_rows else ""
    raw_refs = [
        row[index["Remark"]]
        for row in data_rows
        if row[index["Remark"]].startswith("Ref - ") or row[index["Remark"]].startswith("P_")
    ]
    return len(data_rows), operations, operation_counts, coins, user_id, raw_refs


@pytest.mark.skipif(
    not REAL_CSV or not Path(REAL_CSV).is_file(),
    reason="Gerçek Binance CSV yolu BINANCE_REAL_CSV_PATH ile verilmedi",
)
def test_real_binance_preview(
    import_context: tuple[TestClient, sessionmaker[Session], FakeProvider],
) -> None:
    client, factory, provider = import_context
    csv_path = Path(REAL_CSV)
    raw_bytes = csv_path.read_bytes()
    row_count, operations, operation_counts, coins, user_id, raw_refs = _raw_csv_summary(
        csv_path
    )
    expected_unsupported = sum(
        count
        for operation, count in operation_counts.items()
        if operation not in binance_import._OPERATION_SPECS  # noqa: SLF001
    )
    expected_rewards = sum(
        count
        for operation, count in operation_counts.items()
        if operation in binance_import._REWARD_CATEGORIES  # noqa: SLF001
    )
    expected_small_assets = operation_counts.get("Small Assets Exchange BNB", 0) // 2
    before = db_snapshot(factory)
    response = preview_csv(client, raw_bytes, filename=csv_path.name)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["broker"] == "Binance"
    assert body["summary"]["total"] == row_count
    assert len(body["rows"]) == row_count
    assert body["binance"]["summary"]["operation_count"] == len(operations)
    assert body["binance"]["summary"]["coin_count"] == len(coins)
    assert body["binance"]["summary"]["error"] == 0
    assert body["binance"]["summary"]["unsupported"] == expected_unsupported
    assert sum(body["binance"]["classification_counts"].values()) == row_count
    assert sum(body["binance"]["status_counts"].values()) == row_count
    decision_codes = {item["decision_code"] for item in body["binance"]["decision_items"]}
    assert {
        "convert_pairing_ambiguous",
        "convert_valuation_not_1to1",
        "token_migration_confirmation_required",
        "transfer_counterparty_decision_required",
        "reward_valuation_required",
    } <= decision_codes
    assert "dual_savings_confirmation_required" not in decision_codes
    assert body["binance"]["source_timezone_hint"] == "UTC+3 (dosya adı)"
    assert body["binance"]["timezone_applied"] is False
    assert body["binance"]["stage1_read_only"] is False
    assert body["binance"]["commit_enabled"] is True
    assert body["plan_hash"] == body["binance"]["plan_hash"]
    assert body["binance"]["summary"]["small_asset_exchange_events"] == expected_small_assets
    assert body["binance"]["summary"]["small_asset_unknown_value"] == expected_small_assets
    assert body["binance"]["summary"]["reward_events"] == expected_rewards
    assert body["binance"]["summary"]["reward_valuation_required"] == expected_rewards
    expected_di_rows = operation_counts.get(
        "Dual Investment - Subscription", 0
    ) + operation_counts.get("Dual Investment - Settlement", 0)
    expected_ds_rows = operation_counts.get("Dual Savings Settlement", 0)
    assert (
        body["binance"]["classification_counts"].get("DUAL_INVESTMENT_PENDING", 0)
        == expected_di_rows
    )
    assert (
        body["binance"]["classification_counts"].get("DUAL_SAVINGS_PENDING", 0)
        == expected_ds_rows
    )
    assert body["binance"]["summary"]["pending_rows"] == expected_di_rows + expected_ds_rows
    assert body["binance"]["summary"]["candidate_pending_events"] == 30
    assert body["binance"]["summary"]["unresolved_pending_events"] == 3
    assert body["binance"]["summary"]["pending_rows"] == 96
    binance_summary = body["binance"]["summary"]
    auto_pending = body["binance"]["auto_pending_summary"]
    pending_summary = body["binance"]["pending_summary"]
    assert binance_summary["di_ds_pending_rows"] == 96
    assert binance_summary["di_ds_candidate_events"] == 30
    assert binance_summary["di_ds_unresolved_events"] == 3
    assert binance_summary["new_pending_source_rows"] == auto_pending["pending_rows"] == 5009
    assert binance_summary["already_pending_source_rows"] == 0
    assert binance_summary["partial_new_pending_source_rows"] == 0
    assert (
        binance_summary["total_pending_source_rows"]
        == binance_summary["new_pending_source_rows"]
        + binance_summary["already_pending_source_rows"]
    )
    assert binance_summary["total_pending_events"] == (
        auto_pending["pending_events"] + auto_pending["opening_balance_pending"]
    )
    assert binance_summary["new_pending_event_count"] == binance_summary["total_pending_events"]
    assert binance_summary["already_pending_event_count"] == 0
    assert pending_summary["total_pending_source_rows"] == 5009
    assert pending_summary["new_pending_source_rows"] == 5009
    assert pending_summary["partial_new_pending_source_rows"] == 0
    assert pending_summary["already_pending_source_rows"] == 0
    assert pending_summary["total_pending_events"] == binance_summary["total_pending_events"]
    assert body["binance"]["pending_summary"]["candidate_status"] == (
        "CANDIDATE_PENDING_MODEL_AND_MAPPING_DECISION"
    )
    assert body["binance"]["pending_summary"]["unresolved_status"] == "UNRESOLVED_DECISION"
    assert len(body["binance"]["pending_items"]) == 33
    assert body["binance"]["overlap"]["same_file_imported"] is False
    assert body["binance"]["summary"]["unsupported"] == 0
    if expected_unsupported:
        assert body["binance"]["commit_blocked_reasons"]
    response_text = response.text
    if user_id:
        assert user_id not in response_text
    assert "Ref - " not in response_text
    for raw_ref in raw_refs:
        assert raw_ref not in response_text
    assert db_snapshot(factory) == before
    assert db_snapshot(factory)["integrity"] == "ok"
    assert provider.bar_requests == []
    assert provider.metadata_requests == []
