"""Bulk import service and adapter registry tests (isolated SQLite only)."""

from __future__ import annotations

import time
import tracemalloc
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    ImportBatch,
    ImportSourceRow,
    Instrument,
    PortfolioAccount,
    PortfolioTransaction,
)
from app.services import import_adapters, import_audit, portfolio_bulk
from app.services import portfolio as portfolio_service
from app.services.binance_import import BinanceImportError
from app.services.broker_import import BrokerImportError
from app.services.portfolio import (
    PortfolioConflictError,
    PortfolioValidationError,
    TransactionInput,
    _compute_fingerprint,
)

BASE_TIME = datetime(2026, 1, 1, 10, 0, 0)


def _references(factory: sessionmaker[Session]) -> tuple[int, int]:
    with factory() as session:
        account = PortfolioAccount(
            name="Bulk USD",
            broker="Test",
            currency="USD",
            account_type="broker",
            is_active=True,
        )
        instrument = Instrument(
            symbol="BULK",
            exchange="TEST",
            currency="USD",
            asset_type="equity",
            name="Bulk Asset",
            timezone="America/New_York",
            is_active=True,
        )
        session.add_all([account, instrument])
        session.commit()
        return account.id, instrument.id


def _buy_input(
    account_id: int,
    instrument_id: int,
    *,
    offset_seconds: int = 0,
    quantity: str = "1",
    price: str = "10",
    note: str | None = None,
) -> TransactionInput:
    return TransactionInput(
        account_id=account_id,
        transaction_type="BUY",
        executed_at=BASE_TIME + timedelta(seconds=offset_seconds),
        quantity=Decimal(quantity),
        unit_price=Decimal(price),
        fee=Decimal("0"),
        currency="USD",
        fx_rate=Decimal("1"),
        instrument_id=instrument_id,
        note=note,
    )


def _plan(
    *candidates: portfolio_bulk.BulkTransactionCandidate,
    source_rows: list[dict] | None = None,
) -> portfolio_bulk.BulkImportPlan:
    rows = source_rows
    if rows is None:
        rows = [
            {
                "source_index": candidate.source_index,
                "status": "imported",
                "action": "imported",
                "ledger_effect": "transaction",
            }
            for candidate in candidates
        ]
    return portfolio_bulk.BulkImportPlan(
        broker="IBKR",
        format_type="activity_statement",
        file_hash="a" * 64,
        file_name="bulk.csv",
        file_size=100,
        total_rows=len(rows),
        skipped_count=0,
        summary={"by_type": {"BUY": len(candidates)}, "format_type": "activity_statement"},
        candidates=tuple(candidates),
        source_rows=tuple(rows),
    )


def _counts(factory: sessionmaker[Session]) -> tuple[int, int, int]:
    with factory() as session:
        return (
            session.scalar(select(func.count()).select_from(PortfolioTransaction)) or 0,
            session.scalar(select(func.count()).select_from(ImportBatch)) or 0,
            session.scalar(select(func.count()).select_from(ImportSourceRow)) or 0,
        )


def test_bulk_import_success_replays_once_and_keeps_writes_uncommitted_until_caller(
    migrated_database: tuple[sessionmaker[Session], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory, _url = migrated_database
    account_id, instrument_id = _references(factory)
    original_replay = portfolio_service._replay_ledger
    replay_calls = 0

    def replay_spy(*args, **kwargs):
        nonlocal replay_calls
        replay_calls += 1
        return original_replay(*args, **kwargs)

    monkeypatch.setattr(portfolio_service, "_replay_ledger", replay_spy)

    with factory() as session:
        flushes = 0

        def on_flush(_session, _flush_context) -> None:
            nonlocal flushes
            flushes += 1

        event.listen(session, "after_flush", on_flush)
        plan = _plan(
            portfolio_bulk.BulkTransactionCandidate(1, _buy_input(account_id, instrument_id)),
            portfolio_bulk.BulkTransactionCandidate(
                2, _buy_input(account_id, instrument_id, offset_seconds=1, quantity="2")
            ),
        )
        with (
            patch.object(Session, "commit", side_effect=AssertionError("commit called")),
            patch.object(Session, "rollback", side_effect=AssertionError("rollback called")),
        ):
            result = portfolio_bulk.commit_import_plan(session, plan)

        assert result.created_by_index == {1: result.created_ids[0], 2: result.created_ids[1]}
        assert len(result.created_ids) == 2
        assert replay_calls == 1
        assert flushes == 3
        assert _counts(factory) == (0, 0, 0)
        assert session.scalar(select(func.count()).select_from(ImportBatch)) == 1
        assert session.scalar(select(func.count()).select_from(ImportSourceRow)) == 2
        session.commit()

    assert _counts(factory) == (2, 1, 2)
    with factory() as session:
        batch = session.scalar(select(ImportBatch))
        assert batch is not None
        assert batch.created_count == 2
        rows = session.scalars(select(ImportSourceRow).order_by(ImportSourceRow.source_index)).all()
        assert [row.transaction_id for row in rows] == list(result.created_ids)


def test_bulk_empty_import_creates_only_audit_and_replays_once(
    migrated_database: tuple[sessionmaker[Session], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory, _url = migrated_database
    _references(factory)
    replay_calls = 0
    original_replay = portfolio_service._replay_ledger

    def replay_spy(*args, **kwargs):
        nonlocal replay_calls
        replay_calls += 1
        return original_replay(*args, **kwargs)

    monkeypatch.setattr(portfolio_service, "_replay_ledger", replay_spy)
    with factory() as session:
        plan = _plan(
            source_rows=[
                {
                    "source_index": 1,
                    "status": "skipped",
                    "action": "skipped",
                    "ledger_effect": "none",
                }
            ]
        )
        result = portfolio_bulk.commit_import_plan(session, plan)
        assert result.created_ids == ()
        assert replay_calls == 1
        assert session.scalar(select(func.count()).select_from(ImportBatch)) == 1
        assert session.scalar(select(func.count()).select_from(ImportSourceRow)) == 1
        session.commit()

    assert _counts(factory) == (0, 1, 1)


def test_bulk_duplicate_existing_and_within_batch_fail_without_writes(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _url = migrated_database
    account_id, instrument_id = _references(factory)
    with factory() as session:
        portfolio_service.create_transaction(session, _buy_input(account_id, instrument_id))
        session.commit()

    with factory() as session:
        duplicate_plan = _plan(
            portfolio_bulk.BulkTransactionCandidate(1, _buy_input(account_id, instrument_id))
        )
        with pytest.raises(PortfolioConflictError, match="Satır 1:.*mükerrer"):
            portfolio_bulk.commit_import_plan(session, duplicate_plan)
        session.rollback()
    assert _counts(factory) == (1, 0, 0)

    with factory() as session:
        duplicate_input = _buy_input(account_id, instrument_id, offset_seconds=5)
        intra_batch = _plan(
            portfolio_bulk.BulkTransactionCandidate(1, duplicate_input),
            portfolio_bulk.BulkTransactionCandidate(2, duplicate_input),
        )
        with pytest.raises(PortfolioConflictError, match="Satır 2:.*mükerrer"):
            portfolio_bulk.commit_import_plan(session, intra_batch)
        session.rollback()
    assert _counts(factory) == (1, 0, 0)


def test_bulk_partial_duplicate_with_explicit_allow_succeeds(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _url = migrated_database
    account_id, instrument_id = _references(factory)
    with factory() as session:
        portfolio_service.create_transaction(session, _buy_input(account_id, instrument_id))
        session.commit()

    with factory() as session:
        plan = _plan(
            portfolio_bulk.BulkTransactionCandidate(
                1, _buy_input(account_id, instrument_id), allow_duplicate=True
            ),
            portfolio_bulk.BulkTransactionCandidate(
                2, _buy_input(account_id, instrument_id, offset_seconds=10)
            ),
        )
        result = portfolio_bulk.commit_import_plan(session, plan)
        assert len(result.created_ids) == 2
        session.commit()
    assert _counts(factory) == (3, 1, 2)


def test_bulk_single_validation_error_rejects_entire_import_before_dml(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _url = migrated_database
    account_id, instrument_id = _references(factory)
    with factory() as session:
        flushes = 0

        def on_flush(_session, _flush_context) -> None:
            nonlocal flushes
            flushes += 1

        event.listen(session, "after_flush", on_flush)
        plan = _plan(
            portfolio_bulk.BulkTransactionCandidate(1, _buy_input(account_id, instrument_id)),
            portfolio_bulk.BulkTransactionCandidate(
                2,
                TransactionInput(
                    account_id=account_id,
                    transaction_type="SELL",
                    executed_at=BASE_TIME + timedelta(seconds=1),
                    quantity=Decimal("5"),
                    unit_price=Decimal("10"),
                    fee=Decimal("0"),
                    currency="USD",
                    fx_rate=Decimal("1"),
                    instrument_id=instrument_id,
                ),
            ),
        )
        with pytest.raises(PortfolioValidationError, match="Satış miktarı"):
            portfolio_bulk.commit_import_plan(session, plan)
        assert flushes == 0
        assert session.scalar(select(func.count()).select_from(ImportBatch)) == 0
        assert session.scalar(select(func.count()).select_from(PortfolioTransaction)) == 0
        session.rollback()
    assert _counts(factory) == (0, 0, 0)


def test_bulk_audit_failure_rolls_back_transactions_and_batch_on_caller_rollback(
    migrated_database: tuple[sessionmaker[Session], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory, _url = migrated_database
    account_id, instrument_id = _references(factory)

    def fail_source_rows(*_args, **_kwargs):
        raise IntegrityError("insert", {}, Exception("audit constraint"))

    monkeypatch.setattr(import_audit, "add_import_source_rows", fail_source_rows)
    with factory() as session:
        plan = _plan(
            portfolio_bulk.BulkTransactionCandidate(1, _buy_input(account_id, instrument_id))
        )
        with pytest.raises(IntegrityError):
            portfolio_bulk.commit_import_plan(session, plan)
        # The service does not roll back; the caller owns the transaction.
        session.rollback()
    assert _counts(factory) == (0, 0, 0)


def test_fingerprint_golden_vectors_remain_stable() -> None:
    common = {
        "account_id": 1,
        "executed_at": datetime(2026, 6, 1, 10, 0, 0),
        "quantity": Decimal("2"),
        "unit_price": Decimal("100"),
        "fee": Decimal("5"),
        "currency": "USD",
        "fx_rate": Decimal("32.5"),
        "instrument_id": 1,
        "manual_asset_id": None,
        "transfer_account_id": None,
    }
    assert (
        _compute_fingerprint(transaction_type="BUY", **common)
        == "ffda7f81f3608a7c0afd0470040d5b5daf99c06a6ea78e1003ef5d0bb653307e"
    )
    assert (
        _compute_fingerprint(transaction_type="SELL", **common)
        == "5d11a9360aa717f67ef3e050cb3edaec1f7f47ce0ba92b8620f7a3c90d4e0596"
    )
    assert (
        _compute_fingerprint(
            account_id=1,
            transaction_type="TRANSFER",
            executed_at=datetime(2026, 6, 1, 10, 0, 0),
            quantity=Decimal("100"),
            unit_price=Decimal("1"),
            fee=Decimal("0"),
            currency="USD",
            fx_rate=Decimal("32.5"),
            instrument_id=None,
            manual_asset_id=None,
            transfer_account_id=2,
        )
        == "c0dd2df24bfa1da4c30278c2a3fb774692c4cfb4c32f22bccbd4d6caa2a40eec"
    )
    assert (
        _compute_fingerprint(
            account_id=1,
            transaction_type="REWARD",
            executed_at=datetime(2026, 6, 2, 10, 0, 0),
            quantity=Decimal("0.5"),
            unit_price=Decimal("0"),
            fee=Decimal("0"),
            currency="USD",
            fx_rate=Decimal("1"),
            instrument_id=3,
            manual_asset_id=None,
            transfer_account_id=None,
            total_value=Decimal("0"),
            valuation_method="zero_cost",
        )
        == "79345146b3a5f7afaf23e71036bccb14627e0436aad41e03706b38f8cabf8aa6"
    )


def test_bulk_stores_the_legacy_fingerprint_vector(
    migrated_database: tuple[sessionmaker[Session], str],
) -> None:
    factory, _url = migrated_database
    with factory() as session:
        account = PortfolioAccount(
            name="Bulk TRY",
            broker="Test",
            currency="TRY",
            account_type="broker",
            is_active=True,
        )
        instrument = Instrument(
            symbol="BULKUSD",
            exchange="TEST",
            currency="USD",
            asset_type="equity",
            name="Bulk USD Asset",
            timezone="America/New_York",
            is_active=True,
        )
        session.add_all([account, instrument])
        session.commit()
        account_id, instrument_id = account.id, instrument.id
    assert (account_id, instrument_id) == (1, 1)
    payload = TransactionInput(
        account_id=account_id,
        transaction_type="BUY",
        executed_at=datetime(2026, 6, 1, 10, 0, 0),
        quantity=Decimal("2"),
        unit_price=Decimal("100"),
        fee=Decimal("5"),
        currency="USD",
        fx_rate=Decimal("32.5"),
        instrument_id=instrument_id,
    )
    with factory() as session:
        result = portfolio_bulk.commit_import_plan(
            session,
            _plan(portfolio_bulk.BulkTransactionCandidate(1, payload)),
        )
        session.commit()
        stored = session.get(PortfolioTransaction, result.created_ids[0])
        assert stored is not None
        assert (
            stored.fingerprint == "ffda7f81f3608a7c0afd0470040d5b5daf99c06a6ea78e1003ef5d0bb653307e"
        )


def test_adapter_registry_detects_binance_and_rejects_unknown_provider() -> None:
    binance = (
        b"User ID,Time,Account,Operation,Coin,Change,Remark\n"
        b"12345,2026-01-01 10:00:00,Spot,Transaction Buy,BTC,1,\n"
    )
    parsed = import_adapters.parse_import(binance)
    assert parsed.adapter is import_adapters.BINANCE_ADAPTER
    assert parsed.adapter.broker == "BINANCE"
    assert parsed.adapter.commit_enabled is False
    with pytest.raises(BinanceImportError, match="salt okunur"):
        parsed.adapter.ensure_committable()

    with pytest.raises(BrokerImportError, match="formatı tanınmadı"):
        import_adapters.parse_import(b"col1,col2\nvalue1,value2\n")


def test_bulk_5484_candidates_replays_once_and_uses_bounded_flushes(
    migrated_database: tuple[sessionmaker[Session], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory, _url = migrated_database
    account_id, instrument_id = _references(factory)
    original_replay = portfolio_service._replay_ledger
    replay_calls = 0

    def replay_spy(*args, **kwargs):
        nonlocal replay_calls
        replay_calls += 1
        return original_replay(*args, **kwargs)

    monkeypatch.setattr(portfolio_service, "_replay_ledger", replay_spy)
    candidates = tuple(
        portfolio_bulk.BulkTransactionCandidate(
            source_index=index,
            payload=_buy_input(account_id, instrument_id, offset_seconds=index),
        )
        for index in range(1, 5485)
    )
    rows = tuple(
        {
            "source_index": index,
            "status": "imported",
            "action": "imported",
            "ledger_effect": "transaction",
        }
        for index in range(1, 5485)
    )
    plan = portfolio_bulk.BulkImportPlan(
        broker="IBKR",
        format_type="activity_statement",
        file_hash="b" * 64,
        file_name="bulk-5484.csv",
        file_size=1000,
        total_rows=5484,
        skipped_count=0,
        summary={"by_type": {"BUY": 5484}, "format_type": "activity_statement"},
        candidates=candidates,
        source_rows=rows,
    )
    with factory() as session:
        flushes = 0

        def on_flush(_session, _flush_context) -> None:
            nonlocal flushes
            flushes += 1

        event.listen(session, "after_flush", on_flush)
        tracemalloc.start()
        started = time.perf_counter()
        result = portfolio_bulk.commit_import_plan(session, plan)
        session.commit()
        elapsed = time.perf_counter() - started
        _current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        print(  # noqa: T201
            f"bulk_5484_elapsed_seconds={elapsed:.4f} peak_mb={peak / (1024 * 1024):.2f}"
        )

    assert len(result.created_ids) == 5484
    assert replay_calls == 1
    assert flushes == 3
    assert elapsed < 30.0
    assert peak < 256 * 1024 * 1024
    assert _counts(factory) == (5484, 1, 5484)
