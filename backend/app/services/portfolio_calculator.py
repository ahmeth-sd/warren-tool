"""Pure portfolio ledger calculator (no database or HTTP dependencies).

Positions are always derived by replaying the transaction ledger in
chronological order using the weighted-average cost method.  All monetary
math uses ``Decimal`` with exact scaled-integer persistence.

Currency conventions:
- Asset transactions (BUY/SELL/DIVIDEND) are denominated in the asset's
  currency; ``fx_rate`` is the account-currency amount per 1 asset-currency
  unit at trade time and is never rewritten.
- Cash transactions are denominated in the account's currency (fx_rate = 1).
- TRANSFER is denominated in the source account currency; ``fx_rate`` is the
  destination-currency amount per 1 source-currency unit.
- Current display conversions always use the current FX table, never a trade
  time rate, and never estimate a missing rate.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from app.portfolio_constants import (
    ASSET_REQUIRED_TRANSACTION_TYPES,
    CASH_ONLY_TRANSACTION_TYPES,
    SUPPORTED_CURRENCIES,
    TRANSACTION_TYPES,
)

ZERO = Decimal("0")
ONE = Decimal("1")
_OUTPUT_QUANT = Decimal("0.00000001")


def quantize_output(value: Decimal) -> Decimal:
    """Round a computed value to the API's 8-decimal display precision."""
    return value.quantize(_OUTPUT_QUANT, rounding=ROUND_HALF_UP)


class LedgerError(ValueError):
    """Base error for invalid ledger states or entries."""


class InvalidLedgerEntryError(LedgerError):
    """Raised when a ledger entry violates accounting invariants."""


class InsufficientPositionError(LedgerError):
    """Raised when a SELL exceeds the position available at that moment."""

    def __init__(
        self,
        *,
        account_id: int,
        asset: AssetKey,
        available: Decimal,
        requested: Decimal,
        executed_at: datetime,
    ) -> None:
        self.account_id = account_id
        self.asset = asset
        self.available = available
        self.requested = requested
        self.executed_at = executed_at
        super().__init__(
            f"Satış miktarı mevcut pozisyonu aşıyor: hesap {account_id}, "
            f"{asset.kind}:{asset.id}, mevcut {available}, istenen {requested} "
            f"({executed_at.isoformat()})."
        )


@dataclass(frozen=True, slots=True)
class AssetKey:
    """Stable identity for a tradable instrument or a manual asset."""

    kind: str  # "instrument" | "manual_asset"
    id: int

    @property
    def label(self) -> str:
        return f"{self.kind}:{self.id}"


@dataclass(frozen=True, slots=True)
class LedgerAccount:
    id: int
    currency: str


@dataclass(frozen=True, slots=True)
class LedgerTransaction:
    id: int | None
    account_id: int
    transaction_type: str
    executed_at: datetime
    quantity: Decimal
    unit_price: Decimal
    fee: Decimal
    currency: str
    fx_rate: Decimal
    instrument_id: int | None = None
    manual_asset_id: int | None = None
    transfer_account_id: int | None = None


@dataclass(frozen=True, slots=True)
class AssetQuote:
    price: Decimal | None
    price_date: date | None
    source: str | None


@dataclass(frozen=True, slots=True)
class AssetMeta:
    key: AssetKey
    symbol: str
    name: str
    asset_kind: str
    currency: str
    detail: str | None = None


class FxTable:
    """Currency graph built from stored latest FX pairs (quote per 1 base)."""

    def __init__(self, rates: Mapping[tuple[str, str], Decimal]) -> None:
        direct: dict[tuple[str, str], Decimal] = {}
        for (base, quote), rate in rates.items():
            if base == quote or rate is None or rate <= ZERO:
                continue
            direct[(base.upper(), quote.upper())] = Decimal(rate)

        adjacency: dict[str, dict[str, Decimal]] = {}
        # Inverse edges first so explicitly stored direct pairs take precedence.
        for (base, quote), rate in direct.items():
            adjacency.setdefault(quote, {})[base] = ONE / rate
        for (base, quote), rate in direct.items():
            adjacency.setdefault(base, {})[quote] = rate
        self._adjacency = adjacency

    def rate(self, base: str, quote: str) -> Decimal | None:
        """Return quote-currency units per 1 base unit, or None if unavailable."""
        base_code = base.upper()
        quote_code = quote.upper()
        if base_code == quote_code:
            return ONE
        if base_code not in self._adjacency or quote_code not in self._adjacency:
            return None

        queue: deque[tuple[str, Decimal]] = deque([(base_code, ONE)])
        visited = {base_code}
        while queue:
            currency, accumulated = queue.popleft()
            for neighbor, edge_rate in self._adjacency.get(currency, {}).items():
                if neighbor in visited:
                    continue
                next_rate = accumulated * edge_rate
                if neighbor == quote_code:
                    return next_rate
                visited.add(neighbor)
                queue.append((neighbor, next_rate))
        return None


@dataclass
class AccountState:
    account_id: int
    currency: str
    cash_balance: Decimal = ZERO
    deposits: Decimal = ZERO
    withdrawals: Decimal = ZERO
    fees_total: Decimal = ZERO
    dividends_net: Decimal = ZERO
    transfer_in: Decimal = ZERO
    transfer_out: Decimal = ZERO
    transaction_count: int = 0


@dataclass
class AssetAccountState:
    asset: AssetKey
    account_id: int
    account_currency: str
    asset_currency: str
    quantity: Decimal = ZERO
    total_bought_quantity: Decimal = ZERO
    cost_basis_asset: Decimal = ZERO
    avg_cost_asset: Decimal = ZERO
    avg_cost_fx: Decimal = ZERO
    realized_pnl_asset: Decimal = ZERO
    realized_pnl_account: Decimal = ZERO
    realized_price_effect_account: Decimal = ZERO
    realized_fx_effect_account: Decimal = ZERO
    dividends_asset: Decimal = ZERO
    dividends_account: Decimal = ZERO
    fees_asset: Decimal = ZERO
    fees_account: Decimal = ZERO


@dataclass
class LedgerResult:
    accounts: dict[int, AccountState] = field(default_factory=dict)
    asset_states: dict[tuple[AssetKey, int], AssetAccountState] = field(default_factory=dict)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise InvalidLedgerEntryError(message)


def _tx_asset_key(transaction: LedgerTransaction) -> AssetKey | None:
    _require(
        not (transaction.instrument_id is not None and transaction.manual_asset_id is not None),
        "İşlem aynı anda hem enstrüman hem manuel varlık referansı taşıyamaz.",
    )
    if transaction.instrument_id is not None:
        return AssetKey("instrument", transaction.instrument_id)
    if transaction.manual_asset_id is not None:
        return AssetKey("manual_asset", transaction.manual_asset_id)
    return None


def _sort_key(transaction: LedgerTransaction) -> tuple[datetime, int, int]:
    return (
        transaction.executed_at,
        0 if transaction.id is not None else 1,
        transaction.id if transaction.id is not None else 0,
    )


def calculate_ledger(
    accounts: Mapping[int, LedgerAccount],
    transactions: Sequence[LedgerTransaction],
    asset_currencies: Mapping[AssetKey, str],
) -> LedgerResult:
    """Replay all transactions chronologically and produce raw ledger states."""
    result = LedgerResult()
    for account in accounts.values():
        result.accounts[account.id] = AccountState(account_id=account.id, currency=account.currency)

    for tx in sorted(transactions, key=_sort_key):
        tx_type = tx.transaction_type
        _require(tx_type in TRANSACTION_TYPES, f"Desteklenmeyen işlem türü: {tx_type!r}")
        account = result.accounts.get(tx.account_id)
        _require(account is not None, f"Hesap bulunamadı: {tx.account_id}")
        assert account is not None

        _require(tx.quantity > ZERO, "İşlem miktarı sıfır veya negatif olamaz.")
        _require(tx.unit_price > ZERO, "Birim fiyat sıfır veya negatif olamaz.")
        _require(tx.fee >= ZERO, "Komisyon/ücret negatif olamaz.")
        _require(tx.fx_rate is not None and tx.fx_rate > ZERO, "Döviz kuru pozitif olmalıdır.")
        _require(tx.currency in SUPPORTED_CURRENCIES, f"Desteklenmeyen para birimi: {tx.currency}")

        asset_key = _tx_asset_key(tx)

        if tx_type in CASH_ONLY_TRANSACTION_TYPES:
            _require(asset_key is None, "Nakit işlemleri varlık referansı taşıyamaz.")
            _require(
                account.currency == tx.currency,
                "Nakit işlem para birimi hesap para birimiyle aynı olmalıdır.",
            )
            _require(tx.unit_price == ONE, "Nakit işlemlerinde birim fiyat 1 olmalıdır.")
            _require(tx.fx_rate == ONE, "Nakit işlemlerinde döviz kuru 1 olmalıdır.")
            _require(tx.fee == ZERO, "Nakit işlemlerinde komisyon alanı 0 olmalıdır.")
            amount = tx.quantity
            if tx_type == "DEPOSIT":
                account.cash_balance += amount
                account.deposits += amount
            elif tx_type == "WITHDRAWAL":
                account.cash_balance -= amount
                account.withdrawals += amount
            else:  # FEE
                account.cash_balance -= amount
                account.fees_total += amount
            account.transaction_count += 1
            continue

        if tx_type == "TRANSFER":
            _require(asset_key is None, "Transfer işlemi varlık referansı taşıyamaz.")
            _require(
                tx.transfer_account_id is not None,
                "Transfer için hedef hesap belirtilmelidir.",
            )
            assert tx.transfer_account_id is not None
            destination = result.accounts.get(tx.transfer_account_id)
            _require(destination is not None, f"Hedef hesap bulunamadı: {tx.transfer_account_id}")
            assert destination is not None
            _require(
                destination.account_id != account.account_id,
                "Transfer kaynak ve hedef hesap aynı olamaz.",
            )
            _require(
                tx.currency == account.currency,
                "Transfer para birimi kaynak hesabın para birimiyle aynı olmalıdır.",
            )
            _require(tx.unit_price == ONE, "Transferde birim fiyat 1 olmalıdır.")
            _require(tx.fee == ZERO, "Transferde komisyon alanı 0 olmalıdır.")
            if destination.currency == account.currency:
                _require(tx.fx_rate == ONE, "Aynı para birimli transferde kur 1 olmalıdır.")
            source_amount = tx.quantity
            destination_amount = tx.quantity * tx.fx_rate
            account.cash_balance -= source_amount
            account.transfer_out += source_amount
            account.transaction_count += 1
            destination.cash_balance += destination_amount
            destination.transfer_in += destination_amount
            destination.transaction_count += 1
            continue

        # Asset-linked transaction types: BUY / SELL / DIVIDEND
        if tx_type in ASSET_REQUIRED_TRANSACTION_TYPES:
            _require(asset_key is not None, "Alış/satış işlemleri bir varlık referansı gerektirir.")
            _require(tx.transfer_account_id is None, "Varlık işlemleri transfer hesabı taşıyamaz.")
        elif tx_type == "DIVIDEND":
            _require(tx.transfer_account_id is None, "Temettü işlemi transfer hesabı taşıyamaz.")
            _require(tx.unit_price == ONE, "Temettü işlemlerinde birim fiyat 1 olmalıdır.")

        if asset_key is not None:
            asset_currency = asset_currencies.get(asset_key)
            _require(asset_currency is not None, f"Varlık bulunamadı: {asset_key.label}")
            assert asset_currency is not None
            _require(
                tx.currency == asset_currency,
                "İşlem para birimi varlığın para birimiyle aynı olmalıdır.",
            )
        else:
            asset_currency = None
            _require(
                tx_type == "DIVIDEND",
                "Bu işlem türü varlık referansı gerektirir.",
            )
            _require(
                account.currency == tx.currency,
                "Varlıksız temettü işlemi hesap para biriminde olmalıdır.",
            )
            _require(tx.unit_price == ONE, "Temettü işlemlerinde birim fiyat 1 olmalıdır.")

        state: AssetAccountState | None = None
        if asset_key is not None:
            assert asset_currency is not None
            state_key = (asset_key, account.account_id)
            state = result.asset_states.get(state_key)
            if state is None:
                state = AssetAccountState(
                    asset=asset_key,
                    account_id=account.account_id,
                    account_currency=account.currency,
                    asset_currency=asset_currency,
                )
                result.asset_states[state_key] = state

        if tx_type == "DIVIDEND":
            net_asset = tx.quantity - tx.fee
            net_account = net_asset * tx.fx_rate
            fee_account = tx.fee * tx.fx_rate
            account.cash_balance += net_account
            account.dividends_net += net_account
            account.fees_total += fee_account
            if state is not None:
                state.dividends_asset += net_asset
                state.dividends_account += net_account
                state.fees_asset += tx.fee
                state.fees_account += fee_account
            account.transaction_count += 1
            continue

        assert state is not None
        assert asset_currency is not None
        fee_account = tx.fee * tx.fx_rate

        if tx_type == "BUY":
            buy_cost_asset = tx.quantity * tx.unit_price + tx.fee
            cash_out = buy_cost_asset * tx.fx_rate
            account.cash_balance -= cash_out
            account.fees_total += fee_account

            previous_quantity = state.quantity
            previous_cost = state.cost_basis_asset
            previous_avg_fx = state.avg_cost_fx
            state.quantity = previous_quantity + tx.quantity
            state.total_bought_quantity += tx.quantity
            state.cost_basis_asset = previous_cost + buy_cost_asset
            if state.cost_basis_asset > ZERO:
                state.avg_cost_asset = state.cost_basis_asset / state.quantity
            if previous_cost == ZERO:
                state.avg_cost_fx = tx.fx_rate
            else:
                state.avg_cost_fx = (
                    previous_cost * previous_avg_fx + buy_cost_asset * tx.fx_rate
                ) / (previous_cost + buy_cost_asset)
            state.fees_asset += tx.fee
            state.fees_account += fee_account
            account.transaction_count += 1
            continue

        # SELL
        if state.quantity < tx.quantity:
            raise InsufficientPositionError(
                account_id=account.account_id,
                asset=asset_key,
                available=state.quantity,
                requested=tx.quantity,
                executed_at=tx.executed_at,
            )

        avg_cost = state.cost_basis_asset / state.quantity
        avg_fx = state.avg_cost_fx
        gross_asset = tx.quantity * tx.unit_price
        net_proceeds_asset = gross_asset - tx.fee
        proceeds_account = net_proceeds_asset * tx.fx_rate
        fee_account = tx.fee * tx.fx_rate

        realized_price_asset = tx.quantity * (tx.unit_price - avg_cost) - tx.fee
        realized_price_account = realized_price_asset * tx.fx_rate
        realized_fx_account = tx.quantity * avg_cost * (tx.fx_rate - avg_fx)
        realized_account = realized_price_account + realized_fx_account

        cost_removed = tx.quantity * avg_cost
        state.quantity -= tx.quantity
        if state.quantity == ZERO:
            state.cost_basis_asset = ZERO
            state.avg_cost_asset = ZERO
            state.avg_cost_fx = ZERO
        else:
            state.cost_basis_asset -= cost_removed
            state.avg_cost_asset = state.cost_basis_asset / state.quantity

        state.realized_pnl_asset += realized_price_asset
        state.realized_pnl_account += realized_account
        state.realized_price_effect_account += realized_price_account
        state.realized_fx_effect_account += realized_fx_account
        state.fees_asset += tx.fee
        state.fees_account += fee_account

        account.cash_balance += proceeds_account
        account.fees_total += fee_account
        account.transaction_count += 1

    return result


@dataclass
class PositionView:
    asset: AssetKey
    symbol: str
    name: str
    asset_kind: str
    detail: str | None
    currency: str
    quantity: Decimal
    total_bought_quantity: Decimal
    avg_cost: Decimal
    cost_basis: Decimal
    market_value: Decimal | None
    unrealized_pnl: Decimal | None
    realized_pnl: Decimal
    dividends: Decimal
    fees: Decimal
    current_price: Decimal | None
    price_date: date | None
    price_source: str | None
    market_value_display: Decimal | None
    cost_basis_display: Decimal | None
    unrealized_pnl_display: Decimal | None
    price_effect_display: Decimal | None
    fx_effect_display: Decimal | None
    realized_pnl_display: Decimal | None
    dividends_display: Decimal | None
    fees_display: Decimal | None
    warnings: list[str] = field(default_factory=list)


@dataclass
class AccountPortfolioView:
    account_id: int
    currency: str
    cash_balance: Decimal
    cash_balance_display: Decimal | None
    fx_rate_to_display: Decimal | None
    deposits: Decimal
    withdrawals: Decimal
    fees_total: Decimal
    dividends_net: Decimal
    transfer_in: Decimal
    transfer_out: Decimal
    transaction_count: int
    warnings: list[str] = field(default_factory=list)


@dataclass
class PortfolioSummaryView:
    display_currency: str
    total_value: Decimal | None
    total_positions_value: Decimal | None
    total_cash_value: Decimal | None
    total_cost_basis: Decimal | None
    unrealized_pnl: Decimal | None
    unrealized_price_effect: Decimal | None
    unrealized_fx_effect: Decimal | None
    realized_pnl: Decimal | None
    realized_price_effect: Decimal | None
    realized_fx_effect: Decimal | None
    dividend_income: Decimal | None
    fees: Decimal | None
    position_count: int
    account_count: int
    missing_price_count: int
    missing_fx_count: int
    warnings: list[str] = field(default_factory=list)


@dataclass
class AllocationEntry:
    kind: str
    label: str
    symbol: str | None
    currency: str | None
    value: Decimal
    percentage: Decimal | None


@dataclass
class PortfolioView:
    display_currency: str
    positions: list[PositionView]
    accounts: list[AccountPortfolioView]
    summary: PortfolioSummaryView
    allocation_by_asset: list[AllocationEntry]
    allocation_by_currency: list[AllocationEntry]


def _convert_nonzero(amount: Decimal, rate: Decimal | None) -> tuple[Decimal | None, bool]:
    """Convert ``amount``; zero amounts convert to zero even without a rate."""
    if amount == ZERO:
        return ZERO, False
    if rate is None:
        return None, True
    return amount * rate, False


def _display_for_states(
    states: Sequence[AssetAccountState],
    ledger: LedgerResult,
    fx: FxTable,
    display_currency: str,
    *,
    attribute: str,
) -> tuple[Decimal | None, bool]:
    total = ZERO
    missing = False
    for state in states:
        amount = getattr(state, attribute)
        if amount == ZERO:
            continue
        account = ledger.accounts[state.account_id]
        converted, failed = _convert_nonzero(amount, fx.rate(account.currency, display_currency))
        if failed:
            missing = True
            continue
        assert converted is not None
        total += converted
    if missing:
        return None, True
    return total, False


def build_portfolio_view(
    ledger: LedgerResult,
    *,
    display_currency: str,
    asset_meta: Mapping[AssetKey, AssetMeta],
    quotes: Mapping[AssetKey, AssetQuote],
    fx: FxTable,
) -> PortfolioView:
    """Value ledger states in the requested display currency."""
    display = display_currency.upper()
    states_by_asset: dict[AssetKey, list[AssetAccountState]] = {}
    for state in ledger.asset_states.values():
        states_by_asset.setdefault(state.asset, []).append(state)

    global_warnings: set[str] = set()
    positions: list[PositionView] = []

    for asset_key, states in states_by_asset.items():
        total_quantity = sum((state.quantity for state in states), ZERO)
        if total_quantity <= ZERO:
            continue

        meta = asset_meta.get(asset_key)
        if meta is None:
            meta = AssetMeta(
                key=asset_key,
                symbol=asset_key.label,
                name=asset_key.label,
                asset_kind=asset_key.kind,
                currency=states[0].asset_currency,
            )
        quote = quotes.get(asset_key) or AssetQuote(None, None, None)
        price = quote.price

        cost_basis = sum((state.cost_basis_asset for state in states), ZERO)
        realized_asset = sum((state.realized_pnl_asset for state in states), ZERO)
        dividends_asset = sum((state.dividends_asset for state in states), ZERO)
        fees_asset = sum((state.fees_asset for state in states), ZERO)
        total_bought = sum((state.total_bought_quantity for state in states), ZERO)
        avg_cost = cost_basis / total_quantity if total_quantity > ZERO else ZERO
        market_value = total_quantity * price if price is not None else None
        unrealized_asset = market_value - cost_basis if market_value is not None else None

        warnings: set[str] = set()
        mv_display: Decimal | None = None
        cost_display: Decimal | None = None
        unrealized_display: Decimal | None = None
        price_effect_display: Decimal | None = None
        fx_effect_display: Decimal | None = None

        if price is None:
            warnings.add("missing_price")
            global_warnings.add("missing_price")

        qty_states = [state for state in states if state.quantity > ZERO]
        if price is not None:
            computed_mv_display = ZERO
            computed_cost_display = ZERO
            computed_price_effect = ZERO
            computed_fx_effect = ZERO
            fx_ok = True
            for state in qty_states:
                account = ledger.accounts[state.account_id]
                asset_to_account = fx.rate(meta.currency, account.currency)
                account_to_display = fx.rate(account.currency, display)
                if asset_to_account is None or account_to_display is None:
                    fx_ok = False
                    warnings.add("missing_fx")
                    global_warnings.add("missing_fx")
                    break
                position_value_asset = state.quantity * price
                position_value_account = position_value_asset * asset_to_account
                price_effect_account = (
                    (price - state.avg_cost_asset) * state.quantity * asset_to_account
                )
                fx_effect_account = (
                    state.avg_cost_asset * state.quantity * (asset_to_account - state.avg_cost_fx)
                )
                cost_account = state.cost_basis_asset * state.avg_cost_fx
                computed_mv_display += position_value_account * account_to_display
                computed_cost_display += cost_account * account_to_display
                computed_price_effect += price_effect_account * account_to_display
                computed_fx_effect += fx_effect_account * account_to_display

            if fx_ok:
                mv_display = computed_mv_display
                cost_display = computed_cost_display
                price_effect_display = computed_price_effect
                fx_effect_display = computed_fx_effect
                unrealized_display = computed_price_effect + computed_fx_effect
        else:
            # Even without a price, the historical cost in display currency is
            # still meaningful when the account-to-display FX rate exists.
            computed_cost = ZERO
            cost_fx_ok = True
            for state in qty_states:
                account = ledger.accounts[state.account_id]
                account_to_display = fx.rate(account.currency, display)
                if (
                    account_to_display is None
                    and state.cost_basis_asset * state.avg_cost_fx != ZERO
                ):
                    cost_fx_ok = False
                    warnings.add("missing_fx")
                    global_warnings.add("missing_fx")
                    break
                converted, failed = _convert_nonzero(
                    state.cost_basis_asset * state.avg_cost_fx, account_to_display
                )
                if failed:
                    cost_fx_ok = False
                    warnings.add("missing_fx")
                    global_warnings.add("missing_fx")
                    break
                if converted is not None:
                    computed_cost += converted
            if cost_fx_ok:
                cost_display = computed_cost

        realized_display, realized_missing = _display_for_states(
            states, ledger, fx, display, attribute="realized_pnl_account"
        )
        dividends_display, dividends_missing = _display_for_states(
            states, ledger, fx, display, attribute="dividends_account"
        )
        fees_display, fees_missing = _display_for_states(
            states, ledger, fx, display, attribute="fees_account"
        )
        if realized_missing or dividends_missing or fees_missing:
            warnings.add("missing_fx")
            global_warnings.add("missing_fx")

        warning_order = {"missing_price": 0, "missing_fx": 1}
        positions.append(
            PositionView(
                asset=asset_key,
                symbol=meta.symbol,
                name=meta.name,
                asset_kind=meta.asset_kind,
                detail=meta.detail,
                currency=meta.currency,
                quantity=quantize_output(total_quantity),
                total_bought_quantity=quantize_output(total_bought),
                avg_cost=quantize_output(avg_cost),
                cost_basis=quantize_output(cost_basis),
                market_value=(quantize_output(market_value) if market_value is not None else None),
                unrealized_pnl=(
                    quantize_output(unrealized_asset) if unrealized_asset is not None else None
                ),
                realized_pnl=quantize_output(realized_asset),
                dividends=quantize_output(dividends_asset),
                fees=quantize_output(fees_asset),
                current_price=quantize_output(price) if price is not None else None,
                price_date=quote.price_date,
                price_source=quote.source,
                market_value_display=(
                    quantize_output(mv_display) if mv_display is not None else None
                ),
                cost_basis_display=(
                    quantize_output(cost_display) if cost_display is not None else None
                ),
                unrealized_pnl_display=(
                    quantize_output(unrealized_display) if unrealized_display is not None else None
                ),
                price_effect_display=(
                    quantize_output(price_effect_display)
                    if price_effect_display is not None
                    else None
                ),
                fx_effect_display=(
                    quantize_output(fx_effect_display) if fx_effect_display is not None else None
                ),
                realized_pnl_display=(
                    quantize_output(realized_display) if realized_display is not None else None
                ),
                dividends_display=(
                    quantize_output(dividends_display) if dividends_display is not None else None
                ),
                fees_display=(quantize_output(fees_display) if fees_display is not None else None),
                warnings=sorted(warnings, key=lambda code: warning_order.get(code, 99)),
            )
        )

    positions.sort(key=lambda position: (position.symbol, position.asset.kind, position.asset.id))

    account_views: list[AccountPortfolioView] = []
    for account in ledger.accounts.values():
        rate = fx.rate(account.currency, display)
        cash_display, cash_missing = _convert_nonzero(account.cash_balance, rate)
        account_warnings: list[str] = []
        if cash_missing:
            account_warnings.append("missing_fx")
            global_warnings.add("missing_fx")
        account_views.append(
            AccountPortfolioView(
                account_id=account.account_id,
                currency=account.currency,
                cash_balance=quantize_output(account.cash_balance),
                cash_balance_display=(
                    quantize_output(cash_display) if cash_display is not None else None
                ),
                fx_rate_to_display=rate,
                deposits=quantize_output(account.deposits),
                withdrawals=quantize_output(account.withdrawals),
                fees_total=quantize_output(account.fees_total),
                dividends_net=quantize_output(account.dividends_net),
                transfer_in=quantize_output(account.transfer_in),
                transfer_out=quantize_output(account.transfer_out),
                transaction_count=account.transaction_count,
                warnings=account_warnings,
            )
        )
    account_views.sort(key=lambda item: item.account_id)

    # Summary aggregation: any missing conversion propagated as None.
    total_positions: Decimal | None = ZERO
    for position in positions:
        if position.market_value_display is None:
            total_positions = None
            break
        total_positions += position.market_value_display

    total_cash: Decimal | None = ZERO
    for account_view in account_views:
        if account_view.cash_balance_display is None:
            total_cash = None
            break
        total_cash += account_view.cash_balance_display

    total_value = (
        total_positions + total_cash
        if total_positions is not None and total_cash is not None
        else None
    )

    def _sum_optional(field_name: str) -> Decimal | None:
        total = ZERO
        for position in positions:
            value = getattr(position, field_name)
            if value is None:
                return None
            total += value
        return total

    total_cost_basis = _sum_optional("cost_basis_display")
    unrealized_display = _sum_optional("unrealized_pnl_display")
    unrealized_price_effect = _sum_optional("price_effect_display")
    unrealized_fx_effect = _sum_optional("fx_effect_display")

    all_states = list(ledger.asset_states.values())
    realized_pnl_display, _ = _display_for_states(
        all_states, ledger, fx, display, attribute="realized_pnl_account"
    )
    realized_price_display, _ = _display_for_states(
        all_states, ledger, fx, display, attribute="realized_price_effect_account"
    )
    realized_fx_display, _ = _display_for_states(
        all_states, ledger, fx, display, attribute="realized_fx_effect_account"
    )

    dividend_income_display: Decimal | None = ZERO
    fees_display: Decimal | None = ZERO
    for account_state in ledger.accounts.values():
        rate = fx.rate(account_state.currency, display)
        dividends_converted, dividends_failed = _convert_nonzero(account_state.dividends_net, rate)
        fees_converted, fees_failed = _convert_nonzero(account_state.fees_total, rate)
        if dividends_failed:
            dividend_income_display = None
            global_warnings.add("missing_fx")
        elif dividend_income_display is not None and dividends_converted is not None:
            dividend_income_display += dividends_converted
        if fees_failed:
            fees_display = None
            global_warnings.add("missing_fx")
        elif fees_display is not None and fees_converted is not None:
            fees_display += fees_converted

    missing_price_count = sum(1 for position in positions if position.current_price is None)
    missing_fx_count = sum(1 for position in positions if "missing_fx" in position.warnings) + sum(
        1 for account_view in account_views if "missing_fx" in account_view.warnings
    )

    def _q_opt(value: Decimal | None) -> Decimal | None:
        return quantize_output(value) if value is not None else None

    summary = PortfolioSummaryView(
        display_currency=display,
        total_value=_q_opt(total_value),
        total_positions_value=_q_opt(total_positions),
        total_cash_value=_q_opt(total_cash),
        total_cost_basis=_q_opt(total_cost_basis),
        unrealized_pnl=_q_opt(unrealized_display),
        unrealized_price_effect=_q_opt(unrealized_price_effect),
        unrealized_fx_effect=_q_opt(unrealized_fx_effect),
        realized_pnl=_q_opt(realized_pnl_display),
        realized_price_effect=_q_opt(realized_price_display),
        realized_fx_effect=_q_opt(realized_fx_display),
        dividend_income=_q_opt(dividend_income_display),
        fees=_q_opt(fees_display),
        position_count=len(positions),
        account_count=len(account_views),
        missing_price_count=missing_price_count,
        missing_fx_count=missing_fx_count,
        warnings=sorted(global_warnings),
    )

    allocation_by_asset: list[AllocationEntry] = []
    if total_value is not None and total_value > ZERO:
        for position in positions:
            if position.market_value_display is None:
                continue
            allocation_by_asset.append(
                AllocationEntry(
                    kind=position.asset_kind,
                    label=position.symbol,
                    symbol=position.symbol,
                    currency=position.currency,
                    value=quantize_output(position.market_value_display),
                    percentage=quantize_output(
                        position.market_value_display / total_value * Decimal("100")
                    ),
                )
            )
        if total_cash is not None and total_cash != ZERO:
            allocation_by_asset.append(
                AllocationEntry(
                    kind="cash",
                    label="Nakit",
                    symbol=None,
                    currency=None,
                    value=quantize_output(total_cash),
                    percentage=quantize_output(total_cash / total_value * Decimal("100")),
                )
            )
    else:
        for position in positions:
            if position.market_value_display is None:
                continue
            allocation_by_asset.append(
                AllocationEntry(
                    kind=position.asset_kind,
                    label=position.symbol,
                    symbol=position.symbol,
                    currency=position.currency,
                    value=quantize_output(position.market_value_display),
                    percentage=None,
                )
            )
        if total_cash is not None and total_cash != ZERO:
            allocation_by_asset.append(
                AllocationEntry(
                    kind="cash",
                    label="Nakit",
                    symbol=None,
                    currency=None,
                    value=quantize_output(total_cash),
                    percentage=None,
                )
            )
    allocation_by_asset.sort(key=lambda entry: (-entry.value, entry.label))

    currency_totals: dict[str, Decimal] = {}
    for position in positions:
        if position.market_value_display is not None:
            currency_totals[position.currency] = (
                currency_totals.get(position.currency, ZERO) + position.market_value_display
            )
    for account_view in account_views:
        if (
            account_view.cash_balance_display is not None
            and account_view.cash_balance_display != ZERO
        ):
            currency_totals[account_view.currency] = (
                currency_totals.get(account_view.currency, ZERO) + account_view.cash_balance_display
            )

    allocation_by_currency: list[AllocationEntry] = []
    for currency, value in currency_totals.items():
        percentage = (
            quantize_output(value / total_value * Decimal("100"))
            if total_value is not None and total_value > ZERO
            else None
        )
        allocation_by_currency.append(
            AllocationEntry(
                kind="currency",
                label=currency,
                symbol=None,
                currency=currency,
                value=quantize_output(value),
                percentage=percentage,
            )
        )
    allocation_by_currency.sort(key=lambda entry: (-entry.value, entry.label))

    return PortfolioView(
        display_currency=display,
        positions=positions,
        accounts=account_views,
        summary=summary,
        allocation_by_asset=allocation_by_asset,
        allocation_by_currency=allocation_by_currency,
    )
