"""M8.1 IBKR import tests (Activity Statement + Flex), isolated DB only."""

# ruff: noqa: E501 -- long CSV fixture lines mirror real IBKR headers verbatim

from __future__ import annotations

import json
import os
from collections.abc import Generator
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.models import ImportBatch, ImportSourceRow, Instrument, PortfolioTransaction
from app.main import create_app
from app.services import portfolio as portfolio_service
from app.services.broker_import import parse_broker_csv, parse_decimal
from app.services.instruments import seed_initial_instruments
from tests.support import FakeProvider

BASE = "/api/portfolio"

STATEMENT = """Statement,Header,Field Name,Field Value
Statement,Data,Base Currency,USD
Account Information,Header,Field Name,Field Value
Account Information,Data,Base Currency,USD
Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,Date/Time,Quantity,T. Price,C. Price,Proceeds,Comm/Fee,Basis,Realized P/L,MTM P/L,Code
Trades,Data,,Stocks,USD,AAPL,"2026-01-05, 10:30:00",10,100,101,-1000,-1,1001,0,10,O
Trades,Data,,Stocks,USD,AAPL,"2026-01-06, 11:00:00",10,120,119,-1200,-1,1201,0,-10,O
Trades,Data,,Stocks,USD,AAPL,"2026-02-01, 09:30:00",-5,150,151,750,-1,555,194,5,O;C
Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,Date/Time,Quantity,T. Price,,Proceeds,Comm in USD,,,MTM in USD,Code
Trades,Data,,Forex,TRY,USD.TRY,"2026-01-02, 09:00:00",400,40,,-16000,-2,,,0,
Deposits & Withdrawals,Header,Currency,Settle Date,Description,Amount
Deposits & Withdrawals,Data,TRY,2026-01-01,EFT Deposit,20000
Deposits & Withdrawals,Data,TRY,2026-01-02,EFT Deposit,40000
Deposits & Withdrawals,Data,Total,,Total,60000
Deposits & Withdrawals,Data,Total in USD,,,1500
Dividends,Header,Currency,Date,Description,Amount
Dividends,Data,USD,2026-03-01,AAPL(US0378331005) Cash Dividend USD 0.30 per Share,3
Dividends,Data,Total,,,3
Withholding Tax,Header,Currency,Date,Description,Amount
Withholding Tax,Data,USD,2026-03-01,AAPL(US0378331005) Cash Dividend (Withholding Tax),-0.45
Open Positions,Header,DataDiscriminator,Asset Category,Currency,Symbol,Quantity,Mult,Cost Price,Cost Basis,Close Price,Value,Unrealized P/L,Code
Open Positions,Data,,Stocks,USD,AAPL,15,1,110.1,1651.5,160,2400,748.5,
Cash Report,Header,Currency Summary,Currency,Total,Securities,Futures,
Cash Report,Data,Ending Cash,TRY,44000,44000,0,
Cash Report,Data,Ending Cash,USD,-1052.45,-1052.45,0,
Financial Instrument Information,Header,Asset Category,Symbol,Description,Conid,Security ID,Underlying,Listing Exch,Multiplier,Type,Code
Financial Instrument Information,Data,Stocks,AAPL,APPLE INC,999,US0378331005,,NASDAQ,1,Common Stock,
Change in Dividend Accruals,Header,Asset Category,Currency,Symbol,Date,Ex Date,Pay Date,Quantity,Tax,Fee,Gross Rate,Gross Amount,Net Amount,Code
Change in Dividend Accruals,Data,Stocks,USD,AAPL,2026-02-28,2026-03-01,2026-03-02,10,0,0,0.30,3,3,Po
"""

FLEX_TRADES = (
    "tradeID;accountId;currency;fxRateOfTrade;assetCategory;symbol;description;"
    "quantity;tradePrice;tradeDate;commission;proceeds;realizedPL\n"
    "1;U1;EUR;1.08;ETF;VWCE;VWCE;10;100;2026-01-05;-1.5;-1000;0\n"
    "2;U1;EUR;1.09;ETF;VWCE;VWCE;-4;110;2026-02-01;-1.5;440;36\n"
)


@pytest.fixture()
def import_context(
    migrated_database: tuple[sessionmaker[Session], str],
) -> Generator[tuple[TestClient, sessionmaker[Session], dict[str, int]], None, None]:
    factory, url = migrated_database
    with factory() as session:
        seed_initial_instruments(session)
        ids = {
            instrument.symbol: instrument.id
            for instrument in session.scalars(select(Instrument)).all()
        }
    settings = Settings(
        _env_file=None,
        app_env="test",
        log_level="INFO",
        database_url=url,
        gemini_api_key=None,
    )
    app = create_app(settings=settings, market_data_provider=FakeProvider(bars=[]))
    with TestClient(app) as client:
        yield client, factory, ids


def make_account(client: TestClient, name: str, currency: str) -> dict:
    response = client.post(f"{BASE}/accounts", json={"name": name, "currency": currency})
    assert response.status_code == 201, response.text
    return response.json()


def preview(client: TestClient, content: str, filename: str = "ibkr.csv") -> dict:
    response = client.post(
        f"{BASE}/import/preview",
        files={"file": (filename, content.encode("utf-8"), "text/csv")},
    )
    assert response.status_code == 200, response.text
    return response.json()


def commit(
    client: TestClient,
    content: str,
    payload: dict,
    filename: str = "ibkr.csv",
):
    return client.post(
        f"{BASE}/import/commit",
        files={"file": (filename, content.encode("utf-8"), "text/csv")},
        data={"payload": json.dumps(payload)},
    )


def decisions_for(preview_data: dict, overrides: dict[int, dict] | None = None) -> list[dict]:
    overrides = overrides or {}
    rows = []
    for row in preview_data["rows"]:
        if row["status"] != "ready":
            continue
        item: dict = {"index": row["index"], "include": True}
        item.update(overrides.get(row["index"], {}))
        rows.append(item)
    return rows


def tx_count(factory: sessionmaker[Session]) -> int:
    with factory() as session:
        return session.scalar(select(func.count()).select_from(PortfolioTransaction)) or 0


# ---------------------------------------------------------------------------
# Parser units
# ---------------------------------------------------------------------------


def test_number_and_date_parsing_variants() -> None:
    assert parse_decimal("1,234.56") == Decimal("1234.56")
    assert parse_decimal("1.234,56") == Decimal("1234.56")
    assert parse_decimal("-1.234,56") == Decimal("-1234.56")
    assert parse_decimal("(1,234.56)") == Decimal("-1234.56")
    with pytest.raises(InvalidOperation):  # formula-like cells are rejected, never executed
        parse_decimal("=1+1")
    parsed, _hash = parse_broker_csv(STATEMENT.encode("utf-8"))
    assert parsed.format_type == "activity_statement"
    assert parsed.base_currency == "USD"
    assert parsed.open_positions[0]["symbol"] == "AAPL"
    assert parsed.cash_ending["TRY"] == Decimal("44000")
    transfer = next(r for r in parsed.rows if r.transaction_type == "TRANSFER")
    assert transfer.transfer_source_currency == "TRY"
    assert transfer.transfer_dest_currency == "USD"
    assert transfer.quantity == Decimal("16000")
    assert transfer.fx_rate_file == Decimal("0.025")
    assert transfer.fee == Decimal("2")
    assert len(parsed.rows) == 8  # Total satırları ve tahakkuk bölümü hariç
    flex, _ = parse_broker_csv(FLEX_TRADES.encode("utf-8"))
    assert flex.format_type == "flex"
    assert flex.rows[0].fx_rate_file == Decimal("1.08")
    assert flex.rows[1].transaction_type == "SELL"


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------


def test_statement_preview_counts_unsupported_and_estimates(
    import_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _factory, _ids = import_context
    data = preview(client, STATEMENT)
    assert data["broker"] == "Interactive Brokers"
    assert data["format_type"] == "activity_statement"
    assert data["base_currency"] == "USD"
    summary = data["summary"]
    assert summary["total"] == 8
    assert summary["buy"] == 2
    assert summary["sell"] == 1
    assert summary["transfer"] == 1  # Forex USD.TRY -> tek TRANSFER
    assert summary["deposit"] == 2  # Total satırları atlanır
    assert summary["dividend"] == 1  # tahakkuk bölümü ayrıca aktarılmaz
    assert summary["fee"] == 1
    assert summary["unsupported"] == 0
    assert summary["duplicate_possible"] == 0
    assert data["open_positions"][0]["symbol"] == "AAPL"  # not imported as trades
    assert data["cash_ending_by_currency"] == {"TRY": 44000, "USD": -1052.45}
    transfer_row = next(r for r in data["rows"] if r["transaction_type"] == "TRANSFER")
    assert transfer_row["transfer_source_currency"] == "TRY"
    assert transfer_row["transfer_dest_currency"] == "USD"
    assert transfer_row["quantity"] == 16000
    assert transfer_row["fx_rate_file"] == pytest.approx(0.025)
    sell_row = next(r for r in data["rows"] if r["transaction_type"] == "SELL")
    assert sell_row["quantity"] == 5
    assert sell_row["fee"] == 1
    # WAC estimate: (1001 + 1201) / 20 = 110.1, remaining 15 after partial sell
    estimated = {p["symbol"]: p for p in data["estimated_positions"]}
    assert estimated["AAPL"]["quantity"] == 15
    assert estimated["AAPL"]["avg_cost"] == pytest.approx(110.1)
    # IBKR reported realized 194 vs WAC 198.5 -> method-difference warning, not hidden
    assert any("yöntem farkı" in w for w in data["reconciliation_warnings"])
    # Cash Report ending cash matches the simulation exactly in this fixture
    assert not any("Nakit mutabakat farkı" in w for w in data["reconciliation_warnings"])


def test_preview_rejects_non_csv_and_unknown_format(
    import_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
) -> None:
    client, _factory, _ids = import_context
    bad_ext = client.post(
        f"{BASE}/import/preview",
        files={"file": ("book.xlsx", b"not a csv", "text/csv")},
    )
    assert bad_ext.status_code == 422
    unknown = client.post(
        f"{BASE}/import/preview",
        files={"file": ("x.csv", b"foo,bar\n1,2\n", "text/csv")},
    )
    assert unknown.status_code == 422


# ---------------------------------------------------------------------------
# Commit
# ---------------------------------------------------------------------------


def test_statement_commit_wac_cash_and_second_import_zero_new(
    import_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
) -> None:
    client, factory, _ids = import_context
    usd_account = make_account(client, "IBKR USD", "USD")
    try_account = make_account(client, "IBKR TRY", "TRY")
    data = preview(client, STATEMENT)
    payload = {
        "file_hash": data["file_hash"],
        "account_by_currency": {"USD": usd_account["id"], "TRY": try_account["id"]},
        "rows": decisions_for(data),
    }
    response = commit(client, STATEMENT, payload)
    assert response.status_code == 200, response.text
    body = response.json()
    # IBKR commit response contract: exactly the pre-Stage-3.2 keys (no Binance null fields).
    assert set(body) == {
        "file_hash",
        "created_count",
        "created_ids",
        "by_type",
        "overview",
    }
    assert "pending_count" not in body
    assert "batch_status" not in body
    # 8 satır + forex komisyonunun ayrı FEE satırı
    assert body["created_count"] == 9
    assert body["by_type"] == {
        "BUY": 2,
        "SELL": 1,
        "TRANSFER": 1,
        "DEPOSIT": 2,
        "DIVIDEND": 1,
        "FEE": 2,
    }
    overview = body["overview"]
    position = overview["positions"][0]
    assert position["symbol"] == "AAPL"
    assert position["quantity"] == 15
    assert position["avg_cost"] == pytest.approx(110.1)
    assert position["realized_pnl"] == pytest.approx(198.5)
    cash = {a["currency"]: a["cash_balance"] for a in overview["accounts"]}
    # USD: +400 transfer -1001 -1201 +749 -2 forex fee +3 div -0.45 withholding = -1052.45
    assert cash["USD"] == pytest.approx(-1052.45)
    # TRY: 20000 + 40000 - 16000 transfer = 44000
    assert cash["TRY"] == pytest.approx(44000)
    assert tx_count(factory) == 9

    again = commit(client, STATEMENT, payload)
    assert again.status_code == 409
    assert tx_count(factory) == 9  # second import creates nothing new

    preview_after = preview(client, STATEMENT)
    assert preview_after["summary"]["duplicate_possible"] >= 1


def test_commit_hash_mismatch_creates_nothing(
    import_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
) -> None:
    client, factory, _ids = import_context
    account = make_account(client, "IBKR USD", "USD")
    data = preview(client, STATEMENT)
    payload = {
        "file_hash": "0" * 64,
        "account_by_currency": {"USD": account["id"]},
        "rows": decisions_for(data),
    }
    response = commit(client, STATEMENT, payload)
    assert response.status_code == 422
    assert tx_count(factory) == 0


def test_commit_rollback_on_invalid_sell(
    import_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
) -> None:
    client, factory, _ids = import_context
    usd_account = make_account(client, "IBKR USD", "USD")
    try_account = make_account(client, "IBKR TRY", "TRY")
    bad = STATEMENT.replace('",-5,150,151,750,', '",-99,150,151,14850,')
    assert bad != STATEMENT
    data = preview(client, bad)
    payload = {
        "file_hash": data["file_hash"],
        "account_by_currency": {"USD": usd_account["id"], "TRY": try_account["id"]},
        "rows": decisions_for(data),
    }
    response = commit(client, bad, payload)
    assert response.status_code == 422
    assert tx_count(factory) == 0  # atomic: no partial batch


def test_flex_cross_currency_commit_uses_file_fx(
    import_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
) -> None:
    client, factory, ids = import_context
    account = make_account(client, "IBKR USD", "USD")
    data = preview(client, FLEX_TRADES, filename="flex.csv")
    assert data["format_type"] == "flex"
    assert data["summary"]["buy"] == 1
    assert data["summary"]["sell"] == 1
    payload = {
        "file_hash": data["file_hash"],
        "account_by_currency": {"EUR": account["id"]},
        "rows": decisions_for(data),
    }
    response = commit(client, FLEX_TRADES, payload, filename="flex.csv")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created_count"] == 2
    position = body["overview"]["positions"][0]
    assert position["symbol"] == "VWCE"
    assert position["quantity"] == 6
    # avg cost (10*100+1.5)/10 = 100.15 preserved after partial sell
    assert position["avg_cost"] == pytest.approx(100.15)
    assert tx_count(factory) == 2


def test_excluded_rows_are_skipped_and_edits_applied(
    import_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
) -> None:
    client, factory, _ids = import_context
    usd_account = make_account(client, "IBKR USD", "USD")
    try_account = make_account(client, "IBKR TRY", "TRY")
    data = preview(client, STATEMENT)
    sell_index = next(r["index"] for r in data["rows"] if r["transaction_type"] == "SELL")
    payload = {
        "file_hash": data["file_hash"],
        "account_by_currency": {"USD": usd_account["id"], "TRY": try_account["id"]},
        "rows": decisions_for(data, {sell_index: {"include": False}}),
    }
    response = commit(client, STATEMENT, payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created_count"] == 8
    position = body["overview"]["positions"][0]
    assert position["quantity"] == 20  # sell excluded
    assert tx_count(factory) == 8


# ---------------------------------------------------------------------------
# Real IBKR Activity Statement (local file only; never committed to Git).
# Set IBKR_REAL_CSV_PATH to the user's exported statement to run.
# ---------------------------------------------------------------------------

REAL_CSV = os.environ.get("IBKR_REAL_CSV_PATH", "")


@pytest.mark.skipif(
    not REAL_CSV or not Path(REAL_CSV).is_file(),
    reason="Gerçek IBKR CSV yolu IBKR_REAL_CSV_PATH ile verilmedi",
)
def test_real_ibkr_statement_end_to_end(
    import_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
) -> None:
    client, factory, _ids = import_context
    content = Path(REAL_CSV).read_text(encoding="utf-8-sig")
    data = preview(client, content, filename="statement.csv")
    summary = data["summary"]
    assert summary["buy"] == 14
    assert summary["transfer"] == 30
    assert summary["deposit"] == 9
    assert summary["dividend"] == 2
    assert summary["total"] == 55
    # EQAC/FUSD/SMH(LSE) seed ile eşleşir; hata satırı kalmaz
    assert summary["error"] == 0
    smh_rows = [r for r in data["rows"] if r["symbol"] == "SMH"]
    assert smh_rows and not any("belirsiz" in w for w in smh_rows[0]["warnings"])
    assert smh_rows[0]["instrument_id"] is not None
    assert data["cash_ending_by_currency"]["TRY"] == pytest.approx(0)
    assert data["cash_ending_by_currency"]["USD"] == pytest.approx(73.924254947)
    # Tüm alışlar aktarılabilir olduğundan nakit mutabakatı da kapanır
    assert not any("Nakit mutabakat farkı (USD)" in w for w in data["reconciliation_warnings"])

    usd_account = make_account(client, "IBKR USD", "USD")
    try_account = make_account(client, "IBKR TRY", "TRY")
    forex_fee_rows = sum(
        1 for r in data["rows"] if r["transaction_type"] == "TRANSFER" and r["fee"] > 0
    )
    payload = {
        "file_hash": data["file_hash"],
        "account_by_currency": {"USD": usd_account["id"], "TRY": try_account["id"]},
        "rows": decisions_for(data),
        # Aynı imzalı AFx bacakları önizlemede duplicate_possible işaretlenir;
        # gerçek dosyada mevcutlar ve açık onayla aktarılırlar.
        "allow_duplicate_indexes": [
            r["index"] for r in data["rows"] if r.get("duplicate_possible")
        ],
    }
    assert payload["allow_duplicate_indexes"], "beklenen duplicate_possible AFx satırları yok"
    response = commit(client, content, payload, filename="statement.csv")
    assert response.status_code == 200, response.text
    body = response.json()
    expected_created = 14 + 30 + forex_fee_rows + 9 + 2
    assert body["created_count"] == expected_created
    assert body["by_type"]["BUY"] == 14
    assert body["by_type"]["TRANSFER"] == 30
    assert body["by_type"]["DEPOSIT"] == 9
    assert body["by_type"]["DIVIDEND"] == 2
    assert body["by_type"].get("FEE", 0) == forex_fee_rows

    positions = {p["symbol"]: p for p in body["overview"]["positions"]}
    assert positions["VWRA"]["quantity"] == pytest.approx(9)
    assert positions["VWRA"]["avg_cost"] == pytest.approx(187.466516444, rel=1e-6)
    assert positions["VUAA"]["quantity"] == pytest.approx(8.3)
    assert positions["VUAA"]["avg_cost"] == pytest.approx(145.370361446, abs=0.001)
    assert positions["SMH"]["quantity"] == pytest.approx(2)
    assert positions["SMH"]["avg_cost"] == pytest.approx(122.89)
    assert positions["EQAC"]["quantity"] == pytest.approx(1)
    assert positions["EQAC"]["avg_cost"] == pytest.approx(519.000748, abs=0.001)
    assert positions["FUSD"]["quantity"] == pytest.approx(28)
    assert positions["FUSD"]["avg_cost"] == pytest.approx(13.458571429, abs=0.001)
    cash = {a["currency"]: a["cash_balance"] for a in body["overview"]["accounts"]}
    assert cash["TRY"] == pytest.approx(0, abs=0.01)
    # USD ending cash mutabık (IBKR yuvarlanmış Proceeds farkı ~0,0014 USD)
    assert cash["USD"] == pytest.approx(73.924254947, abs=0.02)

    again_payload = {**payload, "allow_duplicate_indexes": []}
    again = commit(client, content, again_payload, filename="statement.csv")
    assert again.status_code == 409
    assert tx_count(factory) == expected_created


def test_commit_persists_privacy_safe_import_audit_rows(
    import_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
) -> None:
    client, factory, _ids = import_context
    usd_account = make_account(client, "IBKR USD", "USD")
    try_account = make_account(client, "IBKR TRY", "TRY")
    data = preview(client, STATEMENT, filename="ibkr-safe.csv")
    payload = {
        "file_hash": data["file_hash"],
        "account_by_currency": {"USD": usd_account["id"], "TRY": try_account["id"]},
        "rows": decisions_for(data),
    }
    response = commit(client, STATEMENT, payload, filename="ibkr-safe.csv")
    assert response.status_code == 200, response.text

    with factory() as session:
        batches = session.scalars(select(ImportBatch)).all()
        rows = session.scalars(select(ImportSourceRow).order_by(ImportSourceRow.source_index)).all()
        assert len(batches) == 1
        batch = batches[0]
        assert batch.broker == "IBKR"
        assert batch.format_type == "activity_statement"
        assert batch.file_hash == data["file_hash"]
        assert batch.file_name == "ibkr-safe.csv"
        assert batch.status == "committed"
        assert batch.total_rows == len(rows) == 8
        assert batch.created_count == 9
        assert batch.skipped_count == 0
        assert batch.error_count == 0
        assert batch.summary_json["by_type"]["BUY"] == 2
        assert len({row.source_index for row in rows}) == len(rows)
        assert all(row.action == "imported" for row in rows)
        assert all(row.transaction_id is not None for row in rows)
        text_values = " ".join(
            str(value)
            for row in rows
            for value in (
                row.source_account,
                row.operation,
                row.coin,
                row.change_text,
                row.remark_masked,
                row.source_ref_hash,
                row.classification,
                row.ledger_effect,
                row.decision_codes,
                row.warnings,
                row.errors,
                row.source_event_candidate_key,
                row.event_group_id,
                row.duplicate_kind,
            )
            if value is not None
        )
        assert "Statement,Header" not in text_values
        assert "Cash Report" not in text_values
        assert "US0378331005" not in text_values
        assert "ibkr-safe.csv" not in text_values


def test_failed_commit_creates_no_import_audit_rows(
    import_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
) -> None:
    client, factory, _ids = import_context
    usd_account = make_account(client, "IBKR USD", "USD")
    try_account = make_account(client, "IBKR TRY", "TRY")
    bad = STATEMENT.replace('",-5,150,151,750,', '",-99,150,151,14850,')
    data = preview(client, bad)
    payload = {
        "file_hash": data["file_hash"],
        "account_by_currency": {"USD": usd_account["id"], "TRY": try_account["id"]},
        "rows": decisions_for(data),
    }
    response = commit(client, bad, payload)
    assert response.status_code == 422
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(ImportBatch)) == 0
        assert session.scalar(select(func.count()).select_from(ImportSourceRow)) == 0


def test_commit_db_error_rolls_back_transactions_and_audit(
    import_context: tuple[TestClient, sessionmaker[Session], dict[str, int]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, factory, _ids = import_context
    usd_account = make_account(client, "IBKR DB Error USD", "USD")
    try_account = make_account(client, "IBKR DB Error TRY", "TRY")
    data = preview(client, STATEMENT, filename="ibkr-db-error.csv")
    payload = {
        "file_hash": data["file_hash"],
        "account_by_currency": {"USD": usd_account["id"], "TRY": try_account["id"]},
        "rows": decisions_for(data),
    }

    def fail_after_writes(*_args, **_kwargs):
        raise OperationalError("SELECT 1", {}, Exception("database is locked"))

    monkeypatch.setattr(portfolio_service, "build_portfolio_overview", fail_after_writes)
    response = commit(client, STATEMENT, payload, filename="ibkr-db-error.csv")
    assert response.status_code == 409, response.text
    assert "çakışması" in response.json()["detail"].lower()
    assert "tamamen geri alındı" in response.json()["detail"].lower()
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PortfolioTransaction)) == 0
        assert session.scalar(select(func.count()).select_from(ImportBatch)) == 0
        assert session.scalar(select(func.count()).select_from(ImportSourceRow)) == 0
