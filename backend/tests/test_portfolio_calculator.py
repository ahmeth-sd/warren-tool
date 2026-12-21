"""Pure Decimal ledger and portfolio valuation tests (no database or HTTP)."""

from __future__ import annotations

from datetime import datetime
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
