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
    ASSET_TRANSFER_TYPES,
    CASH_ONLY_TRANSACTION_TYPES,
    DUAL_ASSET_TRANSACTION_TYPES,
    EXTERNAL_TRANSFER_TYPES,
    FEE_ASSET_TRANSACTION_TYPES,
    PAIRED_TRANSFER_TYPES,
    PORTFOLIO_STALE_AFTER_DAYS,
    REWARD_VALUATION_METHODS,
    SETTLEMENT_CONVERSION_METHODS,
    SMALL_ASSET_VALUATION_METHODS,
    SUPPORTED_CURRENCIES,
    TRANSACTION_TYPES,
    TRANSFER_SEMANTIC_TYPES,
)

ZERO = Decimal("0")
ONE = Decimal("1")
_OUTPUT_QUANT = Decimal("0.00000001")
_MISSING = object()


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
    secondary_instrument_id: int | None = None
    secondary_manual_asset_id: int | None = None
    secondary_quantity: Decimal | None = None
    fee_instrument_id: int | None = None
    fee_manual_asset_id: int | None = None
    fee_quantity: Decimal | None = None
    total_value: Decimal | None = None
    valuation_method: str | None = None
    settlement_conversion_method: str | None = None
    transfer_group_id: str | None = None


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

    def __init__(
        self,
        rates: Mapping[tuple[str, str], Decimal],
        historical: Mapping[tuple[str, str], list[tuple[date, Decimal]]] | None = None,
    ) -> None:
        direct: dict[tuple[str, str], Decimal] = {}
        for (base, quote), rate in rates.items():
            if base == quote or rate is None or rate <= ZERO:
                continue
            direct[(base.upper(), quote.upper())] = Decimal(rate)
        self._historical: dict[tuple[str, str], list[tuple[date, Decimal]]] = {}
        for (base, quote), series in (historical or {}).items():
            if base == quote:
                continue
            cleaned = sorted(
                (d, Decimal(r)) for d, r in series if r is not None and Decimal(r) > ZERO
            )
            if cleaned:
                self._historical[(base.upper(), quote.upper())] = cleaned

        adjacency: dict[str, dict[str, Decimal]] = {}
        edge_sources: dict[tuple[str, str], tuple[str, str]] = {}
        # Inverse edges first so explicitly stored direct pairs take precedence.
        for (base, quote), rate in direct.items():
            adjacency.setdefault(quote, {})[base] = ONE / rate
            edge_sources[(quote, base)] = (base, quote)
        for (base, quote), rate in direct.items():
            adjacency.setdefault(base, {})[quote] = rate
            edge_sources[(base, quote)] = (base, quote)
        self._adjacency = adjacency
        self._edge_sources = edge_sources

    def _historical_rate_on_or_before(
        self, base_code: str, quote_code: str, on_date: date
    ) -> Decimal | None:
        series = self._historical.get((base_code, quote_code))
        if not series:
            return None
        chosen: Decimal | None = None
        for series_date, series_rate in series:
            if series_date > on_date:
                break
            chosen = series_rate
        return chosen

    def rate_at(self, base: str, quote: str, on_date: date) -> Decimal | None:
        """Latest stored historical rate for base->quote on or before ``on_date``.

        Direct/inverse stored pairs take precedence; when neither exists for the
        requested currencies, a date-specific cross-currency path is derived
        from the stored historical pairs (never estimated).
        """
        base_code = base.upper()
        quote_code = quote.upper()
        if base_code == quote_code:
            return ONE
        for b, q, invert in (
            (base_code, quote_code, False),
            (quote_code, base_code, True),
        ):
            chosen = self._historical_rate_on_or_before(b, q, on_date)
            if chosen is not None:
                return (ONE / chosen) if invert else chosen

        available: dict[tuple[str, str], Decimal] = {}
        for b, q in self._historical:
            chosen = self._historical_rate_on_or_before(b, q, on_date)
            if chosen is not None:
                available[(b, q)] = chosen
        if not available:
            return None
        adjacency: dict[str, dict[str, Decimal]] = {}
        for (b, q), rate in available.items():
            adjacency.setdefault(q, {})[b] = ONE / rate
        for (b, q), rate in available.items():
            adjacency.setdefault(b, {})[q] = rate
        if base_code not in adjacency or quote_code not in adjacency:
            return None
        queue: deque[tuple[str, Decimal]] = deque([(base_code, ONE)])
        visited = {base_code}
        while queue:
            currency, accumulated = queue.popleft()
            for neighbor, edge_rate in adjacency.get(currency, {}).items():
                if neighbor in visited:
                    continue
                next_rate = accumulated * edge_rate
                if neighbor == quote_code:
                    return next_rate
                visited.add(neighbor)
                queue.append((neighbor, next_rate))
        return None

    def resolve(self, base: str, quote: str) -> tuple[Decimal | None, list[tuple[str, str]]]:
        """Resolve current rate and the stored FX pairs used along the path."""
        base_code = base.upper()
        quote_code = quote.upper()
        if base_code == quote_code:
            return ONE, []
        if base_code not in self._adjacency or quote_code not in self._adjacency:
            return None, []

        queue: deque[tuple[str, Decimal, list[tuple[str, str]]]] = deque([(base_code, ONE, [])])
        visited = {base_code}
        while queue:
            currency, accumulated, used_pairs = queue.popleft()
            for neighbor, edge_rate in self._adjacency.get(currency, {}).items():
                if neighbor in visited:
                    continue
                next_rate = accumulated * edge_rate
                source_pair = self._edge_sources.get((currency, neighbor))
                next_pairs = (
                    [*used_pairs, source_pair] if source_pair is not None else list(used_pairs)
                )
                if neighbor == quote_code:
                    return next_rate, next_pairs
                visited.add(neighbor)
                queue.append((neighbor, next_rate, next_pairs))
        return None, []

    def rate(self, base: str, quote: str) -> Decimal | None:
        """Return quote-currency units per 1 base unit, or None if unavailable."""
        return self.resolve(base, quote)[0]


@dataclass
class AccountState:
    account_id: int
    currency: str
    cash_balance: Decimal = ZERO
    deposits: Decimal = ZERO
    withdrawals: Decimal = ZERO
    fees_total: Decimal = ZERO
    dividends_net: Decimal = ZERO
    reward_income: Decimal = ZERO
    transfer_in: Decimal = ZERO
    transfer_out: Decimal = ZERO
    transaction_count: int = 0
    # Historical cash value in the reporting currency (None = unknown rate).
    cash_reporting_balance: Decimal | None = ZERO
    reward_income_reporting: Decimal | None = ZERO


@dataclass
class AssetAccountState:
    asset: AssetKey
    account_id: int
    account_currency: str
    asset_currency: str
    quantity: Decimal = ZERO
    total_bought_quantity: Decimal = ZERO
    # None means the cost basis is genuinely unknown (e.g. an opening balance
    # entered with only quantity/date). Known zero cost is represented as ZERO.
    cost_basis_asset: Decimal | None = ZERO
    avg_cost_asset: Decimal | None = ZERO
    avg_cost_fx: Decimal | None = ZERO
    realized_pnl_asset: Decimal | None = ZERO
    realized_pnl_account: Decimal | None = ZERO
    realized_price_effect_account: Decimal | None = ZERO
    realized_fx_effect_account: Decimal | None = ZERO
    dividends_asset: Decimal = ZERO
    dividends_account: Decimal = ZERO
    fees_asset: Decimal = ZERO
    fees_account: Decimal = ZERO
    reward_income_asset: Decimal = ZERO
    reward_income_account: Decimal = ZERO
    reward_income_reporting: Decimal | None = ZERO
    # Reporting-currency cost tracking (None = a needed historical rate is missing).
    cost_basis_reporting: Decimal | None = ZERO
    avg_cost_reporting: Decimal | None = None
    realized_pnl_reporting: Decimal | None = ZERO
    realized_price_effect_reporting: Decimal | None = ZERO
    realized_fx_effect_reporting: Decimal | None = ZERO
    missing_historical_fx_details: list[tuple[str, str, date]] = field(default_factory=list)


@dataclass
class LedgerResult:
    accounts: dict[int, AccountState] = field(default_factory=dict)
    asset_states: dict[tuple[AssetKey, int], AssetAccountState] = field(default_factory=dict)
    reporting_enabled: bool = False
    reporting_currency: str | None = None


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise InvalidLedgerEntryError(message)


def _asset_key_from_fields(
    instrument_id: int | None,
    manual_asset_id: int | None,
    *,
    label: str,
) -> AssetKey | None:
    _require(
        not (instrument_id is not None and manual_asset_id is not None),
        f"{label} aynı anda hem enstrüman hem manuel varlık referansı taşıyamaz.",
    )
    if instrument_id is not None:
        return AssetKey("instrument", instrument_id)
    if manual_asset_id is not None:
        return AssetKey("manual_asset", manual_asset_id)
    return None


def _tx_asset_key(transaction: LedgerTransaction) -> AssetKey | None:
    return _asset_key_from_fields(
        transaction.instrument_id, transaction.manual_asset_id, label="İşlem"
    )


def _secondary_asset_key(transaction: LedgerTransaction) -> AssetKey | None:
    return _asset_key_from_fields(
        transaction.secondary_instrument_id,
        transaction.secondary_manual_asset_id,
        label="İkincil varlık",
    )


def _fee_asset_key(transaction: LedgerTransaction) -> AssetKey | None:
    return _asset_key_from_fields(
        transaction.fee_instrument_id, transaction.fee_manual_asset_id, label="Ücret varlığı"
    )


def _sort_key(transaction: LedgerTransaction) -> tuple[datetime, int, int, int]:
    transfer_in_rank = (
        1 if transaction.transaction_type in {"ASSET_TRANSFER_IN", "TOKEN_MIGRATION_IN"} else 0
    )
    return (
        transaction.executed_at,
        0 if transaction.id is not None else 1,
        transfer_in_rank,
        transaction.id if transaction.id is not None else 0,
    )


def calculate_ledger(
    accounts: Mapping[int, LedgerAccount],
    transactions: Sequence[LedgerTransaction],
    asset_currencies: Mapping[AssetKey, str],
    *,
    reporting_currency: str | None = None,
    reporting_fx: FxTable | None = None,
    peg_assumption_asset_keys: frozenset[AssetKey] = frozenset(),
) -> LedgerResult:
    """Replay all transactions chronologically and produce raw ledger states.

    When ``reporting_currency`` is given, historical reporting-currency cost
    and cash balances are tracked alongside WAC: each buy converts its asset
    cost at the asset->reporting rate known for the trade date (the stored
    transaction FX when the account currency is the reporting currency, else
    the latest stored historical FX rate). Missing rates yield ``None``
    (unknown) instead of an estimate.
    """
    result = LedgerResult()
    reporting = reporting_currency.upper() if reporting_currency else None
    result.reporting_enabled = reporting is not None
    result.reporting_currency = reporting

    def _record_missing_historical_fx(
        state: AssetAccountState | None,
        base_ccy: str,
        quote_ccy: str,
        required_date: date,
    ) -> None:
        if state is None or reporting is None:
            return
        base_code = base_ccy.upper()
        quote_code = quote_ccy.upper()
        if base_code == quote_code:
            return
        detail = (base_code, quote_code, required_date)
        if detail not in state.missing_historical_fx_details:
            state.missing_historical_fx_details.append(detail)

    def _rate_asset_to_reporting(
        tx: LedgerTransaction,
        asset_ccy: str,
        account_ccy: str,
        state: AssetAccountState | None = None,
    ):
        if reporting is None:
            return None
        if asset_ccy == reporting:
            return ONE
        if account_ccy == reporting:
            return tx.fx_rate
        trade_date = tx.executed_at.date()
        if reporting_fx is None:
            _record_missing_historical_fx(state, asset_ccy, reporting, trade_date)
            return None
        direct_rate = reporting_fx.rate_at(asset_ccy, reporting, trade_date)
        if direct_rate is not None:
            return direct_rate
        # Exact cross using the actual trade-time asset->account rate and the
        # stored historical account->reporting rate (both are real quotes, never
        # estimated). tx.fx_rate = account currency per 1 asset unit, so
        # asset->reporting = tx.fx_rate * account->reporting.
        account_rate = reporting_fx.rate_at(account_ccy, reporting, trade_date)
        if account_rate is not None:
            return tx.fx_rate * account_rate
        _record_missing_historical_fx(state, asset_ccy, reporting, trade_date)
        if account_ccy != reporting and account_ccy != asset_ccy:
            _record_missing_historical_fx(state, account_ccy, reporting, trade_date)
        return None

    def _rate_account_to_reporting(tx: LedgerTransaction, account_ccy: str):
        if reporting is None:
            return None
        if account_ccy == reporting:
            return ONE
        if reporting_fx is None:
            return None
        return reporting_fx.rate_at(account_ccy, reporting, tx.executed_at.date())

    def _apply_cash_reporting(state: AccountState, delta_reporting: Decimal | None) -> None:
        if reporting is None:
            return
        if state.cash_reporting_balance is None or delta_reporting is None:
            state.cash_reporting_balance = None
        else:
            state.cash_reporting_balance += delta_reporting

    def _apply_reward_reporting(
        state: AccountState | AssetAccountState, delta_reporting: Decimal | None
    ) -> None:
        if reporting is None:
            return
        if state.reward_income_reporting is None or delta_reporting is None:
            state.reward_income_reporting = None
        else:
            state.reward_income_reporting += delta_reporting

    def _get_state(asset_key: AssetKey, account: AccountState) -> AssetAccountState:
        asset_currency = asset_currencies.get(asset_key)
        _require(asset_currency is not None, f"Varlık bulunamadı: {asset_key.label}")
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
        return state

    def _resolve_extra_state(
        instrument_id: int | None,
        manual_asset_id: int | None,
        tx: LedgerTransaction,
        account: AccountState,
        *,
        label: str,
    ) -> tuple[AssetKey, AssetAccountState] | None:
        key = _asset_key_from_fields(instrument_id, manual_asset_id, label=label)
        if key is None:
            return None
        asset_currency = asset_currencies.get(key)
        _require(asset_currency is not None, f"{label} bulunamadı: {key.label}")
        assert asset_currency is not None
        _require(
            asset_currency == tx.currency,
            f"{label} para birimi işlem para birimiyle aynı olmalıdır.",
        )
        return key, _get_state(key, account)

    def _acquire_state(
        tx: LedgerTransaction,
        account: AccountState,
        state: AssetAccountState,
        add_quantity: Decimal,
        cost_added_asset: Decimal | None,
        fx_add: Decimal,
        *,
        reporting_rate: Decimal | None | object = _MISSING,
        reporting_cost_added: Decimal | None | object = _MISSING,
        count_bought: bool = False,
    ) -> None:
        _require(add_quantity > ZERO, "Varlık ekleme miktarı pozitif olmalıdır.")
        if cost_added_asset is not None:
            _require(cost_added_asset >= ZERO, "Varlık maliyeti negatif olamaz.")
        previous_quantity = state.quantity
        unknown_cost = cost_added_asset is None or (
            previous_quantity > ZERO and state.cost_basis_asset is None
        )
        if unknown_cost:
            # Once an unknown-cost lot enters a position, WAC remains unknown
            # until the position is fully closed; known lots never silently
            # complete/fabricate the unknown cost basis.
            state.quantity += add_quantity
            state.cost_basis_asset = None
            state.avg_cost_asset = None
            state.avg_cost_fx = None
            if reporting is not None:
                state.cost_basis_reporting = None
                state.avg_cost_reporting = None
            if count_bought:
                state.total_bought_quantity += add_quantity
            del tx, account
            return
        assert cost_added_asset is not None
        if previous_quantity == ZERO:
            previous_cost = ZERO
            previous_avg_fx = ZERO
        else:
            previous_cost = state.cost_basis_asset if state.cost_basis_asset is not None else ZERO
            previous_avg_fx = state.avg_cost_fx if state.avg_cost_fx is not None else ZERO
        state.quantity += add_quantity
        previous_cost_basis = previous_cost
        state.cost_basis_asset = previous_cost_basis + cost_added_asset
        state.avg_cost_asset = (
            state.cost_basis_asset / state.quantity if state.quantity > ZERO else ZERO
        )
        if previous_cost_basis == ZERO:
            state.avg_cost_fx = fx_add
        else:
            state.avg_cost_fx = (
                previous_cost_basis * previous_avg_fx + cost_added_asset * fx_add
            ) / (previous_cost_basis + cost_added_asset)
        if reporting is not None:
            if reporting_cost_added is not _MISSING:
                added_reporting = reporting_cost_added
            elif reporting_rate is _MISSING or reporting_rate is None:
                added_reporting = None
            else:
                added_reporting = cost_added_asset * reporting_rate
            if previous_quantity == ZERO:
                state.cost_basis_reporting = added_reporting
                state.avg_cost_reporting = (
                    added_reporting / state.quantity
                    if added_reporting is not None and state.quantity > ZERO
                    else None
                )
            elif state.cost_basis_reporting is None or added_reporting is None:
                state.cost_basis_reporting = None
                state.avg_cost_reporting = None
            else:
                state.cost_basis_reporting += added_reporting
                state.avg_cost_reporting = (
                    state.cost_basis_reporting / state.quantity if state.quantity > ZERO else None
                )
        if count_bought:
            state.total_bought_quantity += add_quantity
        del tx, account

    def _dispose_state(
        tx: LedgerTransaction,
        account: AccountState,
        state: AssetAccountState,
        quantity: Decimal,
        net_proceeds_asset: Decimal,
    ) -> dict[str, Decimal | bool | None]:
        _require(quantity > ZERO, "Varlık çıkış miktarı pozitif olmalıdır.")
        if state.quantity < quantity:
            raise InsufficientPositionError(
                account_id=account.account_id,
                asset=state.asset,
                available=state.quantity,
                requested=quantity,
                executed_at=tx.executed_at,
            )
        cost_basis_known = (
            state.cost_basis_asset is not None
            and state.avg_cost_asset is not None
            and state.avg_cost_fx is not None
        )
        avg_cost = state.cost_basis_asset / state.quantity if cost_basis_known else None
        avg_fx = state.avg_cost_fx if cost_basis_known else None
        cost_removed = quantity * avg_cost if avg_cost is not None else None
        realized_price_asset = (
            net_proceeds_asset - cost_removed if cost_removed is not None else None
        )
        realized_price_account = (
            realized_price_asset * tx.fx_rate if realized_price_asset is not None else None
        )
        realized_fx_account = (
            cost_removed * (tx.fx_rate - avg_fx)
            if cost_removed is not None and avg_fx is not None
            else None
        )
        realized_account = (
            realized_price_account + realized_fx_account
            if realized_price_account is not None and realized_fx_account is not None
            else None
        )
        unknown_realized = not cost_basis_known
        sell_rate: Decimal | None = None
        cost_removed_reporting: Decimal | None = None
        proceeds_reporting: Decimal | None = None
        price_effect_reporting: Decimal | None = None
        fx_effect_reporting: Decimal | None = None
        realized_reporting: Decimal | None = None
        if reporting is not None:
            sell_rate = _rate_asset_to_reporting(
                tx, state.asset_currency, account.currency, state=state
            )
            if not cost_basis_known:
                if sell_rate is not None:
                    proceeds_reporting = net_proceeds_asset * sell_rate
                unknown_realized = True
            else:
                cost_known = state.cost_basis_reporting is not None
                if cost_known:
                    assert state.cost_basis_reporting is not None
                    cost_removed_reporting = quantity * (
                        state.cost_basis_reporting / state.quantity
                    )
                if sell_rate is None or not cost_known:
                    unknown_realized = True
                else:
                    assert cost_removed_reporting is not None
                    assert realized_price_asset is not None
                    proceeds_reporting = net_proceeds_asset * sell_rate
                    price_effect_reporting = realized_price_asset * sell_rate
                    realized_reporting = proceeds_reporting - cost_removed_reporting
                    fx_effect_reporting = realized_reporting - price_effect_reporting

        state.quantity -= quantity
        if state.quantity == ZERO:
            if cost_basis_known:
                state.cost_basis_asset = ZERO
                state.avg_cost_asset = ZERO
                state.avg_cost_fx = ZERO
            else:
                state.cost_basis_asset = None
                state.avg_cost_asset = None
                state.avg_cost_fx = None
            if reporting is not None:
                state.cost_basis_reporting = ZERO if cost_basis_known else None
                state.avg_cost_reporting = None
        else:
            if cost_basis_known:
                assert cost_removed is not None
                assert state.cost_basis_asset is not None
                state.cost_basis_asset -= cost_removed
                state.avg_cost_asset = state.cost_basis_asset / state.quantity
                if reporting is not None and state.cost_basis_reporting is not None:
                    assert cost_removed_reporting is not None
                    state.cost_basis_reporting -= cost_removed_reporting
                    state.avg_cost_reporting = state.cost_basis_reporting / state.quantity
            else:
                state.cost_basis_asset = None
                state.avg_cost_asset = None
                state.avg_cost_fx = None
                if reporting is not None:
                    state.cost_basis_reporting = None
                    state.avg_cost_reporting = None

        if reporting is not None:
            if unknown_realized:
                state.realized_pnl_reporting = None
                state.realized_price_effect_reporting = None
                state.realized_fx_effect_reporting = None
            else:
                if state.realized_pnl_reporting is not None:
                    assert realized_reporting is not None
                    state.realized_pnl_reporting += realized_reporting
                if state.realized_price_effect_reporting is not None:
                    assert price_effect_reporting is not None
                    state.realized_price_effect_reporting += price_effect_reporting
                if state.realized_fx_effect_reporting is not None:
                    assert fx_effect_reporting is not None
                    state.realized_fx_effect_reporting += fx_effect_reporting
        if (
            realized_price_asset is None
            or realized_price_account is None
            or realized_fx_account is None
            or realized_account is None
        ):
            state.realized_pnl_asset = None
            state.realized_pnl_account = None
            state.realized_price_effect_account = None
            state.realized_fx_effect_account = None
        else:
            state.realized_pnl_asset = (
                None
                if state.realized_pnl_asset is None
                else state.realized_pnl_asset + realized_price_asset
            )
            state.realized_pnl_account = (
                None
                if state.realized_pnl_account is None
                else state.realized_pnl_account + realized_account
            )
            state.realized_price_effect_account = (
                None
                if state.realized_price_effect_account is None
                else state.realized_price_effect_account + realized_price_account
            )
            state.realized_fx_effect_account = (
                None
                if state.realized_fx_effect_account is None
                else state.realized_fx_effect_account + realized_fx_account
            )
        return {
            "cost_removed": cost_removed,
            "avg_fx": avg_fx,
            "cost_removed_reporting": cost_removed_reporting,
            "realized_price_asset": realized_price_asset,
            "realized_account": realized_account,
            "realized_reporting": realized_reporting,
            "proceeds_reporting": proceeds_reporting,
            "price_effect_reporting": price_effect_reporting,
            "fx_effect_reporting": fx_effect_reporting,
            "sell_rate": sell_rate,
            "unknown_realized": unknown_realized,
        }

    def _remove_cost_basis(
        tx: LedgerTransaction,
        account: AccountState,
        state: AssetAccountState,
        quantity: Decimal,
    ) -> dict[str, Decimal | None]:
        """Remove quantity/cost for a transfer without any realized P&L."""
        _require(quantity > ZERO, "Varlık transfer miktarı pozitif olmalıdır.")
        if state.quantity < quantity:
            raise InsufficientPositionError(
                account_id=account.account_id,
                asset=state.asset,
                available=state.quantity,
                requested=quantity,
                executed_at=tx.executed_at,
            )
        if state.cost_basis_asset is None or state.avg_cost_fx is None:
            state.quantity -= quantity
            state.cost_basis_asset = None
            state.avg_cost_asset = None
            state.avg_cost_fx = None
            if reporting is not None:
                state.cost_basis_reporting = None
                state.avg_cost_reporting = None
            return {
                "cost_removed": None,
                "cost_removed_reporting": None,
                "avg_fx": None,
            }
        full = quantity == state.quantity
        avg_fx = state.avg_cost_fx
        if full:
            cost_removed = state.cost_basis_asset
            cost_removed_reporting = state.cost_basis_reporting if reporting is not None else None
        else:
            avg_cost = state.cost_basis_asset / state.quantity
            cost_removed = quantity * avg_cost
            cost_removed_reporting = None
            if reporting is not None and state.cost_basis_reporting is not None:
                cost_removed_reporting = quantity * (state.cost_basis_reporting / state.quantity)
        state.quantity -= quantity
        if state.quantity == ZERO:
            state.cost_basis_asset = ZERO
            state.avg_cost_asset = ZERO
            state.avg_cost_fx = ZERO
            if reporting is not None:
                state.cost_basis_reporting = ZERO
                state.avg_cost_reporting = None
        else:
            state.cost_basis_asset -= cost_removed
            state.avg_cost_asset = state.cost_basis_asset / state.quantity
            if reporting is not None and state.cost_basis_reporting is not None:
                assert cost_removed_reporting is not None
                state.cost_basis_reporting -= cost_removed_reporting
                state.avg_cost_reporting = state.cost_basis_reporting / state.quantity
        return {
            "cost_removed": cost_removed,
            "cost_removed_reporting": cost_removed_reporting,
            "avg_fx": avg_fx,
        }

    transfer_groups: dict[str, list[LedgerTransaction]] = {}
    for candidate in transactions:
        if candidate.transaction_type in PAIRED_TRANSFER_TYPES:
            group_id = candidate.transfer_group_id
            _require(
                group_id is not None and bool(group_id.strip()),
                "Varlık transferi transfer_group_id gerektirir.",
            )
            assert group_id is not None
            transfer_groups.setdefault(group_id, []).append(candidate)
    for group_id, members in transfer_groups.items():
        _require(
            len(members) == 2,
            f"Varlık transferi çifti eksik veya çoklu (transfer_group_id={group_id}).",
        )
        out_tx = next((tx for tx in members if tx.transaction_type.endswith("_OUT")), None)
        in_tx = next((tx for tx in members if tx.transaction_type.endswith("_IN")), None)
        _require(
            out_tx is not None and in_tx is not None,
            f"Varlık transferi çifti bir çıkış ve bir giriş gerektirir "
            f"(transfer_group_id={group_id}).",
        )
        assert out_tx is not None and in_tx is not None
        out_asset = _tx_asset_key(out_tx)
        in_asset = _tx_asset_key(in_tx)
        if out_tx.transaction_type in ASSET_TRANSFER_TYPES:
            _require(
                in_tx.transaction_type == "ASSET_TRANSFER_IN",
                f"İç transfer çifti aynı aileden olmalıdır (transfer_group_id={group_id}).",
            )
            _require(
                out_tx.account_id != in_tx.account_id,
                "İç transfer farklı hesaplar arasında olmalıdır.",
            )
            _require(
                out_asset is not None and in_asset is not None and out_asset == in_asset,
                "İç transfer aynı varlıkla yapılmalıdır.",
            )
            _require(
                out_tx.quantity == in_tx.quantity,
                "İç transfer çıkış ve giriş miktarları aynı olmalıdır.",
            )
        else:
            _require(
                out_tx.transaction_type == "TOKEN_MIGRATION_OUT"
                and in_tx.transaction_type == "TOKEN_MIGRATION_IN",
                f"Token migration çifti aynı aileden olmalıdır (transfer_group_id={group_id}).",
            )
            _require(
                out_tx.account_id == in_tx.account_id,
                "Token migration aynı hesapta yapılmalıdır.",
            )
            _require(
                out_asset is not None and in_asset is not None and out_asset != in_asset,
                "Token migration farklı varlıklar arasında yapılmalıdır.",
            )
        _require(
            out_tx.executed_at <= in_tx.executed_at,
            "Varlık transferi çıkışı girişinden sonra olamaz.",
        )
    pending_transfers: dict[str, dict[str, object]] = {}

    def _validate_optional_fields(tx: LedgerTransaction, tx_type: str) -> None:
        secondary_refs = (
            tx.secondary_instrument_id,
            tx.secondary_manual_asset_id,
            tx.secondary_quantity,
        )
        if tx_type in DUAL_ASSET_TRANSACTION_TYPES:
            _require(
                not (
                    tx.secondary_instrument_id is not None
                    and tx.secondary_manual_asset_id is not None
                ),
                "İkincil varlık aynı anda hem enstrüman hem manuel varlık olamaz.",
            )
            if tx.secondary_instrument_id is not None or tx.secondary_manual_asset_id is not None:
                _require(
                    tx.secondary_quantity is not None and tx.secondary_quantity > ZERO,
                    "İkincil varlık miktarı pozitif olmalıdır.",
                )
            else:
                _require(
                    tx.secondary_quantity is None,
                    "İkincil varlık referansı olmadan ikincil miktar girilemez.",
                )
            if tx_type == "SMALL_ASSET_EXCHANGE":
                _require(
                    tx.secondary_instrument_id is not None
                    or tx.secondary_manual_asset_id is not None,
                    "Küçük varlık takası ikincil (BNB) varlık gerektirir.",
                )
        else:
            _require(
                secondary_refs == (None, None, None),
                "İkincil varlık alanları yalnız BUY/SELL/SWAP/SMALL_ASSET_EXCHANGE "
                "işlemlerinde kullanılabilir.",
            )

        secondary_key = _secondary_asset_key(tx)
        has_secondary = secondary_key is not None
        is_peg_eligible = secondary_key in peg_assumption_asset_keys if secondary_key else False
        if tx_type in {"BUY", "SELL"} and has_secondary:
            if is_peg_eligible:
                _require(
                    tx.settlement_conversion_method in SETTLEMENT_CONVERSION_METHODS,
                    "USDT/USD ikincil varlıklı alış/satışta açık dönüşüm varsayımı gerekir "
                    "(PEG_ASSUMPTION).",
                )
            else:
                _require(
                    tx.settlement_conversion_method is None,
                    "PEG_ASSUMPTION yalnızca USDT/USD ikincil enstrümanı için kullanılabilir; "
                    "diğer coin veya manuel varlıklar bu varsayımı kullanamaz.",
                )
        else:
            _require(
                tx.settlement_conversion_method is None,
                "Dönüşüm varsayımı yalnız ikincil varlıklı BUY/SELL işlemlerinde kullanılabilir.",
            )

        fee_refs = (tx.fee_instrument_id, tx.fee_manual_asset_id, tx.fee_quantity)
        if tx_type in FEE_ASSET_TRANSACTION_TYPES:
            _require(
                not (tx.fee_instrument_id is not None and tx.fee_manual_asset_id is not None),
                "Ücret varlığı aynı anda hem enstrüman hem manuel varlık olamaz.",
            )
            if tx.fee_instrument_id is not None or tx.fee_manual_asset_id is not None:
                _require(
                    tx.fee_quantity is not None and tx.fee_quantity > ZERO,
                    "Ücret varlığı miktarı pozitif olmalıdır.",
                )
                _require(tx.fee == ZERO, "Farklı varlıkta ücret alanında fee 0 olmalıdır.")
            else:
                _require(
                    tx.fee_quantity is None,
                    "Ücret varlığı referansı olmadan ücret miktarı girilemez.",
                )
        else:
            _require(
                fee_refs == (None, None, None),
                "Ücret varlığı alanları yalnız BUY/SELL/SWAP işlemlerinde kullanılabilir.",
            )

        if tx_type in ("OPENING_BALANCE", "REWARD"):
            if tx_type == "REWARD":
                _require(
                    tx.total_value is not None and tx.total_value >= ZERO,
                    "Ödül işlemi negatif olmayan toplam değer gerektirir.",
                )
                _require(tx.fee == ZERO, "Açılış/ödül işleminde ücret alanı 0 olmalıdır.")
                _require(
                    tx.valuation_method in REWARD_VALUATION_METHODS,
                    "Ödül için geçerli değerleme yöntemi gereklidir.",
                )
                assert tx.total_value is not None
                if tx.valuation_method == "zero_cost":
                    _require(
                        tx.total_value == ZERO,
                        "Sıfır maliyetli ödülde toplam değer 0 olmalıdır.",
                    )
                else:
                    _require(
                        tx.total_value > ZERO,
                        "Değerlenmiş ödülde toplam değer pozitif olmalıdır.",
                    )
            else:
                _require(tx.fee == ZERO, "Açılış/ödül işleminde ücret alanı 0 olmalıdır.")
                _require(
                    tx.total_value is None or tx.total_value >= ZERO,
                    "Açılış bakiyesi negatif olmayan toplam değer gerektirir.",
                )
                _require(
                    tx.valuation_method in (None, "cost_basis"),
                    "Açılış bakiyesi değerleme yöntemi cost_basis olmalıdır.",
                )
                _require(
                    tx.total_value is not None or tx.valuation_method is None,
                    "Maliyet tabanı bilinmeyen açılış bakiyesinde değerleme yöntemi belirtilemez.",
                )
        elif tx_type == "EXTERNAL_TRANSFER_IN":
            _require(tx.fee == ZERO, "Dış transferde ücret alanı 0 olmalıdır.")
            _require(
                tx.total_value is None or tx.total_value >= ZERO,
                "Dış transfer girişi negatif olmayan toplam maliyet gerektirir.",
            )
            _require(
                tx.valuation_method in (None, "cost_basis"),
                "Dış transfer girişinde değerleme yöntemi cost_basis olmalıdır.",
            )
            _require(
                (tx.total_value is None and tx.valuation_method is None)
                or (tx.total_value is not None and tx.valuation_method == "cost_basis"),
                "Dış transfer girişinde bilinen maliyet total_value ve cost_basis birlikte "
                "verilmelidir; bilinmeyen maliyette ikisi de boş olmalıdır.",
            )
        elif tx_type in TRANSFER_SEMANTIC_TYPES:
            _require(
                tx.fee == ZERO,
                "Transfer ve token migration işlemlerinde ücret alanı 0 olmalıdır.",
            )
            _require(
                tx.total_value is None and tx.valuation_method is None,
                "Toplam değer/değerleme yöntemi transfer ve token migration işlemlerinde "
                "kullanılamaz.",
            )
        elif tx_type == "SMALL_ASSET_EXCHANGE":
            _require(tx.fee == ZERO, "Küçük varlık takasında ücret alanı 0 olmalıdır.")
            if tx.total_value is None:
                _require(
                    tx.valuation_method is None,
                    "Değeri bilinmeyen küçük varlık takasında değerleme yöntemi boş olmalıdır.",
                )
            else:
                _require(
                    tx.total_value > ZERO,
                    "Değeri bilinen küçük varlık takasında toplam değer pozitif olmalıdır.",
                )
                _require(
                    tx.valuation_method in SMALL_ASSET_VALUATION_METHODS,
                    "Küçük varlık takası için geçerli değerleme yöntemi gereklidir.",
                )
        else:
            _require(
                tx.total_value is None and tx.valuation_method is None,
                "Toplam değer/değerleme yöntemi yalnız OPENING_BALANCE, REWARD, "
                "SMALL_ASSET_EXCHANGE ve EXTERNAL_TRANSFER_IN içindir.",
            )

        if tx_type in TRANSFER_SEMANTIC_TYPES or tx_type == "SMALL_ASSET_EXCHANGE":
            _require(
                tx.unit_price == ONE,
                "Transfer, token migration ve küçük varlık takası işlemlerinde birim fiyat "
                "1 olmalıdır.",
            )

        if tx_type in PAIRED_TRANSFER_TYPES:
            _require(
                tx.transfer_group_id is not None and bool(tx.transfer_group_id.strip()),
                "Varlık transferi transfer_group_id gerektirir.",
            )
        else:
            _require(
                tx.transfer_group_id is None,
                "transfer_group_id yalnız iç transfer ve token migration işlemlerinde "
                "kullanılabilir.",
            )

    def _handle_enhanced_trade(
        tx: LedgerTransaction,
        account: AccountState,
        state: AssetAccountState,
        asset_key: AssetKey,
        *,
        tx_type: str,
    ) -> None:
        secondary_key = _secondary_asset_key(tx)
        fee_key = _fee_asset_key(tx)
        require_secondary = tx_type in ("SWAP",)
        if secondary_key is None:
            _require(
                not require_secondary,
                "Takas birincil ve ikincil varlık birlikte gerektirir.",
            )
        else:
            _require(
                secondary_key != asset_key,
                "İkincil varlık birincil varlıkla aynı olamaz.",
            )
        fee_is_asset = False
        fee_state: AssetAccountState | None = None
        fee_value = ZERO
        if fee_key is not None:
            _require(
                fee_key != asset_key and fee_key != secondary_key,
                "Ücret varlığı işlem varlıklarıyla aynı olamaz.",
            )
            _require(tx.fee == ZERO, "Farklı varlıkta ücret alanında fee 0 olmalıdır.")
            assert tx.fee_quantity is not None
            fee_resolved = _resolve_extra_state(
                tx.fee_instrument_id,
                tx.fee_manual_asset_id,
                tx,
                account,
                label="Ücret varlığı",
            )
            assert fee_resolved is not None
            _, fee_state = fee_resolved
            if fee_state.quantity < tx.fee_quantity:
                raise InsufficientPositionError(
                    account_id=account.account_id,
                    asset=fee_state.asset,
                    available=fee_state.quantity,
                    requested=tx.fee_quantity,
                    executed_at=tx.executed_at,
                )
            if fee_state.cost_basis_asset is None or fee_state.avg_cost_asset is None:
                raise InvalidLedgerEntryError(
                    "Ücret varlığının maliyet tabanı bilinmiyor; ücret değeri hesaplanamaz."
                )
            fee_avg_cost = fee_state.cost_basis_asset / fee_state.quantity
            fee_value = tx.fee_quantity * fee_avg_cost
            _dispose_state(tx, account, fee_state, tx.fee_quantity, fee_value)
            fee_is_asset = True
        else:
            _require(
                tx.fee_quantity is None,
                "Ücret varlığı olmadan ücret miktarı girilemez.",
            )
            fee_value = tx.fee

        gross_asset = tx.quantity * tx.unit_price
        secondary_state: AssetAccountState | None = None
        secondary_qty: Decimal | None = None
        if secondary_key is not None:
            secondary_resolved = _resolve_extra_state(
                tx.secondary_instrument_id,
                tx.secondary_manual_asset_id,
                tx,
                account,
                label="İkincil varlık",
            )
            assert secondary_resolved is not None
            _, secondary_state = secondary_resolved
            assert tx.secondary_quantity is not None
            secondary_qty = tx.secondary_quantity

        fee_account = fee_value * tx.fx_rate

        if tx_type == "BUY":
            primary_reporting_rate: Decimal | None | object = _MISSING
            if reporting is not None:
                primary_reporting_rate = _rate_asset_to_reporting(
                    tx, state.asset_currency, account.currency, state=state
                )
            buy_cost_asset = gross_asset + fee_value
            _acquire_state(
                tx,
                account,
                state,
                tx.quantity,
                buy_cost_asset,
                tx.fx_rate,
                reporting_rate=primary_reporting_rate,
                count_bought=True,
            )
            if secondary_state is not None:
                assert secondary_qty is not None
                _dispose_state(tx, account, secondary_state, secondary_qty, gross_asset)
                if fee_value > ZERO and not fee_is_asset:
                    account.cash_balance -= fee_account
                    if reporting is not None:
                        if primary_reporting_rate is _MISSING or primary_reporting_rate is None:
                            _apply_cash_reporting(account, None)
                        else:
                            _apply_cash_reporting(account, -fee_value * primary_reporting_rate)
            else:
                cash_out_asset = gross_asset + (ZERO if fee_is_asset else fee_value)
                account.cash_balance -= cash_out_asset * tx.fx_rate
                if reporting is not None:
                    if primary_reporting_rate is _MISSING or primary_reporting_rate is None:
                        _apply_cash_reporting(account, None)
                    else:
                        _apply_cash_reporting(account, -cash_out_asset * primary_reporting_rate)
            account.fees_total += fee_account
            state.fees_asset += fee_value
            state.fees_account += fee_account
            account.transaction_count += 1
            return

        # SELL / SWAP: fee reduces primary realized proceeds exactly once.
        net_proceeds_asset = gross_asset - fee_value
        disposal = _dispose_state(tx, account, state, tx.quantity, net_proceeds_asset)
        if secondary_state is not None:
            assert secondary_qty is not None
            secondary_cost = gross_asset if fee_is_asset else net_proceeds_asset
            secondary_reporting_rate: Decimal | None | object = _MISSING
            if reporting is not None:
                secondary_reporting_rate = _rate_asset_to_reporting(
                    tx,
                    secondary_state.asset_currency,
                    account.currency,
                    state=secondary_state,
                )
            _acquire_state(
                tx,
                account,
                secondary_state,
                secondary_qty,
                secondary_cost,
                tx.fx_rate,
                reporting_rate=secondary_reporting_rate,
            )
        else:
            cash_received_asset = gross_asset if fee_is_asset else net_proceeds_asset
            account.cash_balance += cash_received_asset * tx.fx_rate
            if reporting is not None:
                if fee_is_asset:
                    sell_rate = disposal["sell_rate"]
                    if sell_rate is None:
                        _apply_cash_reporting(account, None)
                    else:
                        assert isinstance(sell_rate, Decimal)
                        _apply_cash_reporting(account, cash_received_asset * sell_rate)
                else:
                    proceeds_reporting = disposal["proceeds_reporting"]
                    assert proceeds_reporting is None or isinstance(proceeds_reporting, Decimal)
                    _apply_cash_reporting(account, proceeds_reporting)
        account.fees_total += fee_account
        state.fees_asset += fee_value
        state.fees_account += fee_account
        account.transaction_count += 1

    def _handle_small_asset_exchange(
        tx: LedgerTransaction,
        account: AccountState,
        state: AssetAccountState,
        asset_key: AssetKey,
    ) -> None:
        secondary_key = _secondary_asset_key(tx)
        _require(
            secondary_key is not None,
            "Küçük varlık takası ikincil (BNB) varlık gerektirir.",
        )
        assert secondary_key is not None
        _require(secondary_key != asset_key, "İkincil varlık birincil varlıkla aynı olamaz.")
        _require(tx.fee == ZERO, "Küçük varlık takasında ücret alanı 0 olmalıdır.")
        assert tx.secondary_quantity is not None
        secondary_qty = tx.secondary_quantity
        secondary_resolved = _resolve_extra_state(
            tx.secondary_instrument_id,
            tx.secondary_manual_asset_id,
            tx,
            account,
            label="İkincil varlık",
        )
        assert secondary_resolved is not None
        _, secondary_state = secondary_resolved

        if tx.total_value is None:
            # Unknown exchange value: remove source quantity and known WAC
            # proportionally without fabricating proceeds, then acquire BNB at
            # unknown cost. Realized P&L becomes unknown and must never be shown
            # as zero.
            _remove_cost_basis(tx, account, state, tx.quantity)
            state.realized_pnl_asset = None
            state.realized_pnl_account = None
            state.realized_price_effect_account = None
            state.realized_fx_effect_account = None
            state.realized_pnl_reporting = None
            state.realized_price_effect_reporting = None
            state.realized_fx_effect_reporting = None
            _acquire_state(tx, account, secondary_state, secondary_qty, None, tx.fx_rate)
            account.transaction_count += 1
            return

        # Known verified/manual USD value: proceeds realize source P&L against
        # source WAC (unknown source WAC yields NULL P&L) and become the BNB
        # acquisition cost.
        proceeds = tx.total_value
        _dispose_state(tx, account, state, tx.quantity, proceeds)
        secondary_reporting_rate: Decimal | None | object = _MISSING
        if reporting is not None:
            secondary_reporting_rate = _rate_asset_to_reporting(
                tx,
                secondary_state.asset_currency,
                account.currency,
                state=secondary_state,
            )
        _acquire_state(
            tx,
            account,
            secondary_state,
            secondary_qty,
            proceeds,
            tx.fx_rate,
            reporting_rate=secondary_reporting_rate,
        )
        account.transaction_count += 1

    for account in accounts.values():
        result.accounts[account.id] = AccountState(account_id=account.id, currency=account.currency)

    for tx in sorted(transactions, key=_sort_key):
        tx_type = tx.transaction_type
        _require(tx_type in TRANSACTION_TYPES, f"Desteklenmeyen işlem türü: {tx_type!r}")
        account = result.accounts.get(tx.account_id)
        _require(account is not None, f"Hesap bulunamadı: {tx.account_id}")
        assert account is not None

        _require(tx.quantity > ZERO, "İşlem miktarı sıfır veya negatif olamaz.")
        if tx_type in ("OPENING_BALANCE", "REWARD"):
            _require(tx.unit_price >= ZERO, "Birim fiyat negatif olamaz.")
        else:
            _require(tx.unit_price > ZERO, "Birim fiyat sıfır veya negatif olamaz.")
        _require(tx.fee >= ZERO, "Komisyon/ücret negatif olamaz.")
        _require(tx.fx_rate is not None and tx.fx_rate > ZERO, "Döviz kuru pozitif olmalıdır.")
        _require(tx.currency in SUPPORTED_CURRENCIES, f"Desteklenmeyen para birimi: {tx.currency}")
        _validate_optional_fields(tx, tx_type)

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
                rate_acc = _rate_account_to_reporting(tx, account.currency)
                _apply_cash_reporting(account, amount * rate_acc if rate_acc is not None else None)
            elif tx_type == "WITHDRAWAL":
                account.cash_balance -= amount
                account.withdrawals += amount
                rate_acc = _rate_account_to_reporting(tx, account.currency)
                _apply_cash_reporting(account, -amount * rate_acc if rate_acc is not None else None)
            else:  # FEE
                account.cash_balance -= amount
                account.fees_total += amount
                rate_acc = _rate_account_to_reporting(tx, account.currency)
                _apply_cash_reporting(account, -amount * rate_acc if rate_acc is not None else None)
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
            if reporting is not None:
                source_rate = _rate_account_to_reporting(tx, account.currency)
                if source_rate is None and destination.currency == reporting:
                    source_rate = tx.fx_rate
                _apply_cash_reporting(
                    account, -source_amount * source_rate if source_rate is not None else None
                )
                dest_rate = _rate_account_to_reporting(tx, destination.currency)
                if dest_rate is None and account.currency == reporting:
                    dest_rate = ONE / tx.fx_rate
                _apply_cash_reporting(
                    destination,
                    destination_amount * dest_rate if dest_rate is not None else None,
                )
            continue

        # Asset-linked transaction types.
        if tx_type in ASSET_REQUIRED_TRANSACTION_TYPES:
            _require(
                asset_key is not None,
                "Varlık gerektiren işlemler bir varlık referansı gerektirir.",
            )
            _require(tx.transfer_account_id is None, "Varlık işlemleri transfer hesabı taşıyamaz.")
        elif tx_type == "DIVIDEND":
            _require(tx.transfer_account_id is None, "Temettü işlemi transfer hesabı taşıyamaz.")
            _require(tx.unit_price == ONE, "Temettü işlemlerinde birim fiyat 1 olmalıdır.")

        state: AssetAccountState | None = None
        asset_currency: str | None = None
        if asset_key is not None:
            asset_currency = asset_currencies.get(asset_key)
            _require(asset_currency is not None, f"Varlık bulunamadı: {asset_key.label}")
            assert asset_currency is not None
            _require(
                tx.currency == asset_currency,
                "İşlem para birimi varlığın para birimiyle aynı olmalıdır.",
            )
            state = _get_state(asset_key, account)
        else:
            _require(
                tx_type == "DIVIDEND",
                "Bu işlem türü varlık referansı gerektirir.",
            )
            _require(
                account.currency == tx.currency,
                "Varlıksız temettü işlemi hesap para biriminde olmalıdır.",
            )
            _require(tx.unit_price == ONE, "Temettü işlemlerinde birim fiyat 1 olmalıdır.")

        if tx_type in ("BUY", "SELL", "SWAP"):
            assert state is not None and asset_key is not None
            _handle_enhanced_trade(tx, account, state, asset_key, tx_type=tx_type)
            continue

        if tx_type == "SMALL_ASSET_EXCHANGE":
            assert state is not None and asset_key is not None
            _handle_small_asset_exchange(tx, account, state, asset_key)
            continue

        if tx_type in PAIRED_TRANSFER_TYPES:
            assert state is not None
            _require(
                tx.fee == ZERO,
                "Transfer ve token migration işlemlerinde ücret alanı 0 olmalıdır.",
            )
            assert tx.transfer_group_id is not None
            group_id = tx.transfer_group_id
            if tx_type.endswith("_OUT"):
                _require(
                    group_id not in pending_transfers,
                    f"Varlık transferi çıkışı birden fazla kez görüldü ({group_id}).",
                )
                removal = _remove_cost_basis(tx, account, state, tx.quantity)
                pending_transfers[group_id] = {
                    "quantity": tx.quantity,
                    "cost": removal["cost_removed"],
                    "reporting": removal["cost_removed_reporting"],
                    "avg_fx": removal["avg_fx"],
                }
                account.transaction_count += 1
                continue
            pending = pending_transfers.pop(group_id, None)
            _require(
                pending is not None,
                f"Varlık transferi girişinin eşleşen çıkışı bulunamadı ({group_id}).",
            )
            assert pending is not None
            pending_cost = pending["cost"]
            pending_reporting = pending["reporting"]
            pending_avg_fx = pending["avg_fx"]
            assert pending_cost is None or isinstance(pending_cost, Decimal)
            assert pending_avg_fx is None or isinstance(pending_avg_fx, Decimal)
            assert pending_reporting is None or isinstance(pending_reporting, Decimal)
            reporting_cost_added: Decimal | None | object = _MISSING
            if reporting is not None:
                reporting_cost_added = pending_reporting
            # The total cost removed from the source is transferred as-is; it is
            # never rescaled by the target quantity (token migration semantics).
            _acquire_state(
                tx,
                account,
                state,
                tx.quantity,
                pending_cost,
                pending_avg_fx if pending_avg_fx is not None else tx.fx_rate,
                reporting_cost_added=reporting_cost_added,
            )
            account.transaction_count += 1
            continue

        if tx_type in EXTERNAL_TRANSFER_TYPES:
            assert state is not None
            _require(tx.fee == ZERO, "Dış transferde ücret alanı 0 olmalıdır.")
            assert tx.transfer_group_id is None
            if tx_type == "EXTERNAL_TRANSFER_OUT":
                _remove_cost_basis(tx, account, state, tx.quantity)
                account.transaction_count += 1
                continue
            cost_added = tx.total_value
            primary_rate: Decimal | None | object = _MISSING
            reporting_cost_added = _MISSING
            if reporting is not None and cost_added is not None:
                if cost_added == ZERO:
                    reporting_cost_added = ZERO
                else:
                    primary_rate = _rate_asset_to_reporting(
                        tx, state.asset_currency, account.currency, state=state
                    )
            _acquire_state(
                tx,
                account,
                state,
                tx.quantity,
                cost_added,
                tx.fx_rate,
                reporting_rate=primary_rate,
                reporting_cost_added=reporting_cost_added,
            )
            account.transaction_count += 1
            continue

        if tx_type in ("OPENING_BALANCE", "REWARD"):
            assert state is not None
            if tx_type == "OPENING_BALANCE" and tx.total_value is None:
                _acquire_state(tx, account, state, tx.quantity, None, tx.fx_rate)
                account.transaction_count += 1
                continue
            assert tx.total_value is not None
            cost_added = tx.total_value
            primary_rate: Decimal | None | object = _MISSING
            reporting_cost_added: Decimal | None | object = _MISSING
            if reporting is not None:
                if cost_added == ZERO:
                    reporting_cost_added = ZERO
                else:
                    primary_rate = _rate_asset_to_reporting(
                        tx, state.asset_currency, account.currency, state=state
                    )
            _acquire_state(
                tx,
                account,
                state,
                tx.quantity,
                cost_added,
                tx.fx_rate,
                reporting_rate=primary_rate,
                reporting_cost_added=reporting_cost_added,
            )
            if tx_type == "REWARD":
                reward_account = cost_added * tx.fx_rate
                state.reward_income_asset += cost_added
                state.reward_income_account += reward_account
                account.reward_income += reward_account
                if reporting is not None:
                    if cost_added == ZERO:
                        reward_reporting: Decimal | None = ZERO
                    elif primary_rate is _MISSING or primary_rate is None:
                        reward_reporting = None
                    else:
                        assert isinstance(primary_rate, Decimal)
                        reward_reporting = cost_added * primary_rate
                    _apply_reward_reporting(state, reward_reporting)
                    _apply_reward_reporting(account, reward_reporting)
            account.transaction_count += 1
            continue

        if tx_type == "DIVIDEND":
            net_asset = tx.quantity - tx.fee
            net_account = net_asset * tx.fx_rate
            fee_account = tx.fee * tx.fx_rate
            account.cash_balance += net_account
            account.dividends_net += net_account
            account.fees_total += fee_account
            if reporting is not None:
                if asset_currency is not None:
                    dividend_rate = _rate_asset_to_reporting(tx, asset_currency, account.currency)
                    if dividend_rate is None and account.currency == reporting:
                        dividend_rate = tx.fx_rate
                    dividend_delta = (
                        net_asset * dividend_rate if dividend_rate is not None else None
                    )
                else:
                    dividend_rate = _rate_account_to_reporting(tx, account.currency)
                    dividend_delta = (
                        net_account * dividend_rate if dividend_rate is not None else None
                    )
                _apply_cash_reporting(account, dividend_delta)
            if state is not None:
                state.dividends_asset += net_asset
                state.dividends_account += net_account
                state.fees_asset += tx.fee
                state.fees_account += fee_account
            account.transaction_count += 1
            continue

        raise InvalidLedgerEntryError(f"Desteklenmeyen işlem türü: {tx_type!r}")

    _require(not pending_transfers, "Eşleşmeyen varlık transferi çıkışı bırakıldı.")
    return result


@dataclass(frozen=True, slots=True)
class WarningDetail:
    """Machine-readable context for a data-quality or stale-data warning."""

    code: str
    base_currency: str | None = None
    quote_currency: str | None = None
    required_date: date | None = None
    observed_date: date | None = None
    context: str | None = None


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
    avg_cost: Decimal | None
    cost_basis: Decimal | None
    market_value: Decimal | None
    unrealized_pnl: Decimal | None
    realized_pnl: Decimal | None
    dividends: Decimal
    reward_income: Decimal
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
    reward_income_display: Decimal | None
    fees_display: Decimal | None
    market_value_reporting: Decimal | None = None
    cost_basis_reporting: Decimal | None = None
    unrealized_pnl_reporting: Decimal | None = None
    price_effect_reporting: Decimal | None = None
    fx_effect_reporting: Decimal | None = None
    reward_income_reporting: Decimal | None = None
    return_pct_reporting: Decimal | None = None
    warnings: list[str] = field(default_factory=list)
    warning_details: list[WarningDetail] = field(default_factory=list)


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
    reward_income: Decimal
    reward_income_display: Decimal | None
    transfer_in: Decimal
    transfer_out: Decimal
    transaction_count: int
    reward_income_reporting: Decimal | None = None
    cash_balance_reporting: Decimal | None = None
    warnings: list[str] = field(default_factory=list)
    warning_details: list[WarningDetail] = field(default_factory=list)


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
    reward_income: Decimal | None
    reward_income_reporting: Decimal | None
    fees: Decimal | None
    position_count: int
    account_count: int
    missing_price_count: int
    missing_fx_count: int
    warnings: list[str] = field(default_factory=list)
    reporting_currency: str | None = None
    total_value_reporting: Decimal | None = None
    total_positions_value_reporting: Decimal | None = None
    total_cash_value_reporting: Decimal | None = None
    total_cost_basis_reporting: Decimal | None = None
    unrealized_pnl_reporting: Decimal | None = None
    unrealized_price_effect_reporting: Decimal | None = None
    unrealized_fx_effect_reporting: Decimal | None = None
    realized_pnl_reporting: Decimal | None = None
    realized_price_effect_reporting: Decimal | None = None
    realized_fx_effect_reporting: Decimal | None = None
    return_pct_reporting: Decimal | None = None
    missing_historical_fx_count: int = 0
    missing_current_fx_count: int = 0
    stale_price_count: int = 0
    stale_fx_pair_count: int = 0
    warning_details: list[WarningDetail] = field(default_factory=list)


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
    reporting_currency: str | None = None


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
        if amount is None:
            return None, False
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
    as_of_date: date | None = None,
    fx_as_of_dates: Mapping[tuple[str, str], date] | None = None,
    stale_fx_pairs: set[tuple[str, str]] | None = None,
) -> PortfolioView:
    """Value ledger states in the requested display/reporting currencies."""
    display = display_currency.upper()
    reporting = ledger.reporting_currency
    fx_dates = fx_as_of_dates or {}
    stale_pairs = stale_fx_pairs or set()
    states_by_asset: dict[AssetKey, list[AssetAccountState]] = {}
    for state in ledger.asset_states.values():
        states_by_asset.setdefault(state.asset, []).append(state)

    def _is_stale(observed: date | None) -> bool:
        if observed is None or as_of_date is None:
            return False
        return (as_of_date - observed).days > PORTFOLIO_STALE_AFTER_DAYS

    global_warnings: set[str] = set()
    if stale_pairs:
        global_warnings.add("stale_fx")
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

        qty_states = [state for state in states if state.quantity > ZERO]
        cost_unknown = any(
            state.cost_basis_asset is None
            or state.avg_cost_asset is None
            or state.avg_cost_fx is None
            for state in qty_states
        )
        cost_basis: Decimal | None
        avg_cost: Decimal | None
        if cost_unknown:
            cost_basis = None
            avg_cost = None
        else:
            cost_basis = sum(
                (
                    state.cost_basis_asset
                    for state in qty_states
                    if state.cost_basis_asset is not None
                ),
                ZERO,
            )
            avg_cost = cost_basis / total_quantity if total_quantity > ZERO else ZERO
        if any(state.realized_pnl_asset is None for state in states):
            realized_asset: Decimal | None = None
        else:
            realized_asset = sum(
                (
                    state.realized_pnl_asset
                    for state in states
                    if state.realized_pnl_asset is not None
                ),
                ZERO,
            )
        dividends_asset = sum((state.dividends_asset for state in states), ZERO)
        reward_asset = sum((state.reward_income_asset for state in states), ZERO)
        fees_asset = sum((state.fees_asset for state in states), ZERO)
        total_bought = sum((state.total_bought_quantity for state in states), ZERO)
        market_value = total_quantity * price if price is not None else None
        unrealized_asset = (
            market_value - cost_basis
            if market_value is not None and cost_basis is not None
            else None
        )

        warnings: set[str] = set()
        warning_details: list[WarningDetail] = []
        if cost_unknown:
            warnings.add("unknown_cost_basis")
            global_warnings.add("unknown_cost_basis")
            warning_details.append(
                WarningDetail(
                    code="unknown_cost_basis",
                    base_currency=meta.currency,
                    context="position_cost",
                )
            )
        mv_display: Decimal | None = None
        cost_display: Decimal | None = None
        unrealized_display: Decimal | None = None
        price_effect_display: Decimal | None = None
        fx_effect_display: Decimal | None = None
        mv_reporting: Decimal | None = None
        cost_reporting: Decimal | None = None
        unrealized_reporting: Decimal | None = None
        price_effect_reporting: Decimal | None = None
        fx_effect_reporting: Decimal | None = None
        return_pct_reporting: Decimal | None = None

        if price is None:
            warnings.add("missing_price")
            global_warnings.add("missing_price")
        elif quote.price_date is not None and _is_stale(quote.price_date):
            warnings.add("stale_price")
            global_warnings.add("stale_price")
            warning_details.append(
                WarningDetail(
                    code="stale_price",
                    required_date=as_of_date,
                    observed_date=quote.price_date,
                    context="price_valuation",
                )
            )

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
                computed_mv_display += position_value_account * account_to_display
                if cost_unknown:
                    continue
                assert state.cost_basis_asset is not None
                assert state.avg_cost_asset is not None
                assert state.avg_cost_fx is not None
                price_effect_account = (
                    (price - state.avg_cost_asset) * state.quantity * asset_to_account
                )
                fx_effect_account = (
                    state.avg_cost_asset * state.quantity * (asset_to_account - state.avg_cost_fx)
                )
                cost_account = state.cost_basis_asset * state.avg_cost_fx
                computed_cost_display += cost_account * account_to_display
                computed_price_effect += price_effect_account * account_to_display
                computed_fx_effect += fx_effect_account * account_to_display

            if fx_ok:
                mv_display = computed_mv_display
                if not cost_unknown:
                    cost_display = computed_cost_display
                    price_effect_display = computed_price_effect
                    fx_effect_display = computed_fx_effect
                    unrealized_display = computed_price_effect + computed_fx_effect
        else:
            # Even without a price, the historical cost in display currency is
            # still meaningful when the account-to-display FX rate exists.
            computed_cost = ZERO
            cost_fx_ok = True
            if not cost_unknown:
                for state in qty_states:
                    assert state.cost_basis_asset is not None
                    assert state.avg_cost_fx is not None
                    account = ledger.accounts[state.account_id]
                    account_to_display = fx.rate(account.currency, display)
                    cost_account = state.cost_basis_asset * state.avg_cost_fx
                    if account_to_display is None and cost_account != ZERO:
                        cost_fx_ok = False
                        warnings.add("missing_fx")
                        global_warnings.add("missing_fx")
                        break
                    converted, failed = _convert_nonzero(cost_account, account_to_display)
                    if failed:
                        cost_fx_ok = False
                        warnings.add("missing_fx")
                        global_warnings.add("missing_fx")
                        break
                    if converted is not None:
                        computed_cost += converted
                if cost_fx_ok:
                    cost_display = computed_cost

        if reporting is not None:
            # Historical cost in reporting currency comes from the ledger replay
            # at trade-date FX; never replaced with the current rate.
            if cost_unknown:
                cost_reporting = None
            elif all(state.cost_basis_reporting is not None for state in qty_states):
                cost_reporting = sum(
                    (
                        state.cost_basis_reporting
                        for state in qty_states
                        if state.cost_basis_reporting is not None
                    ),
                    ZERO,
                )
            else:
                warnings.update(("missing_fx", "missing_historical_fx"))
                global_warnings.update(("missing_fx", "missing_historical_fx"))
                for state in qty_states:
                    for base_ccy, quote_ccy, required_date in state.missing_historical_fx_details:
                        detail = WarningDetail(
                            code="missing_historical_fx",
                            base_currency=base_ccy,
                            quote_currency=quote_ccy,
                            required_date=required_date,
                            context="position_cost",
                        )
                        if detail not in warning_details:
                            warning_details.append(detail)
                if not any(detail.code == "missing_historical_fx" for detail in warning_details):
                    warning_details.append(
                        WarningDetail(
                            code="missing_historical_fx",
                            base_currency=meta.currency,
                            quote_currency=reporting,
                            required_date=None,
                            context="position_cost",
                        )
                    )
            if price is not None:
                current_rate, used_current_pairs = fx.resolve(meta.currency, reporting)
                if current_rate is None:
                    warnings.update(("missing_fx", "missing_current_fx"))
                    global_warnings.update(("missing_fx", "missing_current_fx"))
                    detail = WarningDetail(
                        code="missing_current_fx",
                        base_currency=meta.currency,
                        quote_currency=reporting,
                        required_date=as_of_date,
                        context="market_valuation",
                    )
                    if detail not in warning_details:
                        warning_details.append(detail)
                else:
                    for pair in used_current_pairs:
                        if pair in stale_pairs:
                            warnings.add("stale_fx")
                            global_warnings.add("stale_fx")
                            detail = WarningDetail(
                                code="stale_fx",
                                base_currency=pair[0],
                                quote_currency=pair[1],
                                required_date=as_of_date,
                                observed_date=fx_dates.get(pair),
                                context="market_valuation",
                            )
                            if detail not in warning_details:
                                warning_details.append(detail)
                    computed_mv_reporting = sum(
                        (state.quantity * price * current_rate for state in qty_states), ZERO
                    )
                    mv_reporting = computed_mv_reporting
                    if cost_reporting is not None:
                        assert all(state.avg_cost_asset is not None for state in qty_states)
                        computed_price_effect_reporting = sum(
                            (
                                (price - state.avg_cost_asset) * state.quantity * current_rate
                                for state in qty_states
                            ),
                            ZERO,
                        )
                        price_effect_reporting = computed_price_effect_reporting
                        fx_effect_reporting = (
                            computed_mv_reporting - computed_price_effect_reporting - cost_reporting
                        )
                        unrealized_reporting = computed_mv_reporting - cost_reporting
            # Output precision policy: cost/market value/price effect are rounded
            # once to 8 decimals; FX effect is the exact residual so output
            # identities hold without 1e-8 drift.
            if mv_reporting is not None:
                mv_reporting = quantize_output(mv_reporting)
            if cost_reporting is not None:
                cost_reporting = quantize_output(cost_reporting)
            if mv_reporting is not None and cost_reporting is not None:
                unrealized_reporting = mv_reporting - cost_reporting
                if price_effect_reporting is not None:
                    price_effect_reporting = quantize_output(price_effect_reporting)
                    fx_effect_reporting = unrealized_reporting - price_effect_reporting
                if cost_reporting > ZERO:
                    return_pct_reporting = quantize_output(
                        unrealized_reporting / cost_reporting * Decimal("100")
                    )
            else:
                unrealized_reporting = None
                fx_effect_reporting = None
                return_pct_reporting = None

        realized_display, realized_missing = _display_for_states(
            states, ledger, fx, display, attribute="realized_pnl_account"
        )
        dividends_display, dividends_missing = _display_for_states(
            states, ledger, fx, display, attribute="dividends_account"
        )
        reward_display, reward_missing = _display_for_states(
            states, ledger, fx, display, attribute="reward_income_account"
        )
        fees_display, fees_missing = _display_for_states(
            states, ledger, fx, display, attribute="fees_account"
        )
        if realized_missing or dividends_missing or reward_missing or fees_missing:
            warnings.add("missing_fx")
            global_warnings.add("missing_fx")

        reward_reporting: Decimal | None = None
        if reporting is not None:
            if any(state.reward_income_reporting is None for state in states):
                warnings.update(("missing_fx", "missing_historical_fx"))
                global_warnings.update(("missing_fx", "missing_historical_fx"))
                for state in states:
                    if state.reward_income_reporting is None:
                        for (
                            base_ccy,
                            quote_ccy,
                            required_date,
                        ) in state.missing_historical_fx_details:
                            detail = WarningDetail(
                                code="missing_historical_fx",
                                base_currency=base_ccy,
                                quote_currency=quote_ccy,
                                required_date=required_date,
                                context="reward_income",
                            )
                            if detail not in warning_details:
                                warning_details.append(detail)
                if not any(
                    detail.code == "missing_historical_fx" and detail.context == "reward_income"
                    for detail in warning_details
                ):
                    warning_details.append(
                        WarningDetail(
                            code="missing_historical_fx",
                            base_currency=meta.currency,
                            quote_currency=reporting,
                            required_date=None,
                            context="reward_income",
                        )
                    )
            else:
                reward_reporting = sum(
                    (
                        state.reward_income_reporting
                        for state in states
                        if state.reward_income_reporting is not None
                    ),
                    ZERO,
                )

        warning_order = {
            "missing_price": 0,
            "stale_price": 1,
            "unknown_cost_basis": 2,
            "missing_historical_fx": 3,
            "missing_current_fx": 4,
            "stale_fx": 5,
            "missing_fx": 6,
        }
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
                avg_cost=(quantize_output(avg_cost) if avg_cost is not None else None),
                cost_basis=(quantize_output(cost_basis) if cost_basis is not None else None),
                market_value=(quantize_output(market_value) if market_value is not None else None),
                unrealized_pnl=(
                    quantize_output(unrealized_asset) if unrealized_asset is not None else None
                ),
                realized_pnl=(
                    quantize_output(realized_asset) if realized_asset is not None else None
                ),
                dividends=quantize_output(dividends_asset),
                reward_income=quantize_output(reward_asset),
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
                reward_income_display=(
                    quantize_output(reward_display) if reward_display is not None else None
                ),
                fees_display=(quantize_output(fees_display) if fees_display is not None else None),
                market_value_reporting=(
                    quantize_output(mv_reporting) if mv_reporting is not None else None
                ),
                cost_basis_reporting=(
                    quantize_output(cost_reporting) if cost_reporting is not None else None
                ),
                unrealized_pnl_reporting=(
                    quantize_output(unrealized_reporting)
                    if unrealized_reporting is not None
                    else None
                ),
                price_effect_reporting=(
                    quantize_output(price_effect_reporting)
                    if price_effect_reporting is not None
                    else None
                ),
                fx_effect_reporting=(
                    quantize_output(fx_effect_reporting)
                    if fx_effect_reporting is not None
                    else None
                ),
                reward_income_reporting=(
                    quantize_output(reward_reporting) if reward_reporting is not None else None
                ),
                return_pct_reporting=(
                    return_pct_reporting if return_pct_reporting is not None else None
                ),
                warnings=sorted(warnings, key=lambda code: warning_order.get(code, 99)),
                warning_details=warning_details,
            )
        )

    positions.sort(key=lambda position: (position.symbol, position.asset.kind, position.asset.id))

    account_views: list[AccountPortfolioView] = []
    for account in ledger.accounts.values():
        rate = fx.rate(account.currency, display)
        cash_display, cash_missing = _convert_nonzero(account.cash_balance, rate)
        account_warnings: list[str] = []
        account_warning_details: list[WarningDetail] = []
        if cash_missing:
            account_warnings.append("missing_fx")
            global_warnings.add("missing_fx")
        cash_reporting: Decimal | None = None
        if reporting is not None:
            reporting_rate, used_account_pairs = fx.resolve(account.currency, reporting)
            cash_reporting, cash_reporting_missing = _convert_nonzero(
                account.cash_balance, reporting_rate
            )
            if cash_reporting_missing:
                for code in ("missing_fx", "missing_current_fx"):
                    if code not in account_warnings:
                        account_warnings.append(code)
                    global_warnings.add(code)
                detail = WarningDetail(
                    code="missing_current_fx",
                    base_currency=account.currency,
                    quote_currency=reporting,
                    required_date=as_of_date,
                    context="cash_valuation",
                )
                if detail not in account_warning_details:
                    account_warning_details.append(detail)
            else:
                for pair in used_account_pairs:
                    if pair in stale_pairs:
                        if "stale_fx" not in account_warnings:
                            account_warnings.append("stale_fx")
                        global_warnings.add("stale_fx")
                        detail = WarningDetail(
                            code="stale_fx",
                            base_currency=pair[0],
                            quote_currency=pair[1],
                            required_date=as_of_date,
                            observed_date=fx_dates.get(pair),
                            context="cash_valuation",
                        )
                        if detail not in account_warning_details:
                            account_warning_details.append(detail)
        reward_display, reward_display_missing = _convert_nonzero(account.reward_income, rate)
        if reward_display_missing:
            if "missing_fx" not in account_warnings:
                account_warnings.append("missing_fx")
            global_warnings.add("missing_fx")
        reward_reporting: Decimal | None = None
        if reporting is not None:
            reward_reporting = account.reward_income_reporting
            if reward_reporting is None:
                for code in ("missing_fx", "missing_historical_fx"):
                    if code not in account_warnings:
                        account_warnings.append(code)
                    global_warnings.add(code)
                reward_states = [
                    state
                    for state in ledger.asset_states.values()
                    if state.account_id == account.account_id
                    and state.reward_income_reporting is None
                ]
                for state in reward_states:
                    for base_ccy, quote_ccy, required_date in state.missing_historical_fx_details:
                        detail = WarningDetail(
                            code="missing_historical_fx",
                            base_currency=base_ccy,
                            quote_currency=quote_ccy,
                            required_date=required_date,
                            context="reward_income",
                        )
                        if detail not in account_warning_details:
                            account_warning_details.append(detail)
                if not any(
                    detail.code == "missing_historical_fx" and detail.context == "reward_income"
                    for detail in account_warning_details
                ):
                    account_warning_details.append(
                        WarningDetail(
                            code="missing_historical_fx",
                            base_currency=account.currency,
                            quote_currency=reporting,
                            required_date=None,
                            context="reward_income",
                        )
                    )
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
                reward_income=quantize_output(account.reward_income),
                reward_income_display=(
                    quantize_output(reward_display) if reward_display is not None else None
                ),
                reward_income_reporting=(
                    quantize_output(reward_reporting) if reward_reporting is not None else None
                ),
                transfer_in=quantize_output(account.transfer_in),
                transfer_out=quantize_output(account.transfer_out),
                transaction_count=account.transaction_count,
                cash_balance_reporting=(
                    quantize_output(cash_reporting) if cash_reporting is not None else None
                ),
                warnings=account_warnings,
                warning_details=account_warning_details,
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

    reporting_totals: dict[str, Decimal | None] = {}
    if reporting is not None:

        def _sum_state_attribute(attribute: str) -> Decimal | None:
            total = ZERO
            for state in all_states:
                value = getattr(state, attribute)
                if value is None:
                    return None
                total += value
            return total

        total_positions_reporting: Decimal | None = ZERO
        for position in positions:
            if position.market_value_reporting is None:
                total_positions_reporting = None
                break
            total_positions_reporting += position.market_value_reporting
        total_cash_reporting: Decimal | None = ZERO
        for account_view in account_views:
            if account_view.cash_balance_reporting is None:
                total_cash_reporting = None
                break
            total_cash_reporting += account_view.cash_balance_reporting
        total_value_reporting = (
            total_positions_reporting + total_cash_reporting
            if total_positions_reporting is not None and total_cash_reporting is not None
            else None
        )
        total_cost_reporting = _sum_optional("cost_basis_reporting")
        unrealized_reporting = _sum_optional("unrealized_pnl_reporting")
        price_effect_reporting_total = _sum_optional("price_effect_reporting")
        fx_effect_reporting_total = _sum_optional("fx_effect_reporting")
        return_pct_reporting_total = (
            unrealized_reporting / total_cost_reporting * Decimal("100")
            if unrealized_reporting is not None
            and total_cost_reporting is not None
            and total_cost_reporting > ZERO
            else None
        )
        realized_pnl_raw = _sum_state_attribute("realized_pnl_reporting")
        realized_price_raw = _sum_state_attribute("realized_price_effect_reporting")
        if realized_pnl_raw is not None and realized_price_raw is not None:
            realized_pnl_q = quantize_output(realized_pnl_raw)
            realized_price_q = quantize_output(realized_price_raw)
            realized_fx_q = realized_pnl_q - realized_price_q
        else:
            realized_pnl_q = None
            realized_price_q = None
            realized_fx_q = None
        reporting_totals = {
            "total_positions": total_positions_reporting,
            "total_cash": total_cash_reporting,
            "total_value": total_value_reporting,
            "total_cost": total_cost_reporting,
            "unrealized": unrealized_reporting,
            "price_effect": price_effect_reporting_total,
            "fx_effect": fx_effect_reporting_total,
            "return_pct": return_pct_reporting_total,
            "realized_pnl": realized_pnl_q,
            "realized_price": realized_price_q,
            "realized_fx": realized_fx_q,
        }

    dividend_income_display: Decimal | None = ZERO
    reward_income_display: Decimal | None = ZERO
    reward_income_reporting: Decimal | None = ZERO if reporting is not None else None
    fees_display: Decimal | None = ZERO
    for account_state in ledger.accounts.values():
        rate = fx.rate(account_state.currency, display)
        dividends_converted, dividends_failed = _convert_nonzero(account_state.dividends_net, rate)
        reward_converted, reward_failed = _convert_nonzero(account_state.reward_income, rate)
        fees_converted, fees_failed = _convert_nonzero(account_state.fees_total, rate)
        if dividends_failed:
            dividend_income_display = None
            global_warnings.add("missing_fx")
        elif dividend_income_display is not None and dividends_converted is not None:
            dividend_income_display += dividends_converted
        if reward_failed:
            reward_income_display = None
            global_warnings.add("missing_fx")
        elif reward_income_display is not None and reward_converted is not None:
            reward_income_display += reward_converted
        if reporting is not None:
            if account_state.reward_income_reporting is None:
                reward_income_reporting = None
                global_warnings.update(("missing_fx", "missing_historical_fx"))
            elif reward_income_reporting is not None:
                reward_income_reporting += account_state.reward_income_reporting
        if fees_failed:
            fees_display = None
            global_warnings.add("missing_fx")
        elif fees_display is not None and fees_converted is not None:
            fees_display += fees_converted

    missing_price_count = sum(1 for position in positions if position.current_price is None)
    missing_fx_count = sum(1 for position in positions if "missing_fx" in position.warnings) + sum(
        1 for account_view in account_views if "missing_fx" in account_view.warnings
    )
    missing_historical_fx_count = sum(
        1 for position in positions if "missing_historical_fx" in position.warnings
    )
    missing_current_fx_count = sum(
        1 for position in positions if "missing_current_fx" in position.warnings
    ) + sum(1 for account_view in account_views if "missing_current_fx" in account_view.warnings)
    stale_price_count = sum(1 for position in positions if "stale_price" in position.warnings)

    detail_map: dict[tuple[str, str, str, str, str, str], WarningDetail] = {}
    for position in positions:
        for detail in position.warning_details:
            key = (
                detail.code,
                detail.base_currency or "",
                detail.quote_currency or "",
                detail.required_date.isoformat() if detail.required_date else "",
                detail.observed_date.isoformat() if detail.observed_date else "",
                detail.context or "",
            )
            detail_map[key] = detail
    for account_view in account_views:
        for detail in account_view.warning_details:
            key = (
                detail.code,
                detail.base_currency or "",
                detail.quote_currency or "",
                detail.required_date.isoformat() if detail.required_date else "",
                detail.observed_date.isoformat() if detail.observed_date else "",
                detail.context or "",
            )
            detail_map[key] = detail
    summary_warning_details = [detail_map[key] for key in sorted(detail_map)]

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
        reward_income=_q_opt(reward_income_display),
        reward_income_reporting=_q_opt(reward_income_reporting),
        fees=_q_opt(fees_display),
        position_count=len(positions),
        account_count=len(account_views),
        missing_price_count=missing_price_count,
        missing_fx_count=missing_fx_count,
        warnings=sorted(global_warnings),
        reporting_currency=reporting,
        total_value_reporting=_q_opt(reporting_totals.get("total_value")),
        total_positions_value_reporting=_q_opt(reporting_totals.get("total_positions")),
        total_cash_value_reporting=_q_opt(reporting_totals.get("total_cash")),
        total_cost_basis_reporting=_q_opt(reporting_totals.get("total_cost")),
        unrealized_pnl_reporting=_q_opt(reporting_totals.get("unrealized")),
        unrealized_price_effect_reporting=_q_opt(reporting_totals.get("price_effect")),
        unrealized_fx_effect_reporting=_q_opt(reporting_totals.get("fx_effect")),
        realized_pnl_reporting=_q_opt(reporting_totals.get("realized_pnl")),
        realized_price_effect_reporting=_q_opt(reporting_totals.get("realized_price")),
        realized_fx_effect_reporting=_q_opt(reporting_totals.get("realized_fx")),
        return_pct_reporting=_q_opt(reporting_totals.get("return_pct")),
        missing_historical_fx_count=missing_historical_fx_count,
        missing_current_fx_count=missing_current_fx_count,
        stale_price_count=stale_price_count,
        stale_fx_pair_count=len(stale_pairs),
        warning_details=summary_warning_details,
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
        reporting_currency=reporting,
    )
