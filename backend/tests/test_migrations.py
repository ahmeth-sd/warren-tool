"""Tests for the Alembic bootstrap and empty baseline migration."""

import json
from collections.abc import Generator
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from alembic import command
from app.core.config import get_settings
from app.db.base import NAMING_CONVENTION, Base

BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture()
def alembic_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[Config, str], None, None]:
    """Point application settings at an isolated temporary SQLite database."""
    db_path = tmp_path / "migrations.db"
    url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    try:
        yield Config(str(BACKEND_DIR / "alembic.ini")), url
    finally:
        get_settings.cache_clear()


def _create_engine(url: str) -> Engine:
    return create_engine(url)


def test_base_metadata_uses_constraint_naming_convention() -> None:
    assert dict(Base.metadata.naming_convention) == NAMING_CONVENTION


def test_alembic_ini_has_no_database_url_or_secret() -> None:
    ini_text = (BACKEND_DIR / "alembic.ini").read_text(encoding="utf-8")

    assert "sqlalchemy.url" not in ini_text
    assert "://" not in ini_text


def test_full_schema_upgrade_and_downgrade(
    alembic_config: tuple[Config, str],
) -> None:
    config, url = alembic_config
    assert get_settings().database_url == url

    engine = _create_engine(url)
    try:
        command.upgrade(config, "head")

        assert set(inspect(engine).get_table_names()) == {
            "ai_reports",
            "alembic_version",
            "decision_entries",
            "decision_revisions",
            "fx_rates",
            "import_batches",
            "import_candidate_matches",
            "import_source_rows",
            "instrument_provider_mappings",
            "instruments",
            "investor_profile_revisions",
            "investor_settings",
            "manual_asset_valuations",
            "manual_assets",
            "ohlcv_bars",
            "portfolio_accounts",
            "portfolio_review_reports",
            "portfolio_transactions",
            "prompt_dismissals",
            "sync_states",
            "watchlist_items",
        }
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
        assert version == "0014_restrict_peg_assumption"

    finally:
        engine.dispose()

    command.downgrade(config, "base")

    engine = _create_engine(url)
    try:
        assert inspect(engine).get_table_names() == ["alembic_version"]
        with engine.connect() as connection:
            versions = connection.execute(text("SELECT version_num FROM alembic_version")).all()
        assert versions == []
    finally:
        engine.dispose()


def test_0004_migration_preserves_daily_weekly_and_supports_intraday_round_trip(
    alembic_config: tuple[Config, str],
) -> None:
    config, url = alembic_config
    command.upgrade(config, "0003_market_data_reports")

    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO instruments "
                    "(id, symbol, exchange, currency, asset_type, name, timezone, is_active) "
                    "VALUES (1, 'AAPL', 'NASDAQ', 'USD', 'equity', 'Apple Inc.', "
                    "'America/New_York', 1)"
                )
            )
            for timeframe, bar_date, close in (
                ("1d", "2024-01-02", 100.0),
                ("1wk", "2024-01-05", 101.0),
            ):
                connection.execute(
                    text(
                        "INSERT INTO ohlcv_bars "
                        "(instrument_id, timeframe, bar_date, open, high, low, close, "
                        "adj_close, volume, source_provider, fetched_at) VALUES "
                        "(:instrument_id, :timeframe, :bar_date, :open, :high, :low, "
                        ":close, :close, 1000000, 'yfinance', '2024-01-06 00:00:00')"
                    ),
                    {
                        "instrument_id": 1,
                        "timeframe": timeframe,
                        "bar_date": bar_date,
                        "open": close,
                        "high": close + 1.0,
                        "low": close - 1.0,
                        "close": close,
                    },
                )
    finally:
        engine.dispose()

    command.upgrade(config, "head")

    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            rows = connection.execute(
                text(
                    "SELECT timeframe, bar_date, bar_timestamp, close FROM ohlcv_bars "
                    "ORDER BY timeframe, bar_timestamp"
                )
            ).all()
            assert rows == [
                ("1d", "2024-01-02", "2024-01-02", 100.0),
                ("1wk", "2024-01-05", "2024-01-05", 101.0),
            ]
            connection.execute(
                text(
                    "INSERT INTO ohlcv_bars "
                    "(instrument_id, timeframe, bar_timestamp, bar_date, open, high, low, "
                    "close, adj_close, volume, source_provider, fetched_at) VALUES "
                    "(1, '1h', '2024-01-02T09:30:00-05:00', '2024-01-02', "
                    "100, 101, 99, 100.5, 100.5, 1000, 'yfinance', '2024-01-02 15:00:00')"
                )
            )
            count = connection.execute(text("SELECT COUNT(*) FROM ohlcv_bars")).scalar_one()
            assert count == 3
    finally:
        engine.dispose()

    command.downgrade(config, "0003_market_data_reports")

    engine = _create_engine(url)
    try:
        inspector = inspect(engine)
        assert "bar_timestamp" not in {
            column["name"] for column in inspector.get_columns("ohlcv_bars")
        }
        with engine.connect() as connection:
            rows = connection.execute(
                text("SELECT timeframe, bar_date, close FROM ohlcv_bars ORDER BY timeframe")
            ).all()
        assert rows == [("1d", "2024-01-02", 100.0), ("1wk", "2024-01-05", 101.0)]
    finally:
        engine.dispose()

    command.upgrade(config, "head")

    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            count = connection.execute(text("SELECT COUNT(*) FROM ohlcv_bars")).scalar_one()
        assert count == 2
    finally:
        engine.dispose()


def test_0005_portfolio_migration_round_trip_preserves_existing_data(
    alembic_config: tuple[Config, str],
) -> None:
    config, url = alembic_config
    command.upgrade(config, "0004_multi_timeframe_bars")

    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO instruments "
                    "(id, symbol, exchange, currency, asset_type, name, timezone, is_active) "
                    "VALUES (1, 'AAPL', 'NASDAQ', 'USD', 'equity', 'Apple Inc.', "
                    "'America/New_York', 1)"
                )
            )
    finally:
        engine.dispose()

    command.upgrade(config, "head")

    engine = _create_engine(url)
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert {
            "fx_rates",
            "manual_asset_valuations",
            "manual_assets",
            "portfolio_accounts",
            "portfolio_transactions",
        }.issubset(tables)
        transaction_columns = {
            column["name"] for column in inspector.get_columns("portfolio_transactions")
        }
        assert {
            "account_id",
            "transaction_type",
            "executed_at",
            "quantity",
            "unit_price",
            "fee",
            "currency",
            "fx_rate",
            "instrument_id",
            "manual_asset_id",
            "transfer_account_id",
            "fingerprint",
        }.issubset(transaction_columns)
        with engine.connect() as connection:
            symbols = connection.execute(text("SELECT symbol FROM instruments")).all()
        assert symbols == [("AAPL",)]
    finally:
        engine.dispose()

    command.downgrade(config, "0004_multi_timeframe_bars")

    engine = _create_engine(url)
    try:
        tables = set(inspect(engine).get_table_names())
        assert "fx_rates" not in tables
        assert "manual_asset_valuations" not in tables
        assert "manual_assets" not in tables
        assert "portfolio_accounts" not in tables
        assert "portfolio_transactions" not in tables
        with engine.connect() as connection:
            symbols = connection.execute(text("SELECT symbol FROM instruments")).all()
        assert symbols == [("AAPL",)]
    finally:
        engine.dispose()


def test_0006_investor_migration_round_trip_preserves_m8_data(
    alembic_config: tuple[Config, str],
) -> None:
    config, url = alembic_config
    command.upgrade(config, "0005_portfolio_ledger")

    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO instruments "
                    "(id, symbol, exchange, currency, asset_type, name, timezone, is_active) "
                    "VALUES (1, 'AAPL', 'NASDAQ', 'USD', 'equity', 'Apple Inc.', "
                    "'America/New_York', 1)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO portfolio_accounts "
                    "(id, name, broker, currency, account_type, is_active) "
                    "VALUES (1, 'Ana Hesap', NULL, 'USD', 'broker', 1)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO portfolio_transactions "
                    "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                    "fee, currency, fx_rate, instrument_id, note, fingerprint) "
                    "VALUES (1, 1, 'BUY', '2026-06-01 10:00:00', 100000000, 10000000000, "
                    "0, 'USD', 1, 1, 'seed', 'fp-1')"
                )
            )
    finally:
        engine.dispose()

    command.upgrade(config, "head")

    engine = _create_engine(url)
    try:
        tables = set(inspect(engine).get_table_names())
        assert {
            "investor_profile_revisions",
            "decision_entries",
            "decision_revisions",
            "investor_settings",
            "prompt_dismissals",
        }.issubset(tables)
        with engine.connect() as connection:
            count = connection.execute(
                text("SELECT COUNT(*) FROM portfolio_transactions")
            ).scalar_one()
            symbols = connection.execute(text("SELECT symbol FROM instruments")).all()
            triggers = connection.execute(
                text(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'trigger' AND name = 'trg_decision_entries_no_reopen'"
                )
            ).all()
        assert count == 1
        assert symbols == [("AAPL",)]
        assert triggers == [("trg_decision_entries_no_reopen",)]
    finally:
        engine.dispose()

    command.downgrade(config, "0005_portfolio_ledger")

    engine = _create_engine(url)
    try:
        tables = set(inspect(engine).get_table_names())
        assert "investor_profile_revisions" not in tables
        assert "decision_entries" not in tables
        assert "decision_revisions" not in tables
        assert "investor_settings" not in tables
        assert "prompt_dismissals" not in tables
        with engine.connect() as connection:
            count = connection.execute(
                text("SELECT COUNT(*) FROM portfolio_transactions")
            ).scalar_one()
            symbols = connection.execute(text("SELECT symbol FROM instruments")).all()
            triggers = connection.execute(
                text("SELECT name FROM sqlite_master WHERE type = 'trigger'")
            ).all()
        assert count == 1
        assert symbols == [("AAPL",)]
        assert triggers == []
    finally:
        engine.dispose()

    command.upgrade(config, "head")
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            count = connection.execute(
                text("SELECT COUNT(*) FROM portfolio_transactions")
            ).scalar_one()
        assert version == "0014_restrict_peg_assumption"
        assert count == 1
    finally:
        engine.dispose()


def test_0007_portfolio_review_migration_round_trip_preserves_existing_data(
    alembic_config: tuple[Config, str],
) -> None:
    config, url = alembic_config
    command.upgrade(config, "0006_investor_memory")

    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO instruments "
                    "(id, symbol, exchange, currency, asset_type, name, timezone, is_active) "
                    "VALUES (1, 'AAPL', 'NASDAQ', 'USD', 'equity', 'Apple Inc.', "
                    "'America/New_York', 1)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO portfolio_accounts "
                    "(id, name, broker, currency, account_type, is_active) "
                    "VALUES (1, 'Ana Hesap', NULL, 'USD', 'broker', 1)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO investor_profile_revisions "
                    "(id, version_no, risk_tolerance, investment_horizon, liquidity_need, "
                    "objectives, constraints, change_source, change_note) "
                    "VALUES (1, 1, 'moderate', 'long', 'low', NULL, NULL, 'manual_edit', NULL)"
                )
            )
    finally:
        engine.dispose()

    command.upgrade(config, "head")
    engine = _create_engine(url)
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert "portfolio_review_reports" in tables
        columns = {column["name"] for column in inspector.get_columns("portfolio_review_reports")}
        assert {
            "reporting_currency",
            "profile_revision_id",
            "decision_revision_ids",
            "included_optional_fields",
            "include_absolute_amounts",
            "payload_hash",
            "provider_name",
            "model_name",
            "prompt_version",
            "schema_version",
            "input_snapshot_json",
            "report_json",
            "report_markdown",
            "consent_confirmed_at",
        }.issubset(columns)
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            accounts = connection.execute(
                text("SELECT COUNT(*) FROM portfolio_accounts")
            ).scalar_one()
            profiles = connection.execute(
                text("SELECT COUNT(*) FROM investor_profile_revisions")
            ).scalar_one()
        assert version == "0014_restrict_peg_assumption"
        assert accounts == 1
        assert profiles == 1
    finally:
        engine.dispose()

    command.downgrade(config, "0006_investor_memory")
    engine = _create_engine(url)
    try:
        tables = set(inspect(engine).get_table_names())
        assert "portfolio_review_reports" not in tables
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            accounts = connection.execute(
                text("SELECT COUNT(*) FROM portfolio_accounts")
            ).scalar_one()
            profiles = connection.execute(
                text("SELECT COUNT(*) FROM investor_profile_revisions")
            ).scalar_one()
        assert version == "0006_investor_memory"
        assert accounts == 1
        assert profiles == 1
    finally:
        engine.dispose()

    command.upgrade(config, "head")
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            symbols = connection.execute(text("SELECT symbol FROM instruments")).all()
        assert version == "0014_restrict_peg_assumption"
        assert symbols == [("AAPL",)]
    finally:
        engine.dispose()


def test_alembic_uses_settings_instead_of_config_url(
    alembic_config: tuple[Config, str],
    tmp_path: Path,
) -> None:
    config, url = alembic_config
    assert get_settings().database_url == url

    decoy_path = tmp_path / "decoy.db"
    config.set_main_option("sqlalchemy.url", f"sqlite:///{decoy_path.as_posix()}")

    command.upgrade(config, "head")

    engine = _create_engine(url)
    try:
        assert "alembic_version" in inspect(engine).get_table_names()
    finally:
        engine.dispose()

    assert not decoy_path.exists()


def _seed_0007_ledger(url: str) -> None:
    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO instruments "
                    "(id, symbol, exchange, currency, asset_type, name, timezone, is_active) "
                    "VALUES (1, 'AAPL', 'NASDAQ', 'USD', 'equity', 'Apple Inc.', "
                    "'America/New_York', 1)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO portfolio_accounts "
                    "(id, name, broker, currency, account_type, is_active) "
                    "VALUES (1, 'Ana Hesap', NULL, 'USD', 'broker', 1)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO portfolio_transactions "
                    "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                    "fee, currency, fx_rate, instrument_id, note, fingerprint) "
                    "VALUES (1, 1, 'BUY', '2026-06-01 10:00:00', 100000000, 10000000000, "
                    "0, 'USD', 1, 1, 'seed', 'fp-1')"
                )
            )
    finally:
        engine.dispose()


def test_0008_migration_round_trip_preserves_old_data_and_schema(
    alembic_config: tuple[Config, str],
) -> None:
    config, url = alembic_config
    command.upgrade(config, "0007_portfolio_reviews")
    _seed_0007_ledger(url)

    command.upgrade(config, "0008_crypto_ledger_audit")
    engine = _create_engine(url)
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert {"import_batches", "import_source_rows"}.issubset(tables)
        tx_columns = {column["name"] for column in inspector.get_columns("portfolio_transactions")}
        assert {
            "secondary_instrument_id",
            "secondary_manual_asset_id",
            "secondary_quantity",
            "fee_instrument_id",
            "fee_manual_asset_id",
            "fee_quantity",
            "total_value",
            "valuation_method",
            "transfer_group_id",
        }.issubset(tx_columns)
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            instruments = connection.execute(text("SELECT symbol FROM instruments")).all()
            transactions = connection.execute(
                text("SELECT transaction_type, quantity, fingerprint FROM portfolio_transactions")
            ).all()
            fk_check = connection.execute(text("PRAGMA foreign_key_check")).all()
        assert version == "0008_crypto_ledger_audit"
        assert instruments == [("AAPL",)]
        assert transactions == [("BUY", 100000000, "fp-1")]
        assert fk_check == []
    finally:
        engine.dispose()

    command.downgrade(config, "0007_portfolio_reviews")
    engine = _create_engine(url)
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert "import_batches" not in tables
        assert "import_source_rows" not in tables
        tx_columns = {column["name"] for column in inspector.get_columns("portfolio_transactions")}
        assert "secondary_quantity" not in tx_columns
        assert "total_value" not in tx_columns
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            instruments = connection.execute(text("SELECT symbol FROM instruments")).all()
            transactions = connection.execute(
                text("SELECT transaction_type, quantity, fingerprint FROM portfolio_transactions")
            ).all()
            fk_check = connection.execute(text("PRAGMA foreign_key_check")).all()
        assert version == "0007_portfolio_reviews"
        assert instruments == [("AAPL",)]
        assert transactions == [("BUY", 100000000, "fp-1")]
        assert fk_check == []
    finally:
        engine.dispose()

    command.upgrade(config, "0008_crypto_ledger_audit")
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            transactions = connection.execute(
                text("SELECT transaction_type, quantity, fingerprint FROM portfolio_transactions")
            ).all()
        assert version == "0008_crypto_ledger_audit"
        assert transactions == [("BUY", 100000000, "fp-1")]
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "case",
    ["crypto_instrument", "new_transaction_fields", "import_batch", "import_source_row"],
)
def test_0008_downgrade_is_blocked_when_new_data_would_be_lost(
    alembic_config: tuple[Config, str],
    case: str,
) -> None:
    config, url = alembic_config
    command.upgrade(config, "0008_crypto_ledger_audit")
    _seed_0007_ledger(url)

    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            if case == "crypto_instrument":
                connection.execute(
                    text(
                        "INSERT INTO instruments "
                        "(id, symbol, exchange, currency, asset_type, name, timezone, is_active) "
                        "VALUES (2, 'BTC', 'CRYPTO', 'USD', 'crypto', 'Bitcoin', 'UTC', 1)"
                    )
                )
            elif case == "new_transaction_fields":
                connection.execute(
                    text(
                        "INSERT INTO portfolio_transactions "
                        "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                        "fee, currency, fx_rate, instrument_id, total_value, valuation_method, "
                        "note, fingerprint) "
                        "VALUES (2, 1, 'OPENING_BALANCE', '2026-06-02 10:00:00', "
                        "100000000, 0, 0, 'USD', 1, 1, 100000000, 'cost_basis', "
                        "'opening', 'fp-2')"
                    )
                )
            elif case == "import_batch":
                connection.execute(
                    text(
                        "INSERT INTO import_batches "
                        "(id, broker, format_type, file_hash, file_name, file_size, status, "
                        "total_rows, created_count, skipped_count, error_count, summary_json) "
                        "VALUES (1, 'IBKR', 'activity_statement', :hash, 'safe.csv', 10, "
                        "'committed', 1, 1, 0, 0, '{}')"
                    ),
                    {"hash": "a" * 64},
                )
            else:
                connection.execute(
                    text(
                        "INSERT INTO import_batches "
                        "(id, broker, format_type, file_hash, file_name, file_size, status, "
                        "total_rows, created_count, skipped_count, error_count, summary_json) "
                        "VALUES (1, 'IBKR', 'activity_statement', :hash, 'safe.csv', 10, "
                        "'committed', 1, 1, 0, 0, '{}')"
                    ),
                    {"hash": "b" * 64},
                )
                connection.execute(
                    text(
                        "INSERT INTO import_source_rows "
                        "(id, batch_id, source_index, status, decision_codes, warnings, errors, "
                        "action, transaction_id) "
                        "VALUES (1, 1, 0, 'imported', '[]', '[]', '[]', 'imported', 1)"
                    )
                )
    finally:
        engine.dispose()

    with pytest.raises(RuntimeError, match="0008 downgrade reddedildi"):
        command.downgrade(config, "0007_portfolio_reviews")

    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            fk_check = connection.execute(text("PRAGMA foreign_key_check")).all()
        assert version == "0008_crypto_ledger_audit"
        assert fk_check == []
    finally:
        engine.dispose()


def test_0008_schema_allows_unknown_opening_but_rejects_inconsistent_valuation(
    alembic_config: tuple[Config, str],
) -> None:
    config, url = alembic_config
    command.upgrade(config, "0008_crypto_ledger_audit")
    _seed_0007_ledger(url)

    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO portfolio_transactions "
                    "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                    "fee, currency, fx_rate, instrument_id, total_value, valuation_method, "
                    "note, fingerprint) "
                    "VALUES (2, 1, 'OPENING_BALANCE', '2026-06-02 10:00:00', 100000000, 0, "
                    "0, 'USD', 1, 1, NULL, NULL, 'unknown opening', 'fp-unknown')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO portfolio_transactions "
                    "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                    "fee, currency, fx_rate, instrument_id, total_value, valuation_method, "
                    "note, fingerprint) "
                    "VALUES (3, 1, 'OPENING_BALANCE', '2026-06-03 10:00:00', 100000000, 0, "
                    "0, 'USD', 1, 1, 0, 'cost_basis', 'zero cost opening', 'fp-zero')"
                )
            )
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO portfolio_transactions "
                    "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                    "fee, currency, fx_rate, instrument_id, total_value, valuation_method, "
                    "note, fingerprint) "
                    "VALUES (4, 1, 'OPENING_BALANCE', '2026-06-04 10:00:00', 100000000, 0, "
                    "0, 'USD', 1, 1, NULL, 'cost_basis', 'invalid', 'fp-invalid')"
                )
            )
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO portfolio_transactions "
                    "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                    "fee, currency, fx_rate, instrument_id, total_value, valuation_method, "
                    "note, fingerprint) "
                    "VALUES (5, 1, 'REWARD', '2026-06-05 10:00:00', 100000000, 0, "
                    "0, 'USD', 1, 1, NULL, 'zero_cost', 'invalid reward', 'fp-reward')"
                )
            )
        with engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT id, total_value, valuation_method FROM portfolio_transactions "
                    "WHERE id IN (2, 3) ORDER BY id"
                )
            ).all()
            fk_check = connection.execute(text("PRAGMA foreign_key_check")).all()
        assert rows == [(2, None, None), (3, 0, "cost_basis")]
        assert fk_check == []
    finally:
        engine.dispose()


def _transaction_snapshot(url: str) -> list[tuple]:
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            return connection.execute(
                text(
                    "SELECT id, account_id, transaction_type, quantity, unit_price, fee, "
                    "currency, fx_rate, instrument_id, note, fingerprint "
                    "FROM portfolio_transactions ORDER BY id"
                )
            ).all()
    finally:
        engine.dispose()


def _assert_0009_integrity(url: str) -> None:
    engine = _create_engine(url)
    try:
        indexes = {index["name"] for index in inspect(engine).get_indexes("portfolio_transactions")}
        with engine.connect() as connection:
            fk_check = connection.execute(text("PRAGMA foreign_key_check")).all()
            instruments = connection.execute(text("SELECT symbol FROM instruments")).all()
            accounts = connection.execute(
                text("SELECT id, name, currency FROM portfolio_accounts ORDER BY id")
            ).all()
        assert {
            "ix_portfolio_transactions_fingerprint",
            "ix_portfolio_transactions_account_executed",
            "ix_portfolio_transactions_executed_id",
            "ix_portfolio_transactions_transfer_group",
        }.issubset(indexes)
        assert fk_check == []
        assert instruments == [("AAPL",)]
        assert accounts == [(1, "Ana Hesap", "USD")]
    finally:
        engine.dispose()


def test_0009_transfer_chain_round_trip_preserves_data_indexes_and_fks(
    alembic_config: tuple[Config, str],
) -> None:
    config, url = alembic_config
    command.upgrade(config, "0007_portfolio_reviews")
    _seed_0007_ledger(url)
    expected = _transaction_snapshot(url)

    command.upgrade(config, "0008_crypto_ledger_audit")
    assert _transaction_snapshot(url) == expected
    command.upgrade(config, "0009_transfer_semantics")
    assert _transaction_snapshot(url) == expected
    _assert_0009_integrity(url)

    command.downgrade(config, "0008_crypto_ledger_audit")
    assert _transaction_snapshot(url) == expected
    _assert_0009_integrity(url)
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
        assert version == "0008_crypto_ledger_audit"
    finally:
        engine.dispose()

    command.upgrade(config, "0009_transfer_semantics")
    assert _transaction_snapshot(url) == expected
    _assert_0009_integrity(url)
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
        assert version == "0009_transfer_semantics"
    finally:
        engine.dispose()


def test_0009_upgrade_rejects_existing_asset_transfer_rows(
    alembic_config: tuple[Config, str],
) -> None:
    config, url = alembic_config
    command.upgrade(config, "0008_crypto_ledger_audit")
    _seed_0007_ledger(url)
    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO portfolio_transactions "
                    "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                    "fee, currency, fx_rate, instrument_id, transfer_group_id, fingerprint) "
                    "VALUES (2, 1, 'ASSET_TRANSFER_OUT', '2026-06-02 10:00:00', 100000000, "
                    "100000000, 0, 'USD', 1, 1, 'legacy-pair', 'fp-legacy-transfer')"
                )
            )
    finally:
        engine.dispose()

    with pytest.raises(RuntimeError, match="0009 upgrade reddedildi"):
        command.upgrade(config, "0009_transfer_semantics")

    snapshot = _transaction_snapshot(url)
    assert snapshot == [
        (1, 1, "BUY", 100000000, 10000000000, 0, "USD", 1, 1, "seed", "fp-1"),
        (
            2,
            1,
            "ASSET_TRANSFER_OUT",
            100000000,
            100000000,
            0,
            "USD",
            1,
            1,
            None,
            "fp-legacy-transfer",
        ),
    ]
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
        assert version == "0008_crypto_ledger_audit"
    finally:
        engine.dispose()


def test_0009_constraints_and_downgrade_guard_for_transfer_semantics(
    alembic_config: tuple[Config, str],
) -> None:
    config, url = alembic_config
    command.upgrade(config, "0009_transfer_semantics")
    _seed_0007_ledger(url)

    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO portfolio_transactions "
                    "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                    "fee, currency, fx_rate, instrument_id, total_value, valuation_method, "
                    "fingerprint) "
                    "VALUES (2, 1, 'EXTERNAL_TRANSFER_IN', '2026-06-02 10:00:00', 100000000, "
                    "100000000, 0, 'USD', 1, 1, 0, 'cost_basis', 'fp-external')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO portfolio_transactions "
                    "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                    "fee, currency, fx_rate, instrument_id, transfer_group_id, fingerprint) "
                    "VALUES (3, 1, 'TOKEN_MIGRATION_OUT', '2026-06-03 10:00:00', 100000000, "
                    "100000000, 0, 'USD', 1, 1, 'migration-1', 'fp-migration')"
                )
            )
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO portfolio_transactions "
                    "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                    "fee, currency, fx_rate, instrument_id, total_value, fingerprint) "
                    "VALUES (4, 1, 'EXTERNAL_TRANSFER_IN', '2026-06-04 10:00:00', 100000000, "
                    "100000000, 0, 'USD', 1, 1, 100000000, 'fp-bad-external')"
                )
            )
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO portfolio_transactions "
                    "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                    "fee, currency, fx_rate, instrument_id, transfer_group_id, fingerprint) "
                    "VALUES (5, 1, 'EXTERNAL_TRANSFER_OUT', '2026-06-05 10:00:00', 100000000, "
                    "100000000, 0, 'USD', 1, 1, 'forbidden-group', 'fp-bad-group')"
                )
            )
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO portfolio_transactions "
                    "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                    "fee, currency, fx_rate, instrument_id, transfer_group_id, total_value, "
                    "valuation_method, fingerprint) "
                    "VALUES (6, 1, 'TOKEN_MIGRATION_IN', '2026-06-06 10:00:00', 100000000, "
                    "100000000, 0, 'USD', 1, 1, 'migration-1', 0, 'cost_basis', 'fp-bad-mig')"
                )
            )
    finally:
        engine.dispose()

    with pytest.raises(RuntimeError, match="0009 downgrade reddedildi"):
        command.downgrade(config, "0008_crypto_ledger_audit")
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            count = connection.execute(
                text("SELECT COUNT(*) FROM portfolio_transactions")
            ).scalar_one()
        assert version == "0009_transfer_semantics"
        assert count == 3
    finally:
        engine.dispose()


def test_0010_round_trip_preserves_transactions_and_source_rows(
    alembic_config: tuple[Config, str],
) -> None:
    config, url = alembic_config
    command.upgrade(config, "0009_transfer_semantics")
    _seed_0007_ledger(url)
    expected = _transaction_snapshot(url)

    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO import_batches "
                    "(id, broker, format_type, file_hash, file_name, file_size, status, "
                    "total_rows, created_count, skipped_count, error_count, summary_json) "
                    "VALUES (1, 'BINANCE', 'transaction_history', :hash, 'safe.csv', 10, "
                    "'committed', 1, 1, 0, 0, '{}')"
                ),
                {"hash": "c" * 64},
            )
            connection.execute(
                text(
                    "INSERT INTO import_source_rows "
                    "(id, batch_id, source_index, status, decision_codes, warnings, errors, "
                    "action, transaction_id) "
                    "VALUES (1, 1, 1, 'imported', '[]', '[]', '[]', 'imported', 1)"
                )
            )
    finally:
        engine.dispose()

    command.upgrade(config, "0010_small_asset_exchange")
    assert _transaction_snapshot(url) == expected
    engine = _create_engine(url)
    try:
        indexes = {index["name"] for index in inspect(engine).get_indexes("portfolio_transactions")}
        source_indexes = {
            index["name"] for index in inspect(engine).get_indexes("import_source_rows")
        }
        with engine.connect() as connection:
            fk_check = connection.execute(text("PRAGMA foreign_key_check")).all()
            source = connection.execute(
                text(
                    "SELECT batch_id, source_index, action, transaction_id "
                    "FROM import_source_rows"
                )
            ).all()
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
        assert {
            "ix_portfolio_transactions_fingerprint",
            "ix_portfolio_transactions_account_executed",
            "ix_portfolio_transactions_executed_id",
            "ix_portfolio_transactions_transfer_group",
        }.issubset(indexes)
        assert {
            "ix_import_source_rows_batch_index",
            "ix_import_source_rows_transaction_id",
        }.issubset(source_indexes)
        assert source == [(1, 1, "imported", 1)]
        assert fk_check == []
        assert version == "0010_small_asset_exchange"
    finally:
        engine.dispose()

    command.downgrade(config, "0009_transfer_semantics")
    assert _transaction_snapshot(url) == expected
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            source = connection.execute(
                text(
                    "SELECT batch_id, source_index, action, transaction_id "
                    "FROM import_source_rows"
                )
            ).all()
        assert version == "0009_transfer_semantics"
        assert source == [(1, 1, "imported", 1)]
    finally:
        engine.dispose()

    command.upgrade(config, "0010_small_asset_exchange")
    assert _transaction_snapshot(url) == expected


def test_0010_small_asset_constraints_already_imported_and_downgrade_guards(
    alembic_config: tuple[Config, str],
) -> None:
    config, url = alembic_config
    command.upgrade(config, "0010_small_asset_exchange")
    _seed_0007_ledger(url)

    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO instruments "
                    "(id, symbol, exchange, currency, asset_type, name, timezone, is_active) "
                    "VALUES (2, 'BNB', 'CRYPTO', 'USD', 'crypto', 'BNB', 'UTC', 1)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO portfolio_transactions "
                    "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                    "fee, currency, fx_rate, instrument_id, secondary_instrument_id, "
                    "secondary_quantity, total_value, valuation_method, fingerprint) "
                    "VALUES (10, 1, 'SMALL_ASSET_EXCHANGE', '2026-06-10 10:00:00', "
                    "100000000, 100000000, 0, 'USD', 1, 1, 2, 50000000, NULL, NULL, "
                    "'fp-small-unknown')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO portfolio_transactions "
                    "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                    "fee, currency, fx_rate, instrument_id, secondary_instrument_id, "
                    "secondary_quantity, total_value, valuation_method, fingerprint) "
                    "VALUES (11, 1, 'SMALL_ASSET_EXCHANGE', '2026-06-11 10:00:00', "
                    "100000000, 100000000, 0, 'USD', 1, 1, 2, 50000000, 12000000000, "
                    "'manual_value', 'fp-small-known')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO import_batches "
                    "(id, broker, format_type, file_hash, file_name, file_size, status, "
                    "total_rows, created_count, skipped_count, error_count, summary_json) "
                    "VALUES (1, 'BINANCE', 'transaction_history', :hash, 'safe.csv', 10, "
                    "'committed', 1, 0, 1, 0, '{}')"
                ),
                {"hash": "d" * 64},
            )
            connection.execute(
                text(
                    "INSERT INTO import_source_rows "
                    "(id, batch_id, source_index, status, decision_codes, warnings, errors, "
                    "action, transaction_id) "
                    "VALUES (1, 1, 1, 'already_imported', '[]', '[]', '[]', "
                    "'already_imported', NULL)"
                )
            )

        invalid_sql = [
            # unit_price must be exactly 1 (scaled 100000000)
            "VALUES (20, 1, 'SMALL_ASSET_EXCHANGE', '2026-06-12 10:00:00', 100000000, "
            "200000000, 0, 'USD', 1, 1, 2, 50000000, NULL, NULL, NULL, 'fp-bad-unit')",
            # fee must be zero for Small Asset Exchange
            "VALUES (21, 1, 'SMALL_ASSET_EXCHANGE', '2026-06-12 10:00:00', 100000000, "
            "100000000, 100000000, 'USD', 1, 1, 2, 50000000, NULL, NULL, NULL, 'fp-bad-fee')",
            # secondary asset/quantity required
            "VALUES (22, 1, 'SMALL_ASSET_EXCHANGE', '2026-06-12 10:00:00', 100000000, "
            "100000000, 0, 'USD', 1, 1, NULL, NULL, NULL, NULL, NULL, 'fp-bad-secondary')",
            # transfer_group_id forbidden
            "VALUES (23, 1, 'SMALL_ASSET_EXCHANGE', '2026-06-12 10:00:00', 100000000, "
            "100000000, 0, 'USD', 1, 1, 2, 50000000, NULL, NULL, 'grp', 'fp-bad-group')",
            # total_value requires valuation_method
            "VALUES (24, 1, 'SMALL_ASSET_EXCHANGE', '2026-06-12 10:00:00', 100000000, "
            "100000000, 0, 'USD', 1, 1, 2, 50000000, 100000000, NULL, NULL, 'fp-bad-val')",
            # known value must be > 0
            "VALUES (25, 1, 'SMALL_ASSET_EXCHANGE', '2026-06-12 10:00:00', 100000000, "
            "100000000, 0, 'USD', 1, 1, 2, 50000000, 0, 'manual_value', NULL, 'fp-bad-zero')",
            # zero_cost not allowed for Small Asset Exchange
            "VALUES (26, 1, 'SMALL_ASSET_EXCHANGE', '2026-06-12 10:00:00', 100000000, "
            "100000000, 0, 'USD', 1, 1, 2, 50000000, 0, 'zero_cost', NULL, 'fp-bad-method')",
            # secondary must differ from primary
            "VALUES (27, 1, 'SMALL_ASSET_EXCHANGE', '2026-06-12 10:00:00', 100000000, "
            "100000000, 0, 'USD', 1, 1, 1, 50000000, NULL, NULL, NULL, 'fp-bad-same')",
        ]
        insert_prefix = (
            "INSERT INTO portfolio_transactions "
            "(id, account_id, transaction_type, executed_at, quantity, unit_price, fee, "
            "currency, fx_rate, instrument_id, secondary_instrument_id, secondary_quantity, "
            "total_value, valuation_method, transfer_group_id, fingerprint) "
        )
        for index, sql in enumerate(invalid_sql):
            try:
                with engine.begin() as connection:
                    connection.execute(text(insert_prefix + sql))
            except IntegrityError:
                continue
            raise AssertionError(f"0010 invalid case {index} was accepted: {sql}")
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO import_source_rows "
                    "(id, batch_id, source_index, status, decision_codes, warnings, errors, "
                    "action, transaction_id) "
                    "VALUES (2, 1, 2, 'bogus', '[]', '[]', '[]', 'bogus', NULL)"
                )
            )
    finally:
        engine.dispose()

    with pytest.raises(RuntimeError, match="0010 downgrade reddedildi"):
        command.downgrade(config, "0009_transfer_semantics")

    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "DELETE FROM portfolio_transactions "
                    "WHERE transaction_type = 'SMALL_ASSET_EXCHANGE'"
                )
            )
    finally:
        engine.dispose()

    with pytest.raises(RuntimeError, match="0010 downgrade reddedildi"):
        command.downgrade(config, "0009_transfer_semantics")

    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM import_source_rows"))
            connection.execute(text("DELETE FROM import_batches"))
    finally:
        engine.dispose()

    command.downgrade(config, "0009_transfer_semantics")
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
        assert version == "0009_transfer_semantics"
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO portfolio_transactions "
                    "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                    "fee, currency, fx_rate, instrument_id, fingerprint) "
                    "VALUES (30, 1, 'SMALL_ASSET_EXCHANGE', '2026-06-12 10:00:00', "
                    "100000000, 100000000, 0, 'USD', 1, 1, 'fp-old-reject')"
                )
            )
    finally:
        engine.dispose()

    command.upgrade(config, "0010_small_asset_exchange")
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            fk_check = connection.execute(text("PRAGMA foreign_key_check")).all()
        assert version == "0010_small_asset_exchange"
        assert fk_check == []
    finally:
        engine.dispose()


def test_0011_pending_audit_schema_round_trip_and_downgrade_guards(
    alembic_config: tuple[Config, str],
) -> None:
    config, url = alembic_config
    command.upgrade(config, "0010_small_asset_exchange")
    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO import_batches "
                    "(id, broker, format_type, file_hash, file_name, file_size, status, "
                    "total_rows, created_count, skipped_count, error_count, summary_json) "
                    "VALUES (1, 'BINANCE', 'transaction_history', :hash, 'safe.csv', 10, "
                    "'partial', 2, 0, 1, 0, '{\"keep\": true}')"
                ),
                {"hash": "e" * 64},
            )
            connection.execute(
                text(
                    "INSERT INTO import_source_rows "
                    "(id, batch_id, source_index, source_line, source_account, operation, "
                    "coin, change_text, remark_masked, source_ref_hash, identity_strength, "
                    "classification, ledger_effect, status, decision_codes, warnings, errors, "
                    "operation_known, source_event_candidate_key, event_group_id, "
                    "duplicate_kind, action, transaction_id) "
                    "VALUES (10, 1, 0, 2, 'Spot', 'Thirdparty Wallet Transfer', 'USDT', "
                    "'-1', 'Güvenilir referans (maskeli)', 'refhash', 'strong_ref_hash', "
                    "'ASSET_TRANSFER_OUT', 'ASSET_TRANSFER_OUT', 'skipped', '[\"keep\"]', "
                    "'[\"warn\"]', '[]', 1, 'candidate-key-1', 'evt-keep', "
                    "'strong_ref_candidate', 'skipped', NULL)"
                )
            )
    finally:
        engine.dispose()

    command.upgrade(config, "0011_pending_audit_candidates")
    engine = _create_engine(url)
    try:
        inspector = inspect(engine)
        batch_indexes = {index["name"] for index in inspector.get_indexes("import_batches")}
        source_indexes = {index["name"] for index in inspector.get_indexes("import_source_rows")}
        candidate_indexes = {
            index["name"] for index in inspector.get_indexes("import_candidate_matches")
        }
        with engine.connect() as connection:
            fk_check = connection.execute(text("PRAGMA foreign_key_check")).all()
            batch_row = connection.execute(
                text(
                    "SELECT broker, format_type, file_hash, file_name, file_size, status, "
                    "total_rows, created_count, skipped_count, error_count, pending_count, "
                    "summary_json FROM import_batches WHERE id = 1"
                )
            ).one()
            source_row = connection.execute(
                text(
                    "SELECT source_index, source_line, source_account, operation, coin, "
                    "change_text, remark_masked, source_ref_hash, identity_strength, "
                    "classification, ledger_effect, status, decision_codes, warnings, "
                    "operation_known, source_event_candidate_key, event_group_id, "
                    "duplicate_kind, action FROM import_source_rows WHERE id = 10"
                )
            ).one()
        assert {
            "ix_import_batches_file_hash",
            "ix_import_batches_broker_created",
        }.issubset(batch_indexes)
        assert {
            "ix_import_source_rows_batch_index",
            "ix_import_source_rows_transaction_id",
        }.issubset(source_indexes)
        assert {
            "ix_import_candidate_matches_batch_id",
            "ix_import_candidate_matches_status",
        }.issubset(candidate_indexes)
        assert fk_check == []
        assert tuple(batch_row) == (
            "BINANCE",
            "transaction_history",
            "e" * 64,
            "safe.csv",
            10,
            "partial",
            2,
            0,
            1,
            0,
            0,
            '{"keep": true}',
        )
        assert tuple(source_row)[:18] == (
            0,
            2,
            "Spot",
            "Thirdparty Wallet Transfer",
            "USDT",
            "-1",
            "Güvenilir referans (maskeli)",
            "refhash",
            "strong_ref_hash",
            "ASSET_TRANSFER_OUT",
            "ASSET_TRANSFER_OUT",
            "skipped",
            '["keep"]',
            '["warn"]',
            1,
            "candidate-key-1",
            "evt-keep",
            "strong_ref_candidate",
        )
        assert source_row[18] == "skipped"
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO import_source_rows "
                    "(id, batch_id, source_index, status, decision_codes, warnings, errors, "
                    "action, transaction_id) "
                    "VALUES (1, 1, 1, 'CANDIDATE_PENDING_MODEL_AND_MAPPING_DECISION', "
                    "'[]', '[]', '[]', 'pending', NULL)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO import_candidate_matches "
                    "(id, batch_id, candidate_key, event_group_id, kind, status, coin, "
                    "principal_quantity, settlement_quantity, yield_quantity, source_rows, "
                    "details) "
                    "VALUES (1, 1, :key, 'evt-pending-1', 'candidate_cycle', "
                    "'CANDIDATE_PENDING_MODEL_AND_MAPPING_DECISION', 'BNB', '0.001', "
                    "'0.0010057', '0.0000057', '[1,2,3]', '{}')"
                ),
                {"key": "f" * 64},
            )
            connection.execute(
                text("UPDATE import_batches SET pending_count = 1 WHERE id = 1")
            )
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO import_source_rows "
                    "(id, batch_id, source_index, status, decision_codes, warnings, errors, "
                    "action, transaction_id) "
                    "VALUES (2, 1, 2, 'bad', '[]', '[]', '[]', 'bogus', NULL)"
                )
            )
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO import_candidate_matches "
                    "(id, batch_id, candidate_key, kind, status, source_rows, details) "
                    "VALUES (2, 1, 'short', 'candidate_cycle', 'UNRESOLVED_DECISION', "
                    "'[]', '{}')"
                )
            )
    finally:
        engine.dispose()

    with pytest.raises(RuntimeError, match="0011 downgrade reddedildi"):
        command.downgrade(config, "0010_small_asset_exchange")

    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM import_source_rows WHERE id = 1"))
            connection.execute(text("UPDATE import_batches SET pending_count = 0 WHERE id = 1"))
    finally:
        engine.dispose()

    with pytest.raises(RuntimeError, match="0011 downgrade reddedildi"):
        command.downgrade(config, "0010_small_asset_exchange")

    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM import_candidate_matches"))
    finally:
        engine.dispose()

    command.downgrade(config, "0010_small_asset_exchange")
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            columns = {
                row["name"] for row in inspect(engine).get_columns("import_batches")
            }
            state_columns = {
                row["name"] for row in inspect(engine).get_columns("import_source_rows")
            }
            tables = set(inspect(engine).get_table_names())
            preserved = connection.execute(
                text(
                    "SELECT source_index, source_account, operation, coin, change_text, "
                    "action, event_group_id, source_event_candidate_key, decision_codes "
                    "FROM import_source_rows WHERE id = 10"
                )
            ).one()
        assert version == "0010_small_asset_exchange"
        assert "pending_count" not in columns
        assert "import_candidate_matches" not in tables
        assert tuple(preserved) == (
            0,
            "Spot",
            "Thirdparty Wallet Transfer",
            "USDT",
            "-1",
            "skipped",
            "evt-keep",
            "candidate-key-1",
            '["keep"]',
        )
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO import_source_rows "
                    "(id, batch_id, source_index, status, decision_codes, warnings, errors, "
                    "action, transaction_id) "
                    "VALUES (3, 1, 3, 'pending', '[]', '[]', '[]', 'pending', NULL)"
                )
            )
        assert "source_index" in state_columns
    finally:
        engine.dispose()

    command.upgrade(config, "0011_pending_audit_candidates")


def test_0012_backfills_peg_assumption_fee_audit_and_guards_downgrade(
    alembic_config: tuple[Config, str],
) -> None:
    config, url = alembic_config
    command.upgrade(config, "0011_pending_audit_candidates")
    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO portfolio_accounts "
                    "(id, name, broker, currency, account_type, is_active) "
                    "VALUES (1, 'Binance USD', 'Binance', 'USD', 'crypto', 1)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO instruments "
                    "(id, symbol, exchange, currency, asset_type, name, timezone, is_active) "
                    "VALUES (2, 'USDT', 'CRYPTO', 'USD', 'crypto', 'USDT', 'UTC', 1), "
                    "(3, 'TWT', 'CRYPTO', 'USD', 'crypto', 'TWT', 'UTC', 1), "
                    "(4, 'ETH', 'CRYPTO', 'USD', 'crypto', 'ETH', 'UTC', 1)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO portfolio_transactions "
                    "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                    "fee, currency, fx_rate, instrument_id, secondary_instrument_id, "
                    "secondary_quantity, fingerprint) "
                    "VALUES (1, 1, 'BUY', '2022-04-14 19:24:06', 999000000, 106116116, "
                    "0, 'USD', 1, 3, 2, 1060100000, 'fp-peg'), "
                    "(2, 1, 'BUY', '2022-04-15 19:24:06', 100000000, 100000000, "
                    "0, 'USD', 1, 3, 4, 100000000, 'fp-non-usdt-legacy')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO import_batches "
                    "(id, broker, format_type, file_hash, file_name, file_size, status, "
                    "total_rows, created_count, skipped_count, error_count, pending_count, "
                    "summary_json) "
                    "VALUES (1, 'BINANCE', 'transaction_history', '"
                    + "a" * 64
                    + "', 'b.csv', 10, 'partial', 3, 1, 0, 0, 0, '{}')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO import_source_rows "
                    "(batch_id, source_index, operation, coin, change_text, classification, "
                    "status, decision_codes, warnings, errors, action, transaction_id) "
                    "VALUES (1, 1, 'Transaction Fee', 'TWT', '-0.01', 'TRADE_FEE', "
                    "'imported', '[]', '[]', '[]', 'imported', 1)"
                )
            )
    finally:
        engine.dispose()

    command.upgrade(config, "0012_binance_ledger_integrity")
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            tx = connection.execute(
                text(
                    "SELECT settlement_conversion_method, fee_audit_json "
                    "FROM portfolio_transactions WHERE id = 1"
                )
            ).one()
            legacy_tx = connection.execute(
                text(
                    "SELECT settlement_conversion_method, fee_audit_json "
                    "FROM portfolio_transactions WHERE id = 2"
                )
            ).one()
            fk_check = connection.execute(text("PRAGMA foreign_key_check")).all()
        assert tx[0] == "PEG_ASSUMPTION"
        assert legacy_tx[0] is None
        assert legacy_tx[1] is None
        assert tx[1] is not None
        assert "TWT" in tx[1] and "0.01" in tx[1] and "netted_base" in tx[1]
        assert fk_check == []
    finally:
        engine.dispose()

    with pytest.raises(RuntimeError, match="0012 downgrade reddedildi"):
        command.downgrade(config, "0011_pending_audit_candidates")

    command.upgrade(config, "0013_fee_audit_instrument_ids")
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            raw = connection.execute(
                text("SELECT fee_audit_json FROM portfolio_transactions WHERE id = 1")
            ).scalar_one()
            legacy_method = connection.execute(
                text(
                    "SELECT settlement_conversion_method "
                    "FROM portfolio_transactions WHERE id = 2"
                )
            ).scalar_one()
            fk_check = connection.execute(text("PRAGMA foreign_key_check")).all()
        audits = json.loads(raw) if isinstance(raw, str) else raw
        assert audits[0]["instrument_id"] == 3
        assert audits[0]["symbol"] == "TWT"
        assert audits[0]["quantity"] == "0.01"
        assert legacy_method is None
        assert fk_check == []
    finally:
        engine.dispose()

    command.downgrade(config, "0012_binance_ledger_integrity")
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            raw = connection.execute(
                text("SELECT fee_audit_json FROM portfolio_transactions WHERE id = 1")
            ).scalar_one()
        audits = json.loads(raw) if isinstance(raw, str) else raw
        assert "instrument_id" not in audits[0]
    finally:
        engine.dispose()


def test_0014_clears_only_non_canonical_peg_and_preserves_audits(
    alembic_config: tuple[Config, str],
) -> None:
    config, url = alembic_config
    command.upgrade(config, "0011_pending_audit_candidates")
    engine = _create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO portfolio_accounts "
                    "(id, name, broker, currency, account_type, is_active) "
                    "VALUES (1, 'Binance USD', 'Binance', 'USD', 'crypto', 1)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO instruments "
                    "(id, symbol, exchange, currency, asset_type, name, timezone, is_active) "
                    "VALUES (2, 'USDT', 'CRYPTO', 'USD', 'crypto', 'USDT', 'UTC', 1), "
                    "(3, 'TWT', 'CRYPTO', 'USD', 'crypto', 'TWT', 'UTC', 1), "
                    "(4, 'ETH', 'CRYPTO', 'USD', 'crypto', 'ETH', 'UTC', 1), "
                    "(5, 'USDT', 'NASDAQ', 'USD', 'equity', 'USDT Equity', "
                    "'America/New_York', 1), "
                    "(6, 'USDT', 'BINANCE', 'USD', 'crypto', 'USDT Other Exchange', "
                    "'UTC', 1)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO portfolio_transactions "
                    "(id, account_id, transaction_type, executed_at, quantity, unit_price, "
                    "fee, currency, fx_rate, instrument_id, secondary_instrument_id, "
                    "secondary_quantity, fingerprint) "
                    "VALUES (1, 1, 'BUY', '2022-04-14 19:24:06', 999000000, 106116116, "
                    "0, 'USD', 1, 3, 2, 1060100000, 'fp-canonical-buy'), "
                    "(2, 1, 'BUY', '2022-04-15 19:24:06', 100000000, 100000000, "
                    "0, 'USD', 1, 3, 4, 100000000, 'fp-non-usdt'), "
                    "(3, 1, 'BUY', '2022-04-16 19:24:06', 100000000, 100000000, "
                    "0, 'USD', 1, 3, 5, 100000000, 'fp-non-crypto-usdt'), "
                    "(4, 1, 'SELL', '2022-04-17 19:24:06', 100000000, 100000000, "
                    "0, 'USD', 1, 3, 6, 100000000, 'fp-other-exchange-usdt'), "
                    "(5, 1, 'SELL', '2022-04-18 19:24:06', 100000000, 100000000, "
                    "0, 'USD', 1, 3, 2, 100000000, 'fp-canonical-sell')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO import_batches "
                    "(id, broker, format_type, file_hash, file_name, file_size, status, "
                    "total_rows, created_count, skipped_count, error_count, pending_count, "
                    "summary_json) "
                    "VALUES (1, 'BINANCE', 'transaction_history', '"
                    + "a" * 64
                    + "', 'b.csv', 10, 'partial', 1, 1, 0, 0, 0, '{}')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO import_source_rows "
                    "(batch_id, source_index, operation, coin, change_text, classification, "
                    "status, decision_codes, warnings, errors, action, transaction_id) "
                    "VALUES (1, 1, 'Transaction Fee', 'TWT', '-0.01', 'TRADE_FEE', "
                    "'imported', '[]', '[]', '[]', 'imported', 1)"
                )
            )
    finally:
        engine.dispose()

    command.upgrade(config, "0013_fee_audit_instrument_ids")
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            methods = dict(
                connection.execute(
                    text(
                        "SELECT id, settlement_conversion_method "
                        "FROM portfolio_transactions ORDER BY id"
                    )
                ).all()
            )
            raw_audit = connection.execute(
                text("SELECT fee_audit_json FROM portfolio_transactions WHERE id = 1")
            ).scalar_one()
        assert methods == {
            1: "PEG_ASSUMPTION",
            2: None,
            3: "PEG_ASSUMPTION",
            4: "PEG_ASSUMPTION",
            5: "PEG_ASSUMPTION",
        }
        audit_before = json.loads(raw_audit) if isinstance(raw_audit, str) else raw_audit
        assert audit_before[0]["instrument_id"] == 3
    finally:
        engine.dispose()

    command.upgrade(config, "0014_restrict_peg_assumption")
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            methods = dict(
                connection.execute(
                    text(
                        "SELECT id, settlement_conversion_method "
                        "FROM portfolio_transactions ORDER BY id"
                    )
                ).all()
            )
            raw_audit = connection.execute(
                text("SELECT fee_audit_json FROM portfolio_transactions WHERE id = 1")
            ).scalar_one()
            fk_check = connection.execute(text("PRAGMA foreign_key_check")).all()
            integrity = connection.execute(text("PRAGMA integrity_check")).scalar_one()
        assert methods == {
            1: "PEG_ASSUMPTION",
            2: None,
            3: None,
            4: None,
            5: "PEG_ASSUMPTION",
        }
        audit_after = json.loads(raw_audit) if isinstance(raw_audit, str) else raw_audit
        assert audit_after == audit_before
        assert audit_after[0]["instrument_id"] == 3
        assert audit_after[0]["symbol"] == "TWT"
        assert audit_after[0]["quantity"] == "0.01"
        assert audit_after[0]["treatment"] == "netted_base"
        assert fk_check == []
        assert integrity == "ok"
    finally:
        engine.dispose()

    # 0014 data correction is intentionally not reversible to invalid PEG rows.
    command.downgrade(config, "0013_fee_audit_instrument_ids")
    engine = _create_engine(url)
    try:
        with engine.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            methods = dict(
                connection.execute(
                    text(
                        "SELECT id, settlement_conversion_method "
                        "FROM portfolio_transactions ORDER BY id"
                    )
                ).all()
            )
            raw_audit = connection.execute(
                text("SELECT fee_audit_json FROM portfolio_transactions WHERE id = 1")
            ).scalar_one()
            fk_check = connection.execute(text("PRAGMA foreign_key_check")).all()
        assert version == "0013_fee_audit_instrument_ids"
        assert methods == {
            1: "PEG_ASSUMPTION",
            2: None,
            3: None,
            4: None,
            5: "PEG_ASSUMPTION",
        }
        audit_after_downgrade = (
            json.loads(raw_audit) if isinstance(raw_audit, str) else raw_audit
        )
        assert audit_after_downgrade[0]["instrument_id"] == 3
        assert fk_check == []
    finally:
        engine.dispose()

    with pytest.raises(RuntimeError, match="0012 downgrade reddedildi"):
        command.downgrade(config, "0011_pending_audit_candidates")
