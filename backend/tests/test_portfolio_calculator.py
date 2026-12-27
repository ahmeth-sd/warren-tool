"""Pure Decimal ledger and portfolio valuation tests (no database or HTTP)."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app.services.portfolio_calculator import (
    ZERO,
    AssetKey,
    AssetMeta,
    AssetQuote,
    FxTable,
    InsufficientPositionError,
    InvalidLedgerEntryError,
    LedgerAccount,
    LedgerTransaction,
    build_portfolio_view,
    calculate_ledger,
    quantize_output,
)

AAPL = AssetKey("instrument", 1)
GOLD = AssetKey("manual_asset", 7)
D = Decimal


def days(day: int, hour: int = 10) -> datetime:
    return datetime(2026, 1, day, hour, 0, 0)


def accounts(*items: tuple[int, str]) -> dict[int, LedgerAccount]:
    return {account_id: LedgerAccount(account_id, currency) for account_id, currency in items}


def buy(
    tx_id: int,
    account_id: int,
    day: int,
    quantity: str,
    price: str,
    *,
    fee: str = "0",
    currency: str = "USD",
    fx_rate: str = "1",
    instrument_id: int | None = 1,
    manual_asset_id: int | None = None,
) -> LedgerTransaction:
    return LedgerTransaction(
        id=tx_id,
        account_id=account_id,
        transaction_type="BUY",
        executed_at=days(day),
        quantity=D(quantity),
        unit_price=D(price),
        fee=D(fee),
        currency=currency,
        fx_rate=D(fx_rate),
        instrument_id=None if manual_asset_id is not None else instrument_id,
        manual_asset_id=manual_asset_id,
    )


def sell(
    tx_id: int,
    account_id: int,
    day: int,
    quantity: str,
    price: str,
    *,
    fee: str = "0",
    currency: str = "USD",
    fx_rate: str = "1",
    instrument_id: int | None = 1,
    manual_asset_id: int | None = None,
) -> LedgerTransaction:
    return LedgerTransaction(
        id=tx_id,
        account_id=account_id,
        transaction_type="SELL",
        executed_at=days(day),
        quantity=D(quantity),
        unit_price=D(price),
        fee=D(fee),
        currency=currency,
        fx_rate=D(fx_rate),
        instrument_id=None if manual_asset_id is not None else instrument_id,
        manual_asset_id=manual_asset_id,
    )


def cash_tx(
    tx_id: int,
    account_id: int,
    day: int,
    tx_type: str,
    amount: str,
    *,
    currency: str = "TRY",
    unit_price: str = "1",
    fee: str = "0",
    fx_rate: str = "1",
    transfer_account_id: int | None = None,
) -> LedgerTransaction:
    return LedgerTransaction(
        id=tx_id,
        account_id=account_id,
        transaction_type=tx_type,
        executed_at=days(day),
        quantity=D(amount),
        unit_price=D(unit_price),
        fee=D(fee),
        currency=currency,
        fx_rate=D(fx_rate),
        transfer_account_id=transfer_account_id,
    )


def dividend(
    tx_id: int,
    account_id: int,
    day: int,
    amount: str,
    *,
    fee: str = "0",
    currency: str = "USD",
    fx_rate: str = "1",
    instrument_id: int | None = 1,
) -> LedgerTransaction:
    return LedgerTransaction(
        id=tx_id,
        account_id=account_id,
        transaction_type="DIVIDEND",
        executed_at=days(day),
        quantity=D(amount),
        unit_price=D("1"),
        fee=D(fee),
        currency=currency,
        fx_rate=D(fx_rate),
        instrument_id=instrument_id,
    )


def test_weighted_average_cost_includes_fees_and_partial_sell_realizes_pnl() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            buy(1, 1, 1, "10", "100", fee="10"),
            buy(2, 1, 2, "10", "120", fee="10"),
            sell(3, 1, 3, "5", "130", fee="5"),
        ],
        {AAPL: "USD"},
    )
    state = ledger.asset_states[(AAPL, 1)]
    # Cost: 10*100+10 + 10*120+10 = 2220 USD over 20 units -> avg 111.
    assert state.quantity == D("15")
    assert state.avg_cost_asset == D("111")
    assert state.cost_basis_asset == D("1665")
    # Realized: 5*(130-111) - 5 fee = 90 USD.
    assert state.realized_pnl_asset == D("90")
    assert state.realized_pnl_account == D("90")
    assert state.fees_asset == D("25")
    assert ledger.accounts[1].cash_balance == D("-2220") + D("645")
    assert ledger.accounts[1].fees_total == D("25")


def test_sell_entire_position_resets_cost_and_average() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            buy(1, 1, 1, "2", "50"),
            sell(2, 1, 2, "2", "60"),
            buy(3, 1, 3, "1", "70"),
        ],
        {AAPL: "USD"},
    )
    state = ledger.asset_states[(AAPL, 1)]
    assert state.quantity == D("1")
    assert state.cost_basis_asset == D("70")
    assert state.avg_cost_asset == D("70")
    assert state.realized_pnl_asset == D("20")


def test_sell_beyond_position_raises_insufficient_position_with_details() -> None:
    with pytest.raises(InsufficientPositionError) as excinfo:
        calculate_ledger(
            accounts((1, "USD")),
            [buy(1, 1, 1, "2", "50"), sell(2, 1, 2, "3", "60")],
            {AAPL: "USD"},
        )
    error = excinfo.value
    assert error.account_id == 1
    assert error.available == D("2")
    assert error.requested == D("3")


def test_replay_is_chronological_regardless_of_input_order() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [sell(2, 1, 5, "1", "60"), buy(1, 1, 1, "2", "50")],
        {AAPL: "USD"},
    )
    state = ledger.asset_states[(AAPL, 1)]
    assert state.quantity == D("1")
    assert state.realized_pnl_asset == D("10")


@pytest.mark.parametrize(
    "overrides",
    [
        {"quantity": "0"},
        {"quantity": "-1"},
        {"unit_price": "0"},
        {"fee": "-1"},
        {"fx_rate": "0"},
        {"currency": "GBP"},
    ],
)
def test_invalid_ledger_amounts_and_currency_are_rejected(overrides: dict[str, str]) -> None:
    values = {
        "quantity": "1",
        "unit_price": "10",
        "fee": "0",
        "currency": "USD",
        "fx_rate": "1",
    } | overrides
    tx = LedgerTransaction(
        id=1,
        account_id=1,
        transaction_type="BUY",
        executed_at=days(1),
        quantity=D(values["quantity"]),
        unit_price=D(values["unit_price"]),
        fee=D(values["fee"]),
        currency=values["currency"],
        fx_rate=D(values["fx_rate"]),
        instrument_id=1,
    )
    with pytest.raises(InvalidLedgerEntryError):
        calculate_ledger(accounts((1, "USD")), [tx], {AAPL: "USD"})


def test_asset_transaction_validation_rules() -> None:
    missing_asset = LedgerTransaction(
        id=1,
        account_id=1,
        transaction_type="BUY",
        executed_at=days(1),
        quantity=D("1"),
        unit_price=D("10"),
        fee=ZERO,
        currency="USD",
        fx_rate=D("1"),
    )
    with pytest.raises(InvalidLedgerEntryError):
        calculate_ledger(accounts((1, "USD")), [missing_asset], {AAPL: "USD"})

    wrong_currency = buy(1, 1, 1, "1", "10", currency="EUR")
    with pytest.raises(InvalidLedgerEntryError):
        calculate_ledger(accounts((1, "USD")), [wrong_currency], {AAPL: "USD"})

    dividend_with_price = LedgerTransaction(
        id=1,
        account_id=1,
        transaction_type="DIVIDEND",
        executed_at=days(1),
        quantity=D("5"),
        unit_price=D("2"),
        fee=ZERO,
        currency="USD",
        fx_rate=D("1"),
        instrument_id=1,
    )
    with pytest.raises(InvalidLedgerEntryError):
        calculate_ledger(accounts((1, "USD")), [dividend_with_price], {AAPL: "USD"})

    cash_with_fee = cash_tx(1, 1, 1, "DEPOSIT", "10", currency="USD", fee="1")
    with pytest.raises(InvalidLedgerEntryError):
        calculate_ledger(accounts((1, "USD")), [cash_with_fee], {AAPL: "USD"})

    cash_with_asset = LedgerTransaction(
        id=1,
        account_id=1,
        transaction_type="DEPOSIT",
        executed_at=days(1),
        quantity=D("10"),
        unit_price=D("1"),
        fee=ZERO,
        currency="USD",
        fx_rate=D("1"),
        instrument_id=1,
    )
    with pytest.raises(InvalidLedgerEntryError):
        calculate_ledger(accounts((1, "USD")), [cash_with_asset], {AAPL: "USD"})


def test_deposit_withdrawal_fee_and_negative_cash_allowed() -> None:
    ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            cash_tx(1, 1, 1, "DEPOSIT", "1000"),
            cash_tx(2, 1, 2, "WITHDRAWAL", "200"),
            cash_tx(3, 1, 3, "FEE", "15"),
            cash_tx(4, 1, 4, "FEE", "5"),
        ],
        {},
    )
    account = ledger.accounts[1]
    assert account.cash_balance == D("780")
    assert account.deposits == D("1000")
    assert account.withdrawals == D("200")
    assert account.fees_total == D("20")

    overdrawn = calculate_ledger(
        accounts((1, "TRY")),
        [cash_tx(1, 1, 1, "WITHDRAWAL", "250")],
        {},
    )
    assert overdrawn.accounts[1].cash_balance == D("-250")


def test_transfer_same_currency_is_cash_net_zero_and_cross_currency_uses_rate() -> None:
    ledger = calculate_ledger(
        accounts((1, "TRY"), (2, "TRY"), (3, "USD")),
        [
            cash_tx(1, 1, 1, "DEPOSIT", "1000", currency="TRY"),
            cash_tx(2, 1, 2, "TRANSFER", "300", transfer_account_id=2),
            cash_tx(
                3, 2, 3, "TRANSFER", "200", currency="TRY", fx_rate="30", transfer_account_id=3
            ),
        ],
        {},
    )
    source, second, usd = ledger.accounts[1], ledger.accounts[2], ledger.accounts[3]
    assert source.cash_balance == D("700")
    assert second.cash_balance == D("300") - D("200")
    assert usd.cash_balance == D("6000")
    assert source.transfer_out == D("300")
    assert second.transfer_in == D("300")
    assert second.transfer_out == D("200")
    assert usd.transfer_in == D("6000")
    # Transfers never produce income/expense; only the explicit deposit remains.
    assert source.deposits == D("1000")
    for account in (second, usd):
        assert account.deposits == ZERO
    for account in ledger.accounts.values():
        assert account.withdrawals == ZERO
        assert account.fees_total == ZERO
        assert account.dividends_net == ZERO


def test_transfer_validation_rules() -> None:
    same_account = cash_tx(1, 1, 1, "TRANSFER", "10", currency="USD", transfer_account_id=1)
    with pytest.raises(InvalidLedgerEntryError):
        calculate_ledger(accounts((1, "USD")), [same_account], {})

    missing_target = cash_tx(1, 1, 1, "TRANSFER", "10", currency="USD")
    with pytest.raises(InvalidLedgerEntryError):
        calculate_ledger(accounts((1, "USD")), [missing_target], {})

    same_currency_rate = cash_tx(
        1, 1, 1, "TRANSFER", "10", currency="USD", fx_rate="2", transfer_account_id=2
    )
    with pytest.raises(InvalidLedgerEntryError):
        calculate_ledger(accounts((1, "USD"), (2, "USD")), [same_currency_rate], {})


def test_dividend_and_fee_flow_into_cash_and_position() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [buy(1, 1, 1, "5", "100"), dividend(2, 1, 2, "20", fee="2")],
        {AAPL: "USD"},
    )
    account = ledger.accounts[1]
    state = ledger.asset_states[(AAPL, 1)]
    assert account.cash_balance == D("-500") + D("18")
    assert account.dividends_net == D("18")
    assert account.fees_total == D("2")
    assert state.dividends_asset == D("18")
    assert state.fees_asset == D("2")
    # Dividend does not change quantity or cost basis.
    assert state.quantity == D("5")
    assert state.cost_basis_asset == D("500")


def test_cross_currency_trade_separates_price_and_fx_effects_in_display_currency() -> None:
    # TRY account buys USD asset at trade fx 30; current fx 32; price 100 -> 120.
    ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            cash_tx(1, 1, 1, "DEPOSIT", "100000", currency="TRY"),
            buy(2, 1, 2, "10", "100", fee="5", currency="USD", fx_rate="30"),
        ],
        {AAPL: "USD"},
    )
    meta = {
        AAPL: AssetMeta(
            key=AAPL, symbol="AAPL", name="Apple Inc.", asset_kind="instrument", currency="USD"
        )
    }
    view = build_portfolio_view(
        ledger,
        display_currency="TRY",
        asset_meta=meta,
        quotes={AAPL: AssetQuote(D("120"), None, "yfinance")},
        fx=FxTable({("USD", "TRY"): D("32")}),
    )
    position = view.positions[0]
    assert position.quantity == D("10")
    assert position.avg_cost == D("100.5")
    assert position.cost_basis == D("1005")
    assert position.market_value == D("1200")
    assert position.unrealized_pnl == D("195")
    # Display currency (TRY) values from account-currency split converted at current FX.
    # Price effect: (120-100.5)*10*32 = 6240 TRY.
    # FX effect: 100.5*10*(32-30) = 2010 TRY.
    assert position.market_value_display == D("38400")
    assert position.cost_basis_display == D("30150")
    assert position.unrealized_pnl_display == D("8250")
    assert position.price_effect_display == D("6240")
    assert position.fx_effect_display == D("2010")
    assert view.summary.total_value == D("69850") + D("38400")
    assert view.summary.total_cash_value == D("69850")
    assert view.summary.unrealized_pnl == D("8250")
    assert view.summary.unrealized_price_effect == D("6240")
    assert view.summary.unrealized_fx_effect == D("2010")
    assert view.summary.warnings == []


def test_realized_pnl_separates_price_and_fx_effects_from_sell_rate() -> None:
    ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            cash_tx(1, 1, 1, "DEPOSIT", "100000", currency="TRY"),
            buy(2, 1, 2, "10", "100", fee="5", currency="USD", fx_rate="30"),
            sell(3, 1, 3, "4", "130", fee="2", currency="USD", fx_rate="31"),
        ],
        {AAPL: "USD"},
    )
    view = build_portfolio_view(
        ledger,
        display_currency="TRY",
        asset_meta={},
        quotes={AAPL: AssetQuote(D("120"), None, "yfinance")},
        fx=FxTable({("USD", "TRY"): D("32")}),
    )
    position = view.positions[0]
    assert position.quantity == D("6")
    assert position.avg_cost == D("100.5")
    assert position.realized_pnl == D("116")
    assert position.realized_pnl_display == D("3998")
    assert view.summary.realized_pnl == D("3998")
    assert view.summary.realized_price_effect == D("3596")
    assert view.summary.realized_fx_effect == D("402")
    assert view.summary.total_cash_value == D("100000") - D("30150") + D("16058")
    assert view.summary.total_value == D("85908") + D("23040")


def test_display_currency_conversion_uses_current_fx_without_mutating_history() -> None:
    ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            cash_tx(1, 1, 1, "DEPOSIT", "100000", currency="TRY"),
            buy(2, 1, 2, "10", "100", fee="5", currency="USD", fx_rate="30"),
            sell(3, 1, 3, "4", "130", fee="2", currency="USD", fx_rate="31"),
        ],
        {AAPL: "USD"},
    )
    meta = {
        AAPL: AssetMeta(
            key=AAPL, symbol="AAPL", name="Apple Inc.", asset_kind="instrument", currency="USD"
        )
    }
    view = build_portfolio_view(
        ledger,
        display_currency="USD",
        asset_meta=meta,
        quotes={AAPL: AssetQuote(D("120"), None, "yfinance")},
        fx=FxTable({("USD", "TRY"): D("32")}),
    )
    assert view.display_currency == "USD"
    assert view.summary.total_value == D("108948") / D("32")
    assert view.positions[0].market_value_display == D("720")
    # Historical TRY cost basis translated at current TRY->USD, separate from split.
    assert view.positions[0].cost_basis_display == D("18090") / D("32")
    # Trade-time fx (30) is preserved: position unit economics stay USD-denominated.
    assert view.positions[0].realized_pnl_display == D("3998") / D("32")
    # Changing a current rate must not change stored trade-time realized totals in TRY.
    view_other = build_portfolio_view(
        ledger,
        display_currency="TRY",
        asset_meta=meta,
        quotes={AAPL: AssetQuote(D("120"), None, "yfinance")},
        fx=FxTable({("USD", "TRY"): D("40")}),
    )
    assert view_other.summary.realized_pnl == D("3998")
    assert view_other.positions[0].realized_pnl == D("116")


def test_missing_price_and_missing_fx_produce_none_and_warnings_never_estimates() -> None:
    ledger = calculate_ledger(
        accounts((1, "TRY"), (2, "USD")),
        [
            cash_tx(1, 1, 1, "DEPOSIT", "1000", currency="TRY"),
            buy(2, 1, 2, "2", "50", currency="USD", fx_rate="30"),
            cash_tx(3, 2, 3, "DEPOSIT", "200", currency="USD"),
        ],
        {AAPL: "USD"},
    )
    meta = {
        AAPL: AssetMeta(
            key=AAPL, symbol="AAPL", name="Apple Inc.", asset_kind="instrument", currency="USD"
        )
    }
    view = build_portfolio_view(
        ledger,
        display_currency="TRY",
        asset_meta=meta,
        quotes={},
        fx=FxTable({}),
    )
    position = view.positions[0]
    assert position.market_value is None
    assert position.unrealized_pnl is None
    assert position.market_value_display is None
    # Cost basis stays visible from trade-time FX translated account->display.
    assert position.cost_basis_display == D("3000")
    assert position.warnings == ["missing_price"]
    assert view.summary.total_value is None
    assert view.summary.total_positions_value is None
    assert view.summary.total_cash_value is None
    assert view.summary.missing_price_count == 1
    assert view.summary.missing_fx_count == 1
    assert set(view.summary.warnings) == {"missing_price", "missing_fx"}
    assert all(entry.percentage is None for entry in view.allocation_by_asset)

    # Provide FX but not price: cost basis becomes visible, value stays missing.
    view_fx = build_portfolio_view(
        ledger,
        display_currency="TRY",
        asset_meta=meta,
        quotes={},
        fx=FxTable({("USD", "TRY"): D("32")}),
    )
    position_fx = view_fx.positions[0]
    assert position_fx.warnings == ["missing_price"]
    assert position_fx.cost_basis_display == D("3000")
    assert position_fx.market_value_display is None
    assert view_fx.summary.missing_price_count == 1
    assert view_fx.summary.missing_fx_count == 0
    assert view_fx.summary.total_value is None
    # TRY cash 1000 - 3000 = -2000 and USD cash 200*32 = 6400 -> 4400 TRY.
    assert view_fx.summary.total_cash_value == D("4400")


def test_manual_asset_position_uses_latest_manual_valuation_quote() -> None:
    ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            cash_tx(1, 1, 1, "DEPOSIT", "20000", currency="TRY"),
            buy(
                2,
                1,
                2,
                "5",
                "3000",
                currency="TRY",
                instrument_id=None,
                manual_asset_id=7,
            ),
        ],
        {GOLD: "TRY"},
    )
    meta = {
        GOLD: AssetMeta(
            key=GOLD,
            symbol="GOLD",
            name="Gram Altın",
            asset_kind="manual_asset",
            currency="TRY",
            detail="gold",
        )
    }
    view = build_portfolio_view(
        ledger,
        display_currency="TRY",
        asset_meta=meta,
        quotes={GOLD: AssetQuote(D("3200"), None, "manual")},
        fx=FxTable({}),
    )
    position = view.positions[0]
    assert position.asset.kind == "manual_asset"
    assert position.asset_kind == "manual_asset"
    assert position.current_price == D("3200")
    assert position.price_source == "manual"
    assert position.market_value == D("16000")
    assert position.cost_basis == D("15000")
    assert position.unrealized_pnl == D("1000")
    assert view.summary.total_value == D("5000") + D("16000")
    assert view.allocation_by_asset[0].label == "GOLD"
    assert view.allocation_by_asset[0].percentage == quantize_output(
        D("16000") / D("21000") * D("100")
    )


def test_fx_table_resolves_direct_inverse_and_cross_rates() -> None:
    table = FxTable({("USD", "TRY"): D("32"), ("EUR", "USD"): D("1.1")})
    assert table.rate("USD", "TRY") == D("32")
    assert table.rate("TRY", "USD") == D("1") / D("32")
    assert table.rate("EUR", "TRY") == D("35.2")
    assert table.rate("TRY", "TRY") == D("1")
    assert table.rate("USD", "EUR") == D("1") / D("1.1")
    assert table.rate("EUR", "GBP") is None
    assert table.rate("TRY", "GBP") is None


def test_allocations_include_asset_positions_and_cash_by_currency() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD"), (2, "TRY")),
        [
            cash_tx(1, 1, 1, "DEPOSIT", "100", currency="USD"),
            cash_tx(2, 2, 1, "DEPOSIT", "3200", currency="TRY"),
            buy(3, 1, 2, "1", "60", currency="USD"),
        ],
        {AAPL: "USD"},
    )
    meta = {
        AAPL: AssetMeta(
            key=AAPL, symbol="AAPL", name="Apple Inc.", asset_kind="instrument", currency="USD"
        )
    }
    view = build_portfolio_view(
        ledger,
        display_currency="TRY",
        asset_meta=meta,
        quotes={AAPL: AssetQuote(D("64"), None, "yfinance")},
        fx=FxTable({("USD", "TRY"): D("32")}),
    )
    # USD cash 40*32=1280 TRY, TRY cash 3200, AAPL 64*32=2048 TRY -> 6528.
    assert view.summary.total_value == D("6528")
    asset_alloc = {entry.label: entry for entry in view.allocation_by_asset}
    assert asset_alloc["AAPL"].value == D("2048")
    assert asset_alloc["Nakit"].value == D("4480")
    assert asset_alloc["AAPL"].percentage == quantize_output(D("2048") / D("6528") * D("100"))
    currency_alloc = {entry.label: entry for entry in view.allocation_by_currency}
    assert currency_alloc["USD"].value == D("1280") + D("2048")
    assert currency_alloc["TRY"].value == D("3200")
    total_pct = sum(entry.percentage for entry in view.allocation_by_currency)
    assert total_pct == D("100.00000000")


def test_zero_quantity_position_is_hidden_but_realized_pnl_stays_in_summary() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            cash_tx(1, 1, 1, "DEPOSIT", "1000", currency="USD"),
            buy(2, 1, 2, "1", "50"),
            sell(3, 1, 3, "1", "60"),
        ],
        {AAPL: "USD"},
    )
    view = build_portfolio_view(
        ledger,
        display_currency="USD",
        asset_meta={},
        quotes={},
        fx=FxTable({}),
    )
    assert view.positions == []
    assert view.summary.position_count == 0
    assert view.summary.realized_pnl == D("10")
    assert view.summary.total_value == D("1010")
    assert view.summary.realized_price_effect == D("10")


def test_account_fee_totals_and_dividend_summary_in_display_currency() -> None:
    ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            cash_tx(1, 1, 1, "DEPOSIT", "100000", currency="TRY"),
            buy(2, 1, 2, "10", "100", fee="5", currency="USD", fx_rate="30"),
            dividend(3, 1, 3, "20", fee="2", currency="USD", fx_rate="30"),
            cash_tx(4, 1, 4, "FEE", "50", currency="TRY"),
        ],
        {AAPL: "USD"},
    )
    view = build_portfolio_view(
        ledger,
        display_currency="TRY",
        asset_meta={},
        quotes={AAPL: AssetQuote(D("100"), None, "yfinance")},
        fx=FxTable({("USD", "TRY"): D("32")}),
    )
    # Dividend net 18 USD * 30 = 540 TRY; fees: 5*30 + 2*30 + 50 = 260 TRY.
    assert view.summary.dividend_income == D("540")
    assert view.summary.fees == D("260")
    assert view.positions[0].dividends == D("18")
    assert view.positions[0].dividends_display == D("540")
    assert view.summary.total_value == (
        D("100000") - D("30150") + D("540") - D("50") + D("10") * D("100") * D("32")
    )


def _reporting_meta() -> dict[AssetKey, AssetMeta]:
    return {
        AAPL: AssetMeta(
            key=AAPL, symbol="AAPL", name="Apple Inc.", asset_kind="instrument", currency="USD"
        )
    }


def test_reporting_currency_try_example_matches_financial_identities() -> None:
    fx = FxTable({("USD", "TRY"): D("32")})
    ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            cash_tx(1, 1, 1, "DEPOSIT", "100000", currency="TRY"),
            buy(2, 1, 2, "10", "100", fee="5", currency="USD", fx_rate="30"),
        ],
        {AAPL: "USD"},
        reporting_currency="TRY",
        reporting_fx=fx,
    )
    view = build_portfolio_view(
        ledger,
        display_currency="TRY",
        asset_meta=_reporting_meta(),
        quotes={AAPL: AssetQuote(D("120"), None, "yfinance")},
        fx=fx,
    )
    position = view.positions[0]
    assert position.avg_cost == D("100.5")
    assert position.cost_basis == D("1005")
    assert position.market_value == D("1200")
    assert position.unrealized_pnl == D("195")
    assert position.cost_basis_reporting == D("30150")
    assert position.market_value_reporting == D("38400")
    assert position.price_effect_reporting == D("6240")
    assert position.fx_effect_reporting == D("2010")
    assert position.unrealized_pnl_reporting == D("8250")
    assert position.return_pct_reporting == quantize_output(D("8250") / D("30150") * D("100"))
    assert position.unrealized_pnl_reporting == (
        position.price_effect_reporting + position.fx_effect_reporting
    )
    assert position.market_value_reporting - position.cost_basis_reporting == (
        position.unrealized_pnl_reporting
    )
    summary = view.summary
    assert summary.reporting_currency == "TRY"
    assert summary.total_cost_basis_reporting == D("30150")
    assert summary.total_positions_value_reporting == D("38400")
    assert summary.total_cash_value_reporting == D("69850")
    assert summary.total_value_reporting == D("108250")
    assert summary.unrealized_pnl_reporting == D("8250")
    assert summary.unrealized_price_effect_reporting == D("6240")
    assert summary.unrealized_fx_effect_reporting == D("2010")
    assert summary.unrealized_pnl_reporting == (
        summary.unrealized_price_effect_reporting + summary.unrealized_fx_effect_reporting
    )
    assert summary.total_positions_value_reporting - summary.total_cost_basis_reporting == (
        summary.unrealized_pnl_reporting
    )
    assert summary.return_pct_reporting == quantize_output(D("8250") / D("30150") * D("100"))


def test_reporting_currency_usd_and_eur_preserve_historical_cost() -> None:
    usd_fx = FxTable({("USD", "TRY"): D("32")})
    usd_ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            cash_tx(1, 1, 1, "DEPOSIT", "100000", currency="TRY"),
            buy(2, 1, 2, "10", "100", fee="5", currency="USD", fx_rate="30"),
        ],
        {AAPL: "USD"},
        reporting_currency="USD",
        reporting_fx=usd_fx,
    )
    usd_view = build_portfolio_view(
        usd_ledger,
        display_currency="USD",
        asset_meta=_reporting_meta(),
        quotes={AAPL: AssetQuote(D("120"), None, "yfinance")},
        fx=usd_fx,
    )
    usd_position = usd_view.positions[0]
    # In USD reporting, a USD asset has no FX effect.
    assert usd_position.cost_basis_reporting == D("1005")
    assert usd_position.market_value_reporting == D("1200")
    assert usd_position.price_effect_reporting == D("195")
    assert usd_position.fx_effect_reporting == ZERO
    assert usd_position.unrealized_pnl_reporting == D("195")
    assert usd_position.return_pct_reporting == quantize_output(D("195") / D("1005") * D("100"))
    assert usd_view.summary.total_cost_basis_reporting == D("1005")
    assert usd_view.summary.total_cash_value_reporting == D("69850") / D("32")
    assert usd_view.summary.total_value_reporting == D("1200") + D("69850") / D("32")
    assert usd_view.summary.unrealized_fx_effect_reporting == ZERO
    assert usd_view.summary.unrealized_pnl_reporting == D("195")

    eur_fx = FxTable(
        {("USD", "EUR"): D("0.92"), ("USD", "TRY"): D("32")},
        historical={("USD", "EUR"): [(days(2).date(), D("0.9")), (days(10).date(), D("0.92"))]},
    )
    eur_ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            cash_tx(1, 1, 1, "DEPOSIT", "100000", currency="TRY"),
            buy(2, 1, 2, "10", "100", fee="5", currency="USD", fx_rate="30"),
        ],
        {AAPL: "USD"},
        reporting_currency="EUR",
        reporting_fx=eur_fx,
    )
    eur_view = build_portfolio_view(
        eur_ledger,
        display_currency="EUR",
        asset_meta=_reporting_meta(),
        quotes={AAPL: AssetQuote(D("120"), None, "yfinance")},
        fx=eur_fx,
    )
    eur_position = eur_view.positions[0]
    assert eur_position.cost_basis_reporting == D("904.5")
    assert eur_position.market_value_reporting == D("1104")
    assert eur_position.price_effect_reporting == D("179.4")
    assert eur_position.fx_effect_reporting == D("20.1")
    assert eur_position.unrealized_pnl_reporting == D("199.5")
    assert eur_position.unrealized_pnl_reporting == (
        eur_position.price_effect_reporting + eur_position.fx_effect_reporting
    )
    assert eur_position.market_value_reporting - eur_position.cost_basis_reporting == (
        eur_position.unrealized_pnl_reporting
    )
    assert eur_position.return_pct_reporting == quantize_output(D("199.5") / D("904.5") * D("100"))
    assert eur_view.summary.unrealized_pnl_reporting == D("199.5")
    assert eur_view.summary.total_cost_basis_reporting == D("904.5")
    assert eur_view.summary.total_cash_value_reporting == D("69850") * D("0.92") / D("32")


def test_reporting_multiple_buys_and_partial_sell_keep_identities() -> None:
    fx = FxTable({("USD", "TRY"): D("33")})
    ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            buy(1, 1, 1, "10", "100", fee="10", currency="USD", fx_rate="30"),
            buy(2, 1, 2, "10", "120", fee="10", currency="USD", fx_rate="32"),
            sell(3, 1, 3, "5", "130", fee="5", currency="USD", fx_rate="31"),
        ],
        {AAPL: "USD"},
        reporting_currency="TRY",
        reporting_fx=fx,
    )
    state = ledger.asset_states[(AAPL, 1)]
    assert state.quantity == D("15")
    assert state.avg_cost_asset == D("111")
    assert state.cost_basis_asset == D("1665")
    assert state.cost_basis_reporting == D("51765")
    assert state.realized_pnl_reporting == D("2740")
    assert state.realized_price_effect_reporting == D("2790")
    assert state.realized_fx_effect_reporting == D("-50")
    assert state.realized_pnl_reporting == (
        state.realized_price_effect_reporting + state.realized_fx_effect_reporting
    )
    view = build_portfolio_view(
        ledger,
        display_currency="TRY",
        asset_meta=_reporting_meta(),
        quotes={AAPL: AssetQuote(D("125"), None, "yfinance")},
        fx=fx,
    )
    position = view.positions[0]
    assert position.cost_basis_reporting == D("51765")
    assert position.market_value_reporting == D("61875")
    assert position.price_effect_reporting == D("6930")
    assert position.fx_effect_reporting == D("3180")
    assert position.unrealized_pnl_reporting == D("10110")
    assert position.unrealized_pnl_reporting == (
        position.price_effect_reporting + position.fx_effect_reporting
    )
    assert position.market_value_reporting - position.cost_basis_reporting == (
        position.unrealized_pnl_reporting
    )
    assert view.summary.realized_pnl_reporting == D("2740")
    assert view.summary.total_cost_basis_reporting == D("51765")
    assert view.summary.unrealized_pnl_reporting == D("10110")
    assert view.summary.unrealized_price_effect_reporting == D("6930")
    assert view.summary.unrealized_fx_effect_reporting == D("3180")


def test_reporting_try_asset_has_zero_fx_effect_and_missing_fx_never_estimated() -> None:
    try_ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            cash_tx(1, 1, 1, "DEPOSIT", "20000", currency="TRY"),
            buy(
                2,
                1,
                2,
                "5",
                "3000",
                currency="TRY",
                instrument_id=None,
                manual_asset_id=7,
            ),
        ],
        {GOLD: "TRY"},
        reporting_currency="TRY",
        reporting_fx=FxTable({}),
    )
    gold_meta = {
        GOLD: AssetMeta(
            key=GOLD,
            symbol="GOLD",
            name="Gram Altın",
            asset_kind="manual_asset",
            currency="TRY",
            detail="gold",
        )
    }
    try_view = build_portfolio_view(
        try_ledger,
        display_currency="TRY",
        asset_meta=gold_meta,
        quotes={GOLD: AssetQuote(D("3200"), None, "manual")},
        fx=FxTable({}),
    )
    gold = try_view.positions[0]
    assert gold.cost_basis_reporting == D("15000")
    assert gold.market_value_reporting == D("16000")
    assert gold.price_effect_reporting == D("1000")
    assert gold.fx_effect_reporting == ZERO
    assert gold.unrealized_pnl_reporting == D("1000")
    assert gold.unrealized_pnl_reporting == (gold.price_effect_reporting + gold.fx_effect_reporting)

    # Missing historical FX: current value can still be reported, but cost and
    # P/L stay None with a warning rather than being estimated.
    missing_hist_fx = FxTable({("USD", "EUR"): D("0.92")})
    missing_hist_ledger = calculate_ledger(
        accounts((1, "TRY")),
        [buy(1, 1, 2, "10", "100", fee="5", currency="USD", fx_rate="30")],
        {AAPL: "USD"},
        reporting_currency="EUR",
        reporting_fx=missing_hist_fx,
    )
    assert missing_hist_ledger.asset_states[(AAPL, 1)].cost_basis_reporting is None
    missing_hist_view = build_portfolio_view(
        missing_hist_ledger,
        display_currency="EUR",
        asset_meta=_reporting_meta(),
        quotes={AAPL: AssetQuote(D("120"), None, "yfinance")},
        fx=missing_hist_fx,
    )
    missing_hist = missing_hist_view.positions[0]
    assert missing_hist.market_value_reporting == D("1104")
    assert missing_hist.cost_basis_reporting is None
    assert missing_hist.unrealized_pnl_reporting is None
    assert missing_hist.price_effect_reporting is None
    assert missing_hist.fx_effect_reporting is None
    assert "missing_fx" in missing_hist.warnings
    assert missing_hist_view.summary.unrealized_pnl_reporting is None
    assert missing_hist_view.summary.total_cost_basis_reporting is None

    # Missing current FX with historical cost known: cost stays visible, value None.
    no_current_fx = FxTable(
        {},
        historical={("USD", "EUR"): [(days(2).date(), D("0.9"))]},
    )
    no_current_ledger = calculate_ledger(
        accounts((1, "TRY")),
        [buy(1, 1, 2, "10", "100", fee="5", currency="USD", fx_rate="30")],
        {AAPL: "USD"},
        reporting_currency="EUR",
        reporting_fx=no_current_fx,
    )
    no_current_view = build_portfolio_view(
        no_current_ledger,
        display_currency="EUR",
        asset_meta=_reporting_meta(),
        quotes={AAPL: AssetQuote(D("120"), None, "yfinance")},
        fx=no_current_fx,
    )
    no_current = no_current_view.positions[0]
    assert no_current.cost_basis_reporting == D("904.5")
    assert no_current.market_value_reporting is None
    assert no_current.unrealized_pnl_reporting is None
    assert "missing_fx" in no_current.warnings


def test_reporting_third_currency_uses_exact_trade_fx_cross_direction() -> None:
    eur_asset = AssetKey("instrument", 2)
    fx = FxTable(
        {("USD", "TRY"): D("32"), ("EUR", "USD"): D("1.2")},
        historical={("USD", "TRY"): [(days(2).date(), D("30"))]},
    )
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [buy(1, 1, 2, "10", "100", fee="5", currency="EUR", fx_rate="1.1", instrument_id=2)],
        {eur_asset: "EUR"},
        reporting_currency="TRY",
        reporting_fx=fx,
    )
    state = ledger.asset_states[(eur_asset, 1)]
    # tx.fx_rate is USD per 1 EUR (1.10); historical USD/TRY is 30 TRY/USD.
    # asset->reporting = 1.10 * 30 = 33 TRY/EUR; cost = 1005 EUR * 33 = 33165.
    assert state.cost_basis_reporting == D("33165")
    meta = {
        eur_asset: AssetMeta(
            key=eur_asset,
            symbol="VWCE",
            name="VWCE",
            asset_kind="instrument",
            currency="EUR",
        )
    }
    view = build_portfolio_view(
        ledger,
        display_currency="TRY",
        asset_meta=meta,
        quotes={eur_asset: AssetQuote(D("120"), None, "test")},
        fx=fx,
    )
    position = view.positions[0]
    # Current EUR->TRY = 1.2 * 32 = 38.4.
    assert position.cost_basis_reporting == D("33165")
    assert position.market_value_reporting == D("46080")
    assert position.price_effect_reporting == D("7488")
    assert position.fx_effect_reporting == D("5427")
    assert position.unrealized_pnl_reporting == D("12915")
    assert position.unrealized_pnl_reporting == (
        position.price_effect_reporting + position.fx_effect_reporting
    )
    assert position.market_value_reporting - position.cost_basis_reporting == (
        position.unrealized_pnl_reporting
    )

    missing_fx = FxTable({("USD", "TRY"): D("32"), ("EUR", "USD"): D("1.2")})
    missing_ledger = calculate_ledger(
        accounts((1, "USD")),
        [buy(1, 1, 2, "10", "100", fee="5", currency="EUR", fx_rate="1.1", instrument_id=2)],
        {eur_asset: "EUR"},
        reporting_currency="TRY",
        reporting_fx=missing_fx,
    )
    missing_state = missing_ledger.asset_states[(eur_asset, 1)]
    assert missing_state.cost_basis_reporting is None
    assert set(missing_state.missing_historical_fx_details) == {
        ("EUR", "TRY", days(2).date()),
        ("USD", "TRY", days(2).date()),
    }


def test_reporting_rounding_residual_keeps_identities_exact_in_inverse_fx() -> None:
    fx = FxTable(
        {("EUR", "USD"): D("1.2")},
        historical={
            ("EUR", "USD"): [
                (days(2).date(), D("1.1")),
                (days(3).date(), D("1.1")),
            ]
        },
    )
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            buy(1, 1, 2, "3", "100", fee="1", currency="USD", fx_rate="1"),
            sell(2, 1, 3, "1", "130", fee="0", currency="USD", fx_rate="1"),
        ],
        {AAPL: "USD"},
        reporting_currency="EUR",
        reporting_fx=fx,
    )
    view = build_portfolio_view(
        ledger,
        display_currency="EUR",
        asset_meta=_reporting_meta(),
        quotes={AAPL: AssetQuote(D("120"), None, "test")},
        fx=fx,
    )
    position = view.positions[0]
    assert position.unrealized_pnl_reporting == (
        position.price_effect_reporting + position.fx_effect_reporting
    )
    assert position.market_value_reporting - position.cost_basis_reporting == (
        position.unrealized_pnl_reporting
    )
    summary = view.summary
    assert summary.unrealized_pnl_reporting == (
        summary.unrealized_price_effect_reporting + summary.unrealized_fx_effect_reporting
    )
    assert summary.total_positions_value_reporting - summary.total_cost_basis_reporting == (
        summary.unrealized_pnl_reporting
    )
    if summary.realized_pnl_reporting is not None:
        assert summary.realized_pnl_reporting == (
            summary.realized_price_effect_reporting + summary.realized_fx_effect_reporting
        )


# ---------------------------------------------------------------------------
# M10 Stage 2: crypto instruments, dual-asset trades and audit semantics
# ---------------------------------------------------------------------------

BTC = AssetKey("instrument", 1)
ETH = AssetKey("instrument", 2)
USDT = AssetKey("instrument", 3)
BNB = AssetKey("instrument", 4)
OLD_TOKEN = AssetKey("instrument", 5)
NEW_TOKEN = AssetKey("instrument", 6)
CRYPTO_USD = {
    BTC: "USD",
    ETH: "USD",
    USDT: "USD",
    BNB: "USD",
    OLD_TOKEN: "USD",
    NEW_TOKEN: "USD",
}


def crypto_tx(
    tx_id: int,
    tx_type: str,
    day: int,
    quantity: str,
    price: str = "0",
    *,
    fee: str = "0",
    instrument_id: int | None = None,
    manual_asset_id: int | None = None,
    secondary_instrument_id: int | None = None,
    secondary_quantity: str | None = None,
    fee_instrument_id: int | None = None,
    fee_quantity: str | None = None,
    total_value: str | None = None,
    valuation_method: str | None = None,
    settlement_conversion_method: str | None = None,
    transfer_group_id: str | None = None,
    currency: str = "USD",
    fx_rate: str = "1",
    account_id: int = 1,
    hour: int = 10,
) -> LedgerTransaction:
    if (
        settlement_conversion_method is None
        and tx_type in {"BUY", "SELL"}
        and secondary_instrument_id == 3
    ):
        settlement_conversion_method = "PEG_ASSUMPTION"
    return LedgerTransaction(
        id=tx_id,
        account_id=account_id,
        transaction_type=tx_type,
        executed_at=days(day, hour),
        quantity=D(quantity),
        unit_price=D(price),
        fee=D(fee),
        currency=currency,
        fx_rate=D(fx_rate),
        instrument_id=instrument_id,
        manual_asset_id=manual_asset_id,
        secondary_instrument_id=secondary_instrument_id,
        secondary_quantity=D(secondary_quantity) if secondary_quantity is not None else None,
        fee_instrument_id=fee_instrument_id,
        fee_quantity=D(fee_quantity) if fee_quantity is not None else None,
        total_value=D(total_value) if total_value is not None else None,
        valuation_method=valuation_method,
        settlement_conversion_method=settlement_conversion_method,
        transfer_group_id=transfer_group_id,
    )


def test_crypto_pair_wac_quote_realized_pnl_and_separate_stablecoin_cost() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "30000",
                instrument_id=3,
                total_value="29700",
                valuation_method="cost_basis",
            ),
            crypto_tx(
                2,
                "BUY",
                2,
                "1",
                "30000",
                instrument_id=1,
                secondary_instrument_id=3,
                secondary_quantity="30000",
            ),
            crypto_tx(
                3,
                "SELL",
                3,
                "0.5",
                "40000",
                instrument_id=1,
                secondary_instrument_id=3,
                secondary_quantity="20000",
            ),
        ],
        CRYPTO_USD,
        peg_assumption_asset_keys=frozenset({USDT}),
    )
    btc = ledger.asset_states[(BTC, 1)]
    usdt = ledger.asset_states[(USDT, 1)]
    assert btc.quantity == D("0.5")
    assert btc.cost_basis_asset == D("15000")
    assert btc.avg_cost_asset == D("30000")
    assert btc.realized_pnl_asset == D("5000")
    assert btc.realized_pnl_account == D("5000")
    assert btc.fees_asset == ZERO
    # Stablecoin is not assumed 1:1 USD at acquisition; disposing 30,000 units
    # with 29,700 cost basis at 30,000 trade value realizes the 300 difference.
    assert usdt.realized_pnl_asset == D("300")
    assert usdt.quantity == D("20000")
    assert usdt.cost_basis_asset == D("20000")
    assert usdt.avg_cost_asset == D("1")
    assert ledger.accounts[1].cash_balance == ZERO
    assert ledger.accounts[1].fees_total == ZERO
    assert ledger.accounts[1].transaction_count == 3


def test_differing_asset_fee_reported_once_and_fee_asset_tracked_separately() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "10",
                instrument_id=4,
                total_value="300",
                valuation_method="cost_basis",
            ),
            crypto_tx(
                2,
                "OPENING_BALANCE",
                1,
                "1000",
                instrument_id=3,
                total_value="1000",
                valuation_method="cost_basis",
                hour=11,
            ),
            crypto_tx(
                3,
                "BUY",
                2,
                "1",
                "100",
                instrument_id=1,
                secondary_instrument_id=3,
                secondary_quantity="100",
                fee_instrument_id=4,
                fee_quantity="1",
            ),
            crypto_tx(
                4,
                "SELL",
                3,
                "0.5",
                "200",
                instrument_id=1,
                secondary_instrument_id=3,
                secondary_quantity="100",
                fee_instrument_id=4,
                fee_quantity="2",
            ),
        ],
        CRYPTO_USD,
        peg_assumption_asset_keys=frozenset({USDT}),
    )
    btc = ledger.asset_states[(BTC, 1)]
    usdt = ledger.asset_states[(USDT, 1)]
    bnb = ledger.asset_states[(BNB, 1)]
    # BUY: primary cost 100 + fee value 30; USDT disposed at gross 100;
    # BNB fee asset disposed at its 30 WAC.
    # SELL: gross 100 - fee value 60 = primary proceeds 40, cost 65 -> -25.
    assert btc.quantity == D("0.5")
    assert btc.cost_basis_asset == D("65")
    assert btc.realized_pnl_asset == D("-25")
    assert btc.fees_asset == D("90")
    assert btc.fees_account == D("90")
    # Fee asset keeps its own WAC; separate fee-asset disposal moves cost at WAC
    # so trade fee is not double-counted in secondary cost.
    assert bnb.quantity == D("7")
    assert bnb.cost_basis_asset == D("210")
    assert bnb.avg_cost_asset == D("30")
    assert bnb.realized_pnl_asset == ZERO
    assert bnb.fees_asset == ZERO
    assert usdt.quantity == D("1000")
    assert usdt.cost_basis_asset == D("1000")
    assert usdt.realized_pnl_asset == ZERO
    assert ledger.accounts[1].fees_total == D("90")
    assert ledger.accounts[1].cash_balance == ZERO


def test_differing_asset_fee_fx_effect_is_kept_in_fee_asset_and_reporting() -> None:
    ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "10",
                instrument_id=4,
                total_value="300",
                valuation_method="cost_basis",
                fx_rate="10",
            ),
            crypto_tx(
                2,
                "OPENING_BALANCE",
                1,
                "1000",
                instrument_id=3,
                total_value="990",
                valuation_method="cost_basis",
                fx_rate="10",
                hour=11,
            ),
            crypto_tx(
                3,
                "BUY",
                2,
                "1",
                "100",
                instrument_id=1,
                secondary_instrument_id=3,
                secondary_quantity="100",
                fee_instrument_id=4,
                fee_quantity="1",
                fx_rate="12",
            ),
        ],
        CRYPTO_USD,
        reporting_currency="TRY",
        peg_assumption_asset_keys=frozenset({USDT}),
    )
    btc = ledger.asset_states[(BTC, 1)]
    usdt = ledger.asset_states[(USDT, 1)]
    bnb = ledger.asset_states[(BNB, 1)]
    assert btc.cost_basis_asset == D("130")
    assert btc.avg_cost_fx == D("12")
    assert btc.cost_basis_reporting == D("1560")
    assert btc.fees_asset == D("30")
    assert btc.fees_account == D("360")
    assert ledger.accounts[1].fees_total == D("360")
    # Sold 30,000 USDT units at 0.99 WAC for gross 100: price +1, FX +198 TRY.
    assert usdt.cost_basis_asset == D("891")
    assert usdt.realized_pnl_asset == D("1")
    assert usdt.realized_pnl_account == D("210")
    assert usdt.realized_pnl_reporting == D("210")
    assert usdt.realized_price_effect_reporting == D("12")
    assert usdt.realized_fx_effect_reporting == D("198")
    # Fee asset is disposed at its own cost value (zero price P&L); its FX
    # movement from 10 to 12 produces its own separate realized result.
    assert bnb.quantity == D("9")
    assert bnb.cost_basis_asset == D("270")
    assert bnb.realized_pnl_asset == ZERO
    assert bnb.realized_pnl_account == D("60")
    assert bnb.realized_pnl_reporting == D("60")
    assert bnb.realized_price_effect_reporting == ZERO
    assert bnb.realized_fx_effect_reporting == D("60")
    assert ledger.accounts[1].cash_balance == ZERO


def test_swap_disposes_primary_and_acquires_secondary_at_net_proceeds() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "2",
                instrument_id=1,
                total_value="200",
                valuation_method="cost_basis",
            ),
            crypto_tx(
                2,
                "SWAP",
                2,
                "1",
                "150",
                fee="5",
                instrument_id=1,
                secondary_instrument_id=2,
                secondary_quantity="10",
            ),
        ],
        {BTC: "USD", ETH: "USD"},
    )
    btc = ledger.asset_states[(BTC, 1)]
    eth = ledger.asset_states[(ETH, 1)]
    assert btc.quantity == D("1")
    assert btc.cost_basis_asset == D("100")
    assert btc.realized_pnl_asset == D("45")
    assert btc.fees_asset == D("5")
    assert eth.quantity == D("10")
    assert eth.cost_basis_asset == D("145")
    assert eth.avg_cost_asset == D("14.5")
    assert eth.realized_pnl_asset == ZERO
    assert ledger.accounts[1].cash_balance == ZERO
    assert ledger.accounts[1].fees_total == D("5")
    assert ledger.accounts[1].transaction_count == 2


def test_reward_tracks_asset_account_and_reporting_income() -> None:
    ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            crypto_tx(
                1,
                "REWARD",
                1,
                "5",
                "50",
                instrument_id=1,
                total_value="250",
                valuation_method="verified_price",
                fx_rate="10",
            ),
            crypto_tx(
                2,
                "REWARD",
                2,
                "2",
                instrument_id=2,
                total_value="120",
                valuation_method="manual_value",
                fx_rate="11",
            ),
            crypto_tx(
                3,
                "REWARD",
                3,
                "10",
                instrument_id=3,
                total_value="0",
                valuation_method="zero_cost",
                fx_rate="12",
            ),
        ],
        CRYPTO_USD,
        reporting_currency="TRY",
    )
    btc = ledger.asset_states[(BTC, 1)]
    eth = ledger.asset_states[(ETH, 1)]
    usdt = ledger.asset_states[(USDT, 1)]
    assert btc.cost_basis_asset == D("250")
    assert btc.avg_cost_asset == D("50")
    assert btc.reward_income_asset == D("250")
    assert btc.reward_income_account == D("2500")
    assert btc.reward_income_reporting == D("2500")
    assert btc.cost_basis_reporting == D("2500")
    assert eth.reward_income_asset == D("120")
    assert eth.reward_income_account == D("1320")
    assert eth.reward_income_reporting == D("1320")
    assert eth.cost_basis_reporting == D("1320")
    assert usdt.cost_basis_asset == ZERO
    assert usdt.avg_cost_asset == ZERO
    assert usdt.reward_income_asset == ZERO
    assert usdt.reward_income_account == ZERO
    assert usdt.reward_income_reporting == ZERO
    assert usdt.cost_basis_reporting == ZERO
    assert ledger.accounts[1].reward_income == D("3820")
    assert ledger.accounts[1].reward_income_reporting == D("3820")
    assert ledger.accounts[1].cash_balance == ZERO
    assert ledger.accounts[1].fees_total == ZERO
    assert ledger.accounts[1].transaction_count == 3


def test_zero_cost_reward_does_not_become_unknown_without_historical_fx() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            crypto_tx(
                1,
                "REWARD",
                1,
                "10",
                instrument_id=1,
                total_value="0",
                valuation_method="zero_cost",
            )
        ],
        {BTC: "USD"},
        reporting_currency="TRY",
    )
    state = ledger.asset_states[(BTC, 1)]
    assert state.cost_basis_asset == ZERO
    assert state.cost_basis_reporting == ZERO
    assert state.reward_income_reporting == ZERO
    assert state.missing_historical_fx_details == []


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"valuation_method": None}, "Ödül için geçerli değerleme yöntemi"),
        ({"valuation_method": "verified_price", "total_value": "0"}, "pozitif olmalıdır"),
        ({"valuation_method": "zero_cost", "total_value": "100"}, "toplam değer 0 olmalıdır"),
        (
            {
                "transaction_type": "OPENING_BALANCE",
                "valuation_method": "cost_basis",
                "total_value": None,
            },
            "Maliyet tabanı bilinmeyen açılış bakiyesinde değerleme yöntemi",
        ),
        (
            {
                "transaction_type": "REWARD",
                "valuation_method": "manual_value",
                "total_value": None,
            },
            "negatif olmayan toplam değer",
        ),
    ],
)
def test_reward_and_opening_require_explicit_cost_valuation(
    overrides: dict[str, str | None], match: str
) -> None:
    fields: dict[str, object] = {
        "transaction_type": "REWARD",
        "instrument_id": 1,
        "total_value": "100",
        "valuation_method": "manual_value",
    }
    fields.update(overrides)
    with pytest.raises(InvalidLedgerEntryError, match=match):
        calculate_ledger(
            accounts((1, "USD")),
            [
                crypto_tx(
                    1,
                    str(fields["transaction_type"]),
                    1,
                    "2",
                    instrument_id=1,
                    total_value=fields["total_value"]
                    if fields["total_value"] is not None
                    else None,
                    valuation_method=fields["valuation_method"]
                    if fields["valuation_method"] is not None
                    else None,
                )
            ],
            {BTC: "USD"},
        )


def test_token_migration_transfer_preserves_cost_basis_without_income_or_pnl() -> None:
    ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "10",
                instrument_id=5,
                total_value="100",
                valuation_method="cost_basis",
                fx_rate="10",
            ),
            crypto_tx(
                2,
                "TOKEN_MIGRATION_IN",
                2,
                "20",
                "1",
                instrument_id=6,
                transfer_group_id="mig-1",
                fx_rate="12",
            ),
            crypto_tx(
                3,
                "TOKEN_MIGRATION_OUT",
                2,
                "10",
                "1",
                instrument_id=5,
                transfer_group_id="mig-1",
                fx_rate="12",
            ),
        ],
        {OLD_TOKEN: "USD", NEW_TOKEN: "USD"},
        reporting_currency="TRY",
    )
    old = ledger.asset_states[(OLD_TOKEN, 1)]
    new = ledger.asset_states[(NEW_TOKEN, 1)]
    assert old.quantity == ZERO
    assert old.cost_basis_asset == ZERO
    assert old.realized_pnl_asset == ZERO
    assert old.reward_income_asset == ZERO
    assert new.quantity == D("20")
    assert new.cost_basis_asset == D("100")
    assert new.avg_cost_asset == D("5")
    assert new.avg_cost_fx == D("10")
    assert new.cost_basis_reporting == D("1000")
    assert new.avg_cost_reporting == D("50")
    assert new.realized_pnl_asset == ZERO
    assert new.reward_income_asset == ZERO
    assert ledger.accounts[1].cash_balance == ZERO
    assert ledger.accounts[1].fees_total == ZERO
    assert ledger.accounts[1].reward_income == ZERO
    assert ledger.accounts[1].transaction_count == 3


def test_partial_token_migration_moves_proportional_cost_basis_without_pnl() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "10",
                instrument_id=5,
                total_value="100",
                valuation_method="cost_basis",
            ),
            crypto_tx(
                2,
                "TOKEN_MIGRATION_OUT",
                2,
                "4",
                "1",
                instrument_id=5,
                transfer_group_id="g-1",
            ),
            crypto_tx(
                3,
                "TOKEN_MIGRATION_IN",
                3,
                "4",
                "1",
                instrument_id=6,
                transfer_group_id="g-1",
            ),
        ],
        {OLD_TOKEN: "USD", NEW_TOKEN: "USD"},
    )
    old = ledger.asset_states[(OLD_TOKEN, 1)]
    new = ledger.asset_states[(NEW_TOKEN, 1)]
    assert old.quantity == D("6")
    assert old.cost_basis_asset == D("60")
    assert old.realized_pnl_asset == ZERO
    assert new.quantity == D("4")
    assert new.cost_basis_asset == D("40")
    assert new.avg_cost_asset == D("10")
    assert new.realized_pnl_asset == ZERO
    assert ledger.accounts[1].transaction_count == 3


def test_asset_transfer_errors_are_explicit() -> None:
    opening = crypto_tx(
        1,
        "OPENING_BALANCE",
        1,
        "2",
        instrument_id=5,
        total_value="20",
        valuation_method="cost_basis",
    )
    with pytest.raises(InsufficientPositionError):
        calculate_ledger(
            accounts((1, "USD")),
            [
                opening,
                crypto_tx(
                    2,
                    "TOKEN_MIGRATION_OUT",
                    2,
                    "3",
                    "1",
                    instrument_id=5,
                    transfer_group_id="g",
                ),
                crypto_tx(
                    3,
                    "TOKEN_MIGRATION_IN",
                    3,
                    "3",
                    "1",
                    instrument_id=6,
                    transfer_group_id="g",
                ),
            ],
            {OLD_TOKEN: "USD", NEW_TOKEN: "USD"},
        )
    with pytest.raises(InvalidLedgerEntryError, match="çifti eksik veya çoklu"):
        calculate_ledger(
            accounts((1, "USD")),
            [
                opening,
                crypto_tx(
                    2,
                    "ASSET_TRANSFER_OUT",
                    2,
                    "1",
                    "1",
                    instrument_id=5,
                    transfer_group_id="g",
                ),
            ],
            {OLD_TOKEN: "USD", NEW_TOKEN: "USD"},
        )
    with pytest.raises(InvalidLedgerEntryError, match="çıkışı girişinden sonra"):
        calculate_ledger(
            accounts((1, "USD")),
            [
                opening,
                crypto_tx(
                    2,
                    "ASSET_TRANSFER_OUT",
                    3,
                    "1",
                    "1",
                    instrument_id=5,
                    transfer_group_id="g",
                ),
                crypto_tx(
                    3,
                    "ASSET_TRANSFER_IN",
                    2,
                    "1",
                    "1",
                    instrument_id=5,
                    transfer_group_id="g",
                    account_id=3,
                ),
            ],
            {OLD_TOKEN: "USD", NEW_TOKEN: "USD"},
        )
    with pytest.raises(InvalidLedgerEntryError, match="varlıkta ücret alanında fee 0"):
        calculate_ledger(
            accounts((1, "USD")),
            [
                opening,
                crypto_tx(
                    2,
                    "BUY",
                    2,
                    "1",
                    "10",
                    fee="5",
                    instrument_id=1,
                    fee_instrument_id=4,
                    fee_quantity="1",
                ),
            ],
            {OLD_TOKEN: "USD", BTC: "USD", BNB: "USD"},
        )
    with pytest.raises(InvalidLedgerEntryError, match="Takas birincil ve ikincil"):
        calculate_ledger(
            accounts((1, "USD")),
            [
                opening,
                crypto_tx(2, "SWAP", 2, "1", "10", instrument_id=5),
            ],
            {OLD_TOKEN: "USD"},
        )


def test_ledger_replays_5484_rows_in_single_chronological_pass() -> None:
    """Bulk-import planning benchmark: full replay is linear, not per-row O(n^2)."""
    assets = [AssetKey("instrument", instrument_id) for instrument_id in range(1, 101)]
    asset_currencies = {asset: "USD" for asset in assets}
    t0 = datetime(2023, 1, 1, 10, 0, 0)
    transactions: list[LedgerTransaction] = []
    for idx, asset in enumerate(assets, start=1):
        transactions.append(
            LedgerTransaction(
                id=idx,
                account_id=1,
                transaction_type="OPENING_BALANCE",
                executed_at=t0 + timedelta(minutes=idx),
                quantity=D("1000000"),
                unit_price=D("1"),
                fee=ZERO,
                currency="USD",
                fx_rate=D("10"),
                instrument_id=asset.id,
                total_value=D("1000000"),
                valuation_method="cost_basis",
            )
        )
    seq = 101
    tstart = t0 + timedelta(days=1)
    for i in range(5384):
        asset = assets[i % 100]
        is_buy = i % 2 == 0
        transactions.append(
            LedgerTransaction(
                id=seq,
                account_id=1,
                transaction_type="BUY" if is_buy else "SELL",
                executed_at=tstart + timedelta(seconds=seq),
                quantity=D("0.5"),
                unit_price=D("2") if is_buy else D("3"),
                fee=D("0.01"),
                currency="USD",
                fx_rate=D("10"),
                instrument_id=asset.id,
            )
        )
        seq += 1
    assert len(transactions) == 5484
    ledger = calculate_ledger(
        accounts((1, "TRY")),
        transactions,
        asset_currencies,
        reporting_currency="TRY",
        reporting_fx=FxTable({("USD", "TRY"): D("10")}),
    )
    assert ledger.accounts[1].transaction_count == 5484
    assert len(ledger.asset_states) == 100
    assert all(state.quantity > ZERO for state in ledger.asset_states.values())
    assert all(state.realized_pnl_reporting is not None for state in ledger.asset_states.values())


def test_unknown_cost_opening_is_distinct_from_known_zero_cost() -> None:
    ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "10",
                instrument_id=1,
                total_value=None,
                valuation_method=None,
                fx_rate="10",
            ),
            crypto_tx(
                2,
                "OPENING_BALANCE",
                2,
                "5",
                instrument_id=2,
                total_value="0",
                valuation_method="cost_basis",
                fx_rate="10",
            ),
        ],
        {BTC: "USD", ETH: "USD"},
        reporting_currency="TRY",
    )
    unknown = ledger.asset_states[(BTC, 1)]
    known_zero = ledger.asset_states[(ETH, 1)]
    assert unknown.quantity == D("10")
    assert unknown.cost_basis_asset is None
    assert unknown.avg_cost_asset is None
    assert unknown.avg_cost_fx is None
    assert unknown.cost_basis_reporting is None
    assert unknown.avg_cost_reporting is None
    assert unknown.reward_income_asset == ZERO
    assert unknown.realized_pnl_asset == ZERO
    assert unknown.realized_pnl_account == ZERO
    assert unknown.realized_pnl_reporting == ZERO
    # Known zero cost remains a known numeric zero (not None/unknown).
    assert known_zero.quantity == D("5")
    assert known_zero.cost_basis_asset == ZERO
    assert known_zero.avg_cost_asset == ZERO
    assert known_zero.cost_basis_reporting == ZERO
    assert known_zero.reward_income_asset == ZERO
    assert known_zero.realized_pnl_asset == ZERO
    assert ledger.accounts[1].cash_balance == ZERO
    assert ledger.accounts[1].reward_income == ZERO
    assert ledger.accounts[1].transaction_count == 2


def test_unknown_cost_sale_keeps_quantity_and_cash_known_but_realized_unknown() -> None:
    ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "10",
                instrument_id=1,
                total_value=None,
                valuation_method=None,
                fx_rate="10",
            ),
            crypto_tx(2, "SELL", 2, "4", "100", instrument_id=1, fx_rate="12"),
            crypto_tx(3, "SELL", 3, "6", "110", instrument_id=1, fx_rate="13"),
            crypto_tx(4, "BUY", 4, "2", "50", instrument_id=1, fx_rate="13"),
        ],
        {BTC: "USD"},
        reporting_currency="TRY",
    )
    btc = ledger.asset_states[(BTC, 1)]
    # Unknown-cost lots were fully disposed; a later known buy restores known
    # position WAC, but cumulative realized P&L remains unknown historically.
    assert btc.quantity == D("2")
    assert btc.cost_basis_asset == D("100")
    assert btc.avg_cost_asset == D("50")
    assert btc.avg_cost_fx == D("13")
    assert btc.cost_basis_reporting == D("1300")
    assert btc.avg_cost_reporting == D("650")
    assert btc.realized_pnl_asset is None
    assert btc.realized_pnl_account is None
    assert btc.realized_pnl_reporting is None
    assert btc.realized_price_effect_account is None
    assert btc.realized_fx_effect_account is None
    # Proceeds/cash are known: 4*100*12 + 6*110*13 - 2*50*13 = 12080 TRY.
    assert ledger.accounts[1].cash_balance == D("12080")
    assert ledger.accounts[1].fees_total == ZERO
    assert ledger.accounts[1].transaction_count == 4


def test_unknown_cost_partial_sale_stays_unknown_and_mixing_buy_keeps_wac_unknown() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "10",
                instrument_id=1,
                total_value=None,
                valuation_method=None,
            ),
            crypto_tx(2, "SELL", 2, "4", "100", instrument_id=1),
            crypto_tx(3, "BUY", 3, "5", "80", instrument_id=1),
        ],
        {BTC: "USD"},
    )
    btc = ledger.asset_states[(BTC, 1)]
    assert btc.quantity == D("11")
    assert btc.cost_basis_asset is None
    assert btc.avg_cost_asset is None
    assert btc.total_bought_quantity == D("5")
    assert btc.realized_pnl_asset is None
    assert btc.realized_pnl_account is None
    assert ledger.accounts[1].cash_balance == D("400") - D("400")
    assert ledger.accounts[1].transaction_count == 3


def test_unknown_cost_transfer_and_token_migration_preserve_unknown_without_pnl() -> None:
    ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "10",
                instrument_id=5,
                total_value=None,
                valuation_method=None,
                fx_rate="10",
            ),
            crypto_tx(
                2,
                "TOKEN_MIGRATION_OUT",
                2,
                "10",
                "1",
                instrument_id=5,
                transfer_group_id="unknown-mig",
                fx_rate="12",
            ),
            crypto_tx(
                3,
                "TOKEN_MIGRATION_IN",
                3,
                "20",
                "1",
                instrument_id=6,
                transfer_group_id="unknown-mig",
                fx_rate="12",
                account_id=1,
            ),
        ],
        {OLD_TOKEN: "USD", NEW_TOKEN: "USD"},
        reporting_currency="TRY",
    )
    old = ledger.asset_states[(OLD_TOKEN, 1)]
    new = ledger.asset_states[(NEW_TOKEN, 1)]
    assert old.quantity == ZERO
    assert old.cost_basis_asset is None
    assert old.cost_basis_reporting is None
    assert old.realized_pnl_asset == ZERO
    assert old.realized_pnl_account == ZERO
    assert old.realized_pnl_reporting == ZERO
    assert new.quantity == D("20")
    assert new.cost_basis_asset is None
    assert new.avg_cost_asset is None
    assert new.avg_cost_fx is None
    assert new.cost_basis_reporting is None
    assert new.avg_cost_reporting is None
    assert new.realized_pnl_asset == ZERO
    assert new.realized_pnl_account == ZERO
    assert new.realized_pnl_reporting == ZERO
    assert new.reward_income_asset == ZERO
    assert ledger.accounts[1].cash_balance == ZERO
    assert ledger.accounts[1].fees_total == ZERO
    assert ledger.accounts[1].transaction_count == 3


def test_unknown_cost_sale_with_known_fee_acquires_secondary_with_known_cost() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "10",
                instrument_id=1,
                total_value=None,
                valuation_method=None,
            ),
            crypto_tx(
                2,
                "SELL",
                2,
                "2",
                "100",
                fee="10",
                instrument_id=1,
                secondary_instrument_id=2,
                secondary_quantity="5",
            ),
        ],
        {BTC: "USD", ETH: "USD"},
    )
    btc = ledger.asset_states[(BTC, 1)]
    eth = ledger.asset_states[(ETH, 1)]
    assert btc.quantity == D("8")
    assert btc.cost_basis_asset is None
    assert btc.realized_pnl_asset is None
    assert btc.fees_asset == D("10")
    assert eth.quantity == D("5")
    assert eth.cost_basis_asset == D("190")
    assert eth.avg_cost_asset == D("38")
    assert eth.realized_pnl_asset == ZERO
    assert ledger.accounts[1].fees_total == D("10")
    assert ledger.accounts[1].cash_balance == ZERO


def test_unknown_cost_asset_cannot_silently_value_fee() -> None:
    with pytest.raises(InvalidLedgerEntryError, match="Ücret varlığının maliyet tabanı bilinmiyor"):
        calculate_ledger(
            accounts((1, "USD")),
            [
                crypto_tx(
                    1,
                    "OPENING_BALANCE",
                    1,
                    "10",
                    instrument_id=4,
                    total_value=None,
                    valuation_method=None,
                ),
                crypto_tx(
                    2,
                    "BUY",
                    2,
                    "1",
                    "10",
                    instrument_id=1,
                    fee_instrument_id=4,
                    fee_quantity="1",
                ),
            ],
            {BTC: "USD", BNB: "USD"},
        )


def test_unknown_cost_view_keeps_market_value_known_and_cost_metrics_null() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "10",
                instrument_id=1,
                total_value=None,
                valuation_method=None,
            )
        ],
        {BTC: "USD"},
        reporting_currency="USD",
    )
    view = build_portfolio_view(
        ledger,
        display_currency="USD",
        asset_meta={
            BTC: AssetMeta(
                key=BTC,
                symbol="BTC",
                name="Bitcoin",
                asset_kind="instrument",
                currency="USD",
                detail="CRYPTO",
            )
        },
        quotes={BTC: AssetQuote(price=D("100"), price_date=days(1).date(), source="test")},
        fx=FxTable({}),
        as_of_date=days(1).date(),
    )
    position = view.positions[0]
    assert position.quantity == D("10")
    assert position.market_value == D("1000")
    assert position.market_value_display == D("1000")
    assert position.cost_basis is None
    assert position.avg_cost is None
    assert position.unrealized_pnl is None
    assert position.cost_basis_display is None
    assert position.cost_basis_reporting is None
    assert position.unrealized_pnl_reporting is None
    assert position.realized_pnl == ZERO
    assert "unknown_cost_basis" in position.warnings
    assert view.summary.total_value == D("1000")
    assert view.summary.total_cost_basis is None
    assert view.summary.unrealized_pnl is None
    assert view.summary.realized_pnl == ZERO

    zero_ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "10",
                instrument_id=1,
                total_value="0",
                valuation_method="cost_basis",
            )
        ],
        {BTC: "USD"},
        reporting_currency="USD",
    )
    zero_view = build_portfolio_view(
        zero_ledger,
        display_currency="USD",
        asset_meta={
            BTC: AssetMeta(
                key=BTC,
                symbol="BTC",
                name="Bitcoin",
                asset_kind="instrument",
                currency="USD",
                detail="CRYPTO",
            )
        },
        quotes={BTC: AssetQuote(price=D("100"), price_date=days(1).date(), source="test")},
        fx=FxTable({}),
        as_of_date=days(1).date(),
    )
    zero_position = zero_view.positions[0]
    assert zero_position.cost_basis == ZERO
    assert zero_position.avg_cost == ZERO
    assert zero_position.unrealized_pnl == D("1000")
    assert zero_position.cost_basis_display == ZERO
    assert zero_position.cost_basis_reporting == ZERO
    assert "unknown_cost_basis" not in zero_position.warnings
    assert zero_view.summary.total_cost_basis == ZERO
    assert zero_view.summary.unrealized_pnl == D("1000")


def test_unknown_cost_sale_view_returns_null_realized_pnl_in_all_currencies() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "10",
                instrument_id=1,
                total_value=None,
                valuation_method=None,
            ),
            crypto_tx(2, "SELL", 2, "4", "100", instrument_id=1),
        ],
        {BTC: "USD"},
        reporting_currency="USD",
    )
    view = build_portfolio_view(
        ledger,
        display_currency="USD",
        asset_meta={
            BTC: AssetMeta(
                key=BTC,
                symbol="BTC",
                name="Bitcoin",
                asset_kind="instrument",
                currency="USD",
                detail="CRYPTO",
            )
        },
        quotes={BTC: AssetQuote(price=D("120"), price_date=days(2).date(), source="test")},
        fx=FxTable({}),
        as_of_date=days(2).date(),
    )
    position = view.positions[0]
    assert position.quantity == D("6")
    assert position.cost_basis is None
    assert position.realized_pnl is None
    assert position.realized_pnl_display is None
    assert position.market_value == D("720")
    assert view.summary.realized_pnl is None
    assert view.summary.realized_pnl_reporting is None
    assert view.summary.realized_price_effect is None
    assert view.summary.realized_fx_effect is None


def test_internal_asset_transfer_moves_cost_basis_across_accounts_without_pnl() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD"), (2, "USD")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "10",
                instrument_id=5,
                total_value="100",
                valuation_method="cost_basis",
                account_id=1,
            ),
            crypto_tx(
                2,
                "ASSET_TRANSFER_OUT",
                2,
                "4",
                "1",
                instrument_id=5,
                transfer_group_id="internal-1",
                account_id=1,
            ),
            crypto_tx(
                3,
                "ASSET_TRANSFER_IN",
                2,
                "4",
                "1",
                instrument_id=5,
                transfer_group_id="internal-1",
                account_id=2,
            ),
        ],
        {OLD_TOKEN: "USD"},
    )
    source = ledger.asset_states[(OLD_TOKEN, 1)]
    destination = ledger.asset_states[(OLD_TOKEN, 2)]
    assert source.quantity == D("6")
    assert source.cost_basis_asset == D("60")
    assert source.realized_pnl_asset == ZERO
    assert destination.quantity == D("4")
    assert destination.cost_basis_asset == D("40")
    assert destination.realized_pnl_asset == ZERO
    assert ledger.accounts[1].cash_balance == ZERO
    assert ledger.accounts[2].cash_balance == ZERO


def test_internal_asset_transfer_preserves_unknown_and_known_zero_cost() -> None:
    unknown_ledger = calculate_ledger(
        accounts((1, "USD"), (2, "USD")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "5",
                instrument_id=5,
                total_value=None,
                valuation_method=None,
                account_id=1,
            ),
            crypto_tx(
                2,
                "ASSET_TRANSFER_OUT",
                2,
                "2",
                "1",
                instrument_id=5,
                transfer_group_id="internal-unknown",
                account_id=1,
            ),
            crypto_tx(
                3,
                "ASSET_TRANSFER_IN",
                2,
                "2",
                "1",
                instrument_id=5,
                transfer_group_id="internal-unknown",
                account_id=2,
            ),
        ],
        {OLD_TOKEN: "USD"},
    )
    assert unknown_ledger.asset_states[(OLD_TOKEN, 1)].quantity == D("3")
    assert unknown_ledger.asset_states[(OLD_TOKEN, 1)].cost_basis_asset is None
    assert unknown_ledger.asset_states[(OLD_TOKEN, 2)].quantity == D("2")
    assert unknown_ledger.asset_states[(OLD_TOKEN, 2)].cost_basis_asset is None
    assert unknown_ledger.asset_states[(OLD_TOKEN, 2)].realized_pnl_asset == ZERO

    zero_ledger = calculate_ledger(
        accounts((1, "USD"), (2, "USD")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "5",
                instrument_id=5,
                total_value="0",
                valuation_method="cost_basis",
                account_id=1,
            ),
            crypto_tx(
                2,
                "ASSET_TRANSFER_OUT",
                2,
                "2",
                "1",
                instrument_id=5,
                transfer_group_id="internal-zero",
                account_id=1,
            ),
            crypto_tx(
                3,
                "ASSET_TRANSFER_IN",
                2,
                "2",
                "1",
                instrument_id=5,
                transfer_group_id="internal-zero",
                account_id=2,
            ),
        ],
        {OLD_TOKEN: "USD"},
    )
    assert zero_ledger.asset_states[(OLD_TOKEN, 1)].cost_basis_asset == ZERO
    assert zero_ledger.asset_states[(OLD_TOKEN, 2)].cost_basis_asset == ZERO
    assert zero_ledger.asset_states[(OLD_TOKEN, 2)].avg_cost_asset == ZERO


def test_reward_income_views_keep_closed_history_and_do_not_change_valuation_metrics() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD"), (2, "USD")),
        [
            crypto_tx(
                1,
                "REWARD",
                1,
                "5",
                "50",
                instrument_id=1,
                total_value="250",
                valuation_method="manual_value",
                account_id=1,
            ),
            crypto_tx(
                2,
                "REWARD",
                1,
                "2",
                "60",
                instrument_id=2,
                total_value="120",
                valuation_method="manual_value",
                account_id=1,
            ),
            crypto_tx(
                3,
                "REWARD",
                1,
                "3",
                "30",
                instrument_id=1,
                total_value="90",
                valuation_method="manual_value",
                account_id=2,
            ),
            crypto_tx(4, "SELL", 2, "5", "50", instrument_id=1, account_id=1),
            crypto_tx(5, "SELL", 2, "2", "60", instrument_id=2, account_id=1),
        ],
        {BTC: "USD", ETH: "USD"},
        reporting_currency="USD",
    )
    view = build_portfolio_view(
        ledger,
        display_currency="USD",
        asset_meta={
            BTC: AssetMeta(
                key=BTC,
                symbol="BTC",
                name="Bitcoin",
                asset_kind="instrument",
                currency="USD",
                detail="CRYPTO",
            ),
            ETH: AssetMeta(
                key=ETH,
                symbol="ETH",
                name="Ethereum",
                asset_kind="instrument",
                currency="USD",
                detail="CRYPTO",
            ),
        },
        quotes={
            BTC: AssetQuote(price=D("60"), price_date=days(2).date(), source="test"),
            ETH: AssetQuote(price=D("70"), price_date=days(2).date(), source="test"),
        },
        fx=FxTable({}),
        as_of_date=days(2).date(),
    )
    assert [position.symbol for position in view.positions] == ["BTC"]
    btc = view.positions[0]
    assert btc.quantity == D("3")
    assert btc.reward_income == D("340")
    assert btc.reward_income_display == D("340")
    assert btc.reward_income_reporting == D("340")
    assert btc.cost_basis == D("90")
    assert btc.market_value == D("180")
    assert btc.realized_pnl == ZERO

    account_views = {account.account_id: account for account in view.accounts}
    assert account_views[1].reward_income == D("370")
    assert account_views[1].reward_income_display == D("370")
    assert account_views[1].reward_income_reporting == D("370")
    assert account_views[2].reward_income == D("90")
    assert account_views[2].reward_income_display == D("90")
    assert account_views[2].reward_income_reporting == D("90")

    summary = view.summary
    assert summary.reward_income == D("460")
    assert summary.reward_income_reporting == D("460")
    assert summary.total_cash_value == D("370")
    assert summary.total_positions_value == D("180")
    assert summary.total_value == D("550")
    assert summary.total_cost_basis == D("90")
    assert summary.realized_pnl == ZERO
    assert summary.dividend_income == ZERO
    assert summary.return_pct_reporting == D("100")


def test_zero_reward_income_stays_numeric_zero_in_all_views() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            crypto_tx(
                1,
                "REWARD",
                1,
                "10",
                "0",
                instrument_id=1,
                total_value="0",
                valuation_method="zero_cost",
            )
        ],
        {BTC: "USD"},
        reporting_currency="USD",
    )
    view = build_portfolio_view(
        ledger,
        display_currency="USD",
        asset_meta={
            BTC: AssetMeta(
                key=BTC,
                symbol="BTC",
                name="Bitcoin",
                asset_kind="instrument",
                currency="USD",
                detail="CRYPTO",
            )
        },
        quotes={BTC: AssetQuote(price=D("1"), price_date=days(1).date(), source="test")},
        fx=FxTable({}),
        as_of_date=days(1).date(),
    )
    position = view.positions[0]
    account_view = view.accounts[0]
    assert position.reward_income == ZERO
    assert position.reward_income_display == ZERO
    assert position.reward_income_reporting == ZERO
    assert account_view.reward_income == ZERO
    assert account_view.reward_income_display == ZERO
    assert account_view.reward_income_reporting == ZERO
    assert view.summary.reward_income == ZERO
    assert view.summary.reward_income_reporting == ZERO


def test_missing_reward_fx_remains_null_with_warnings() -> None:
    ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            crypto_tx(
                1,
                "REWARD",
                1,
                "5",
                "20",
                instrument_id=1,
                total_value="100",
                valuation_method="manual_value",
                fx_rate="32.5",
            )
        ],
        {BTC: "USD"},
        reporting_currency="EUR",
        reporting_fx=FxTable({}),
    )
    view = build_portfolio_view(
        ledger,
        display_currency="EUR",
        asset_meta={
            BTC: AssetMeta(
                key=BTC,
                symbol="BTC",
                name="Bitcoin",
                asset_kind="instrument",
                currency="USD",
                detail="CRYPTO",
            )
        },
        quotes={BTC: AssetQuote(price=D("30"), price_date=days(1).date(), source="test")},
        fx=FxTable({}),
        as_of_date=days(1).date(),
    )
    position = view.positions[0]
    account_view = view.accounts[0]
    summary = view.summary
    assert position.reward_income == D("100")
    assert position.reward_income_display is None
    assert position.reward_income_reporting is None
    assert "missing_fx" in position.warnings
    assert "missing_historical_fx" in position.warnings
    assert any(
        detail.code == "missing_historical_fx" and detail.context == "reward_income"
        for detail in position.warning_details
    )
    assert account_view.reward_income == D("3250")
    assert account_view.reward_income_display is None
    assert account_view.reward_income_reporting is None
    assert "missing_fx" in account_view.warnings
    assert "missing_historical_fx" in account_view.warnings
    assert any(
        detail.code == "missing_historical_fx" and detail.context == "reward_income"
        for detail in account_view.warning_details
    )
    assert summary.reward_income is None
    assert summary.reward_income_reporting is None
    assert "missing_fx" in summary.warnings
    assert "missing_historical_fx" in summary.warnings


def test_internal_asset_transfer_rejects_invalid_pairs() -> None:
    opening = crypto_tx(
        1,
        "OPENING_BALANCE",
        1,
        "10",
        instrument_id=5,
        total_value="100",
        valuation_method="cost_basis",
        account_id=1,
    )
    with pytest.raises(InvalidLedgerEntryError, match="farklı hesaplar"):
        calculate_ledger(
            accounts((1, "USD")),
            [
                opening,
                crypto_tx(
                    2,
                    "ASSET_TRANSFER_OUT",
                    2,
                    "4",
                    "1",
                    instrument_id=5,
                    transfer_group_id="same-account",
                    account_id=1,
                ),
                crypto_tx(
                    3,
                    "ASSET_TRANSFER_IN",
                    2,
                    "4",
                    "1",
                    instrument_id=5,
                    transfer_group_id="same-account",
                    account_id=1,
                ),
            ],
            {OLD_TOKEN: "USD"},
        )
    with pytest.raises(InvalidLedgerEntryError, match="aynı varlıkla"):
        calculate_ledger(
            accounts((1, "USD"), (2, "USD")),
            [
                opening,
                crypto_tx(
                    2,
                    "ASSET_TRANSFER_OUT",
                    2,
                    "4",
                    "1",
                    instrument_id=5,
                    transfer_group_id="different-asset",
                    account_id=1,
                ),
                crypto_tx(
                    3,
                    "ASSET_TRANSFER_IN",
                    2,
                    "4",
                    "1",
                    instrument_id=6,
                    transfer_group_id="different-asset",
                    account_id=2,
                ),
            ],
            {OLD_TOKEN: "USD", NEW_TOKEN: "USD"},
        )
    with pytest.raises(InvalidLedgerEntryError, match="miktarları aynı"):
        calculate_ledger(
            accounts((1, "USD"), (2, "USD")),
            [
                opening,
                crypto_tx(
                    2,
                    "ASSET_TRANSFER_OUT",
                    2,
                    "4",
                    "1",
                    instrument_id=5,
                    transfer_group_id="quantity-mismatch",
                    account_id=1,
                ),
                crypto_tx(
                    3,
                    "ASSET_TRANSFER_IN",
                    2,
                    "3",
                    "1",
                    instrument_id=5,
                    transfer_group_id="quantity-mismatch",
                    account_id=2,
                ),
            ],
            {OLD_TOKEN: "USD"},
        )


def test_external_transfers_handle_known_zero_and_unknown_cost_without_pnl() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "10",
                instrument_id=5,
                total_value="100",
                valuation_method="cost_basis",
            ),
            crypto_tx(
                2,
                "EXTERNAL_TRANSFER_OUT",
                2,
                "4",
                "1",
                instrument_id=5,
            ),
            crypto_tx(
                3,
                "EXTERNAL_TRANSFER_IN",
                3,
                "4",
                "1",
                instrument_id=5,
                total_value="80",
                valuation_method="cost_basis",
            ),
            crypto_tx(
                4,
                "EXTERNAL_TRANSFER_IN",
                4,
                "5",
                "1",
                instrument_id=6,
                total_value="0",
                valuation_method="cost_basis",
            ),
            crypto_tx(
                5,
                "EXTERNAL_TRANSFER_IN",
                5,
                "2",
                "1",
                instrument_id=2,
            ),
            crypto_tx(
                6,
                "EXTERNAL_TRANSFER_OUT",
                6,
                "1",
                "1",
                instrument_id=2,
            ),
            crypto_tx(
                7,
                "EXTERNAL_TRANSFER_IN",
                7,
                "2",
                "1",
                instrument_id=2,
                total_value="50",
                valuation_method="cost_basis",
            ),
        ],
        {OLD_TOKEN: "USD", NEW_TOKEN: "USD", ETH: "USD"},
    )
    known = ledger.asset_states[(OLD_TOKEN, 1)]
    assert known.quantity == D("10")
    assert known.cost_basis_asset == D("140")
    assert known.avg_cost_asset == D("14")
    assert known.realized_pnl_asset == ZERO
    zero = ledger.asset_states[(NEW_TOKEN, 1)]
    assert zero.quantity == D("5")
    assert zero.cost_basis_asset == ZERO
    assert zero.realized_pnl_asset == ZERO
    unknown = ledger.asset_states[(ETH, 1)]
    assert unknown.quantity == D("3")
    assert unknown.cost_basis_asset is None
    assert unknown.avg_cost_asset is None
    assert unknown.realized_pnl_asset == ZERO
    assert ledger.accounts[1].cash_balance == ZERO
    assert ledger.accounts[1].fees_total == ZERO


def test_external_transfer_validation_rejects_forbidden_fields() -> None:
    opening = crypto_tx(
        1,
        "OPENING_BALANCE",
        1,
        "10",
        instrument_id=5,
        total_value="100",
        valuation_method="cost_basis",
    )
    with pytest.raises(InvalidLedgerEntryError, match="birlikte verilmelidir"):
        calculate_ledger(
            accounts((1, "USD")),
            [
                opening,
                crypto_tx(
                    2,
                    "EXTERNAL_TRANSFER_IN",
                    2,
                    "2",
                    "1",
                    instrument_id=5,
                    total_value="20",
                ),
            ],
            {OLD_TOKEN: "USD"},
        )
    with pytest.raises(InvalidLedgerEntryError, match="kullanılamaz"):
        calculate_ledger(
            accounts((1, "USD")),
            [
                opening,
                crypto_tx(
                    2,
                    "EXTERNAL_TRANSFER_OUT",
                    2,
                    "2",
                    "1",
                    instrument_id=5,
                    total_value="20",
                    valuation_method="cost_basis",
                ),
            ],
            {OLD_TOKEN: "USD"},
        )
    with pytest.raises(InvalidLedgerEntryError, match="transfer_group_id"):
        calculate_ledger(
            accounts((1, "USD")),
            [
                opening,
                crypto_tx(
                    2,
                    "EXTERNAL_TRANSFER_OUT",
                    2,
                    "2",
                    "1",
                    instrument_id=5,
                    transfer_group_id="not-allowed",
                ),
            ],
            {OLD_TOKEN: "USD"},
        )


def test_token_migration_merges_into_existing_target_and_preserves_unknown() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "100",
                "5",
                instrument_id=5,
                total_value="500",
                valuation_method="cost_basis",
            ),
            crypto_tx(
                2,
                "OPENING_BALANCE",
                1,
                "20",
                "5",
                instrument_id=6,
                total_value="100",
                valuation_method="cost_basis",
            ),
            crypto_tx(
                3,
                "TOKEN_MIGRATION_IN",
                2,
                "50",
                "1",
                instrument_id=6,
                transfer_group_id="migration-merge",
            ),
            crypto_tx(
                4,
                "TOKEN_MIGRATION_OUT",
                2,
                "40",
                "1",
                instrument_id=5,
                transfer_group_id="migration-merge",
            ),
        ],
        {OLD_TOKEN: "USD", NEW_TOKEN: "USD"},
    )
    source = ledger.asset_states[(OLD_TOKEN, 1)]
    target = ledger.asset_states[(NEW_TOKEN, 1)]
    assert source.quantity == D("60")
    assert source.cost_basis_asset == D("300")
    assert source.avg_cost_asset == D("5")
    assert target.quantity == D("70")
    assert target.cost_basis_asset == D("300")
    assert target.avg_cost_asset == D("300") / D("70")
    assert source.realized_pnl_asset == ZERO
    assert target.realized_pnl_asset == ZERO

    unknown_ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "10",
                instrument_id=5,
            ),
            crypto_tx(
                2,
                "OPENING_BALANCE",
                1,
                "5",
                "10",
                instrument_id=6,
                total_value="50",
                valuation_method="cost_basis",
            ),
            crypto_tx(
                3,
                "TOKEN_MIGRATION_OUT",
                2,
                "4",
                "1",
                instrument_id=5,
                transfer_group_id="migration-unknown",
            ),
            crypto_tx(
                4,
                "TOKEN_MIGRATION_IN",
                2,
                "3",
                "1",
                instrument_id=6,
                transfer_group_id="migration-unknown",
            ),
        ],
        {OLD_TOKEN: "USD", NEW_TOKEN: "USD"},
    )
    assert unknown_ledger.asset_states[(OLD_TOKEN, 1)].quantity == D("6")
    assert unknown_ledger.asset_states[(OLD_TOKEN, 1)].cost_basis_asset is None
    target_unknown = unknown_ledger.asset_states[(NEW_TOKEN, 1)]
    assert target_unknown.quantity == D("8")
    assert target_unknown.cost_basis_asset is None
    assert target_unknown.avg_cost_asset is None
    assert target_unknown.realized_pnl_asset == ZERO

    zero_ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "5",
                instrument_id=5,
                total_value="0",
                valuation_method="cost_basis",
            ),
            crypto_tx(
                2,
                "OPENING_BALANCE",
                1,
                "2",
                "10",
                instrument_id=6,
                total_value="20",
                valuation_method="cost_basis",
            ),
            crypto_tx(
                3,
                "TOKEN_MIGRATION_OUT",
                2,
                "2",
                "1",
                instrument_id=5,
                transfer_group_id="migration-zero",
            ),
            crypto_tx(
                4,
                "TOKEN_MIGRATION_IN",
                2,
                "2",
                "1",
                instrument_id=6,
                transfer_group_id="migration-zero",
            ),
        ],
        {OLD_TOKEN: "USD", NEW_TOKEN: "USD"},
    )
    assert zero_ledger.asset_states[(OLD_TOKEN, 1)].quantity == D("3")
    assert zero_ledger.asset_states[(OLD_TOKEN, 1)].cost_basis_asset == ZERO
    zero_target = zero_ledger.asset_states[(NEW_TOKEN, 1)]
    assert zero_target.quantity == D("4")
    assert zero_target.cost_basis_asset == D("20")
    assert zero_target.avg_cost_asset == D("5")


def test_token_migration_rejects_same_account_mismatch_fee_and_total_value() -> None:
    opening = crypto_tx(
        1,
        "OPENING_BALANCE",
        1,
        "10",
        instrument_id=5,
        total_value="100",
        valuation_method="cost_basis",
        account_id=1,
    )
    with pytest.raises(InvalidLedgerEntryError, match="aynı hesapta"):
        calculate_ledger(
            accounts((1, "USD"), (2, "USD")),
            [
                opening,
                crypto_tx(
                    2,
                    "TOKEN_MIGRATION_OUT",
                    2,
                    "4",
                    "1",
                    instrument_id=5,
                    transfer_group_id="migration-cross-account",
                    account_id=1,
                ),
                crypto_tx(
                    3,
                    "TOKEN_MIGRATION_IN",
                    2,
                    "4",
                    "1",
                    instrument_id=6,
                    transfer_group_id="migration-cross-account",
                    account_id=2,
                ),
            ],
            {OLD_TOKEN: "USD", NEW_TOKEN: "USD"},
        )
    with pytest.raises(InvalidLedgerEntryError, match="farklı varlıklar"):
        calculate_ledger(
            accounts((1, "USD")),
            [
                opening,
                crypto_tx(
                    2,
                    "TOKEN_MIGRATION_OUT",
                    2,
                    "4",
                    "1",
                    instrument_id=5,
                    transfer_group_id="migration-same-asset",
                ),
                crypto_tx(
                    3,
                    "TOKEN_MIGRATION_IN",
                    2,
                    "4",
                    "1",
                    instrument_id=5,
                    transfer_group_id="migration-same-asset",
                ),
            ],
            {OLD_TOKEN: "USD"},
        )
    with pytest.raises(InvalidLedgerEntryError, match="kullanılamaz"):
        calculate_ledger(
            accounts((1, "USD")),
            [
                opening,
                crypto_tx(
                    2,
                    "TOKEN_MIGRATION_OUT",
                    2,
                    "4",
                    "1",
                    instrument_id=5,
                    transfer_group_id="migration-value",
                    total_value="20",
                    valuation_method="cost_basis",
                ),
                crypto_tx(
                    3,
                    "TOKEN_MIGRATION_IN",
                    2,
                    "4",
                    "1",
                    instrument_id=6,
                    transfer_group_id="migration-value",
                ),
            ],
            {OLD_TOKEN: "USD", NEW_TOKEN: "USD"},
        )
    with pytest.raises(InvalidLedgerEntryError, match="ücret alanı 0"):
        calculate_ledger(
            accounts((1, "USD")),
            [
                opening,
                crypto_tx(
                    2,
                    "TOKEN_MIGRATION_OUT",
                    2,
                    "4",
                    "1",
                    fee="1",
                    instrument_id=5,
                    transfer_group_id="migration-fee",
                ),
                crypto_tx(
                    3,
                    "TOKEN_MIGRATION_IN",
                    2,
                    "4",
                    "1",
                    instrument_id=6,
                    transfer_group_id="migration-fee",
                ),
            ],
            {OLD_TOKEN: "USD", NEW_TOKEN: "USD"},
        )


# ---------------------------------------------------------------------------
# M10 Stage 3: Small Asset Exchange accounting
# ---------------------------------------------------------------------------


def test_small_asset_exchange_known_value_realizes_pnl_and_sets_bnb_cost() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "10",
                instrument_id=5,
                total_value="100",
                valuation_method="cost_basis",
            ),
            crypto_tx(
                2,
                "SMALL_ASSET_EXCHANGE",
                2,
                "4",
                "1",
                instrument_id=5,
                secondary_instrument_id=4,
                secondary_quantity="0.5",
                total_value="50",
                valuation_method="manual_value",
            ),
        ],
        CRYPTO_USD,
    )
    source = ledger.asset_states[(OLD_TOKEN, 1)]
    bnb = ledger.asset_states[(BNB, 1)]
    assert source.quantity == D("6")
    assert source.cost_basis_asset == D("60")
    assert source.realized_pnl_asset == D("10")
    assert source.realized_pnl_account == D("10")
    assert source.fees_asset == ZERO
    assert bnb.quantity == D("0.5")
    assert bnb.cost_basis_asset == D("50")
    assert bnb.avg_cost_asset == D("100")
    assert bnb.realized_pnl_asset == ZERO
    assert ledger.accounts[1].cash_balance == ZERO
    assert ledger.accounts[1].fees_total == ZERO


def test_small_asset_exchange_unknown_value_removes_wac_and_nulls_realized_pnl() -> None:
    ledger = calculate_ledger(
        accounts((1, "TRY")),
        [
            crypto_tx(
                1,
                "OPENING_BALANCE",
                1,
                "10",
                instrument_id=5,
                total_value="100",
                valuation_method="cost_basis",
                fx_rate="10",
            ),
            # Prior known realized P&L must become NULL after unknown-value event.
            crypto_tx(2, "SELL", 1, "1", "20", instrument_id=5, fx_rate="10", hour=11),
            crypto_tx(
                3,
                "SMALL_ASSET_EXCHANGE",
                2,
                "4",
                "1",
                instrument_id=5,
                secondary_instrument_id=4,
                secondary_quantity="0.5",
                fx_rate="10",
            ),
        ],
        CRYPTO_USD,
        reporting_currency="TRY",
        reporting_fx=FxTable({("USD", "TRY"): D("10")}),
    )
    source = ledger.asset_states[(OLD_TOKEN, 1)]
    bnb = ledger.asset_states[(BNB, 1)]
    assert source.quantity == D("5")
    assert source.cost_basis_asset == D("50")
    assert source.avg_cost_asset == D("10")
    assert source.realized_pnl_asset is None
    assert source.realized_pnl_account is None
    assert source.realized_price_effect_account is None
    assert source.realized_fx_effect_account is None
    assert source.realized_pnl_reporting is None
    assert source.realized_price_effect_reporting is None
    assert source.realized_fx_effect_reporting is None
    assert bnb.quantity == D("0.5")
    assert bnb.cost_basis_asset is None
    assert bnb.avg_cost_asset is None
    assert bnb.cost_basis_reporting is None


def test_small_asset_exchange_known_value_with_unknown_source_cost_nulls_pnl() -> None:
    ledger = calculate_ledger(
        accounts((1, "USD")),
        [
            crypto_tx(1, "OPENING_BALANCE", 1, "10", instrument_id=5),
            crypto_tx(
                2,
                "SMALL_ASSET_EXCHANGE",
                2,
                "4",
                "1",
                instrument_id=5,
                secondary_instrument_id=4,
                secondary_quantity="0.5",
                total_value="50",
                valuation_method="verified_price",
            ),
        ],
        CRYPTO_USD,
    )
    source = ledger.asset_states[(OLD_TOKEN, 1)]
    bnb = ledger.asset_states[(BNB, 1)]
    assert source.quantity == D("6")
    assert source.cost_basis_asset is None
    assert source.realized_pnl_asset is None
    assert bnb.quantity == D("0.5")
    assert bnb.cost_basis_asset == D("50")
    assert bnb.avg_cost_asset == D("100")


def test_small_asset_exchange_validation_rules() -> None:
    base = [
        crypto_tx(
            1,
            "OPENING_BALANCE",
            1,
            "10",
            instrument_id=5,
            total_value="100",
            valuation_method="cost_basis",
        )
    ]
    with pytest.raises(InvalidLedgerEntryError, match="ikincil"):
        calculate_ledger(
            accounts((1, "USD")),
            [
                *base,
                crypto_tx(
                    2,
                    "SMALL_ASSET_EXCHANGE",
                    2,
                    "1",
                    "1",
                    instrument_id=5,
                ),
            ],
            CRYPTO_USD,
        )
    with pytest.raises(InvalidLedgerEntryError, match="birim fiyat 1"):
        calculate_ledger(
            accounts((1, "USD")),
            [
                *base,
                crypto_tx(
                    2,
                    "SMALL_ASSET_EXCHANGE",
                    2,
                    "1",
                    "2",
                    instrument_id=5,
                    secondary_instrument_id=4,
                    secondary_quantity="0.1",
                ),
            ],
            CRYPTO_USD,
        )
    with pytest.raises(InvalidLedgerEntryError, match="ücret alan"):
        calculate_ledger(
            accounts((1, "USD")),
            [
                *base,
                crypto_tx(
                    2,
                    "SMALL_ASSET_EXCHANGE",
                    2,
                    "1",
                    "1",
                    fee="1",
                    instrument_id=5,
                    secondary_instrument_id=4,
                    secondary_quantity="0.1",
                ),
            ],
            CRYPTO_USD,
        )
    with pytest.raises(InvalidLedgerEntryError, match="değerleme yöntemi"):
        calculate_ledger(
            accounts((1, "USD")),
            [
                *base,
                crypto_tx(
                    2,
                    "SMALL_ASSET_EXCHANGE",
                    2,
                    "1",
                    "1",
                    instrument_id=5,
                    secondary_instrument_id=4,
                    secondary_quantity="0.1",
                    total_value="10",
                ),
            ],
            CRYPTO_USD,
        )
    with pytest.raises(InvalidLedgerEntryError, match="toplam değer pozitif"):
        calculate_ledger(
            accounts((1, "USD")),
            [
                *base,
                crypto_tx(
                    2,
                    "SMALL_ASSET_EXCHANGE",
                    2,
                    "1",
                    "1",
                    instrument_id=5,
                    secondary_instrument_id=4,
                    secondary_quantity="0.1",
                    total_value="0",
                    valuation_method="zero_cost",
                ),
            ],
            CRYPTO_USD,
        )


def test_settlement_conversion_assumption_is_required_and_peg_is_usdt_only() -> None:
    usdt_opening = crypto_tx(
        1,
        "OPENING_BALANCE",
        1,
        "100",
        "0",
        instrument_id=3,
        total_value="100",
        valuation_method="cost_basis",
    )
    missing_method = crypto_tx(
        2,
        "BUY",
        2,
        "1",
        "10",
        instrument_id=1,
        secondary_instrument_id=3,
        secondary_quantity="10",
        settlement_conversion_method="",
    )
    with pytest.raises(InvalidLedgerEntryError, match="PEG_ASSUMPTION"):
        calculate_ledger(
            {1: LedgerAccount(1, "USD")},
            [usdt_opening, missing_method],
            CRYPTO_USD,
            peg_assumption_asset_keys=frozenset({USDT}),
        )
    explicit_peg = crypto_tx(
        2,
        "BUY",
        2,
        "1",
        "10",
        instrument_id=1,
        secondary_instrument_id=3,
        secondary_quantity="10",
        settlement_conversion_method="PEG_ASSUMPTION",
    )
    result = calculate_ledger(
        {1: LedgerAccount(1, "USD")},
        [usdt_opening, explicit_peg],
        CRYPTO_USD,
        peg_assumption_asset_keys=frozenset({USDT}),
    )
    state = result.asset_states[(BTC, 1)]
    assert state.quantity == D("1")
    assert state.cost_basis_asset == D("10")

    eth_opening = crypto_tx(
        3,
        "OPENING_BALANCE",
        1,
        "100",
        "0",
        instrument_id=2,
        total_value="100",
        valuation_method="cost_basis",
    )
    wrong_peg = crypto_tx(
        4,
        "BUY",
        2,
        "1",
        "10",
        instrument_id=1,
        secondary_instrument_id=2,
        secondary_quantity="10",
        settlement_conversion_method="PEG_ASSUMPTION",
    )
    with pytest.raises(InvalidLedgerEntryError, match="USDT/USD"):
        calculate_ledger(
            {1: LedgerAccount(1, "USD")},
            [eth_opening, wrong_peg],
            CRYPTO_USD,
            peg_assumption_asset_keys=frozenset({USDT}),
        )
    # Legacy non-USDT secondary trades keep the pre-M10.1 behavior without
    # being mislabeled as a USDT peg assumption.
    legacy_quote = crypto_tx(
        4,
        "BUY",
        2,
        "1",
        "10",
        instrument_id=1,
        secondary_instrument_id=2,
        secondary_quantity="10",
        settlement_conversion_method=None,
    )
    legacy_result = calculate_ledger(
        {1: LedgerAccount(1, "USD")},
        [eth_opening, legacy_quote],
        CRYPTO_USD,
        peg_assumption_asset_keys=frozenset({USDT}),
    )
    legacy_state = legacy_result.asset_states[(BTC, 1)]
    assert legacy_state.quantity == D("1")
    assert legacy_state.cost_basis_asset == D("10")
