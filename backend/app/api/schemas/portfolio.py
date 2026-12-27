"""Pydantic schemas for the M8 portfolio ledger API."""

from __future__ import annotations

from datetime import date, datetime
from datetime import date as DateType
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer


def _decimal_to_float(value: Decimal) -> float:
    return float(value)


# Response decimals are computed and persisted exactly as Decimal; only the
# JSON transport rounds them to a display-safe float.
DecimalJSON = Annotated[
    Decimal, PlainSerializer(_decimal_to_float, return_type=float, when_used="json")
]

PositiveDecimal = Annotated[Decimal, Field(gt=0)]
NonNegativeDecimal = Annotated[Decimal, Field(ge=0)]


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------


class AccountCreate(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    currency: Annotated[str, Field(min_length=3, max_length=3)]
    broker: Annotated[str | None, Field(max_length=120)] = None
    account_type: Annotated[str, Field(max_length=20)] = "manual"
    note: str | None = None


class AccountUpdate(BaseModel):
    name: Annotated[str | None, Field(min_length=1, max_length=120)] = None
    broker: Annotated[str | None, Field(max_length=120)] = None
    currency: Annotated[str | None, Field(min_length=3, max_length=3)] = None
    account_type: Annotated[str | None, Field(max_length=20)] = None
    note: str | None = None
    is_active: bool | None = None


class AccountRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    broker: str | None
    currency: str
    account_type: str
    note: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# Transactions
# ---------------------------------------------------------------------------


class TransactionCreate(BaseModel):
    account_id: Annotated[int, Field(ge=1)]
    transaction_type: Annotated[str, Field(min_length=1, max_length=20)]
    executed_at: datetime
    quantity: PositiveDecimal
    unit_price: NonNegativeDecimal = Decimal("1")
    fee: NonNegativeDecimal = Decimal("0")
    currency: Annotated[str, Field(min_length=3, max_length=3)]
    fx_rate: PositiveDecimal | None = None
    instrument_id: Annotated[int | None, Field(ge=1)] = None
    manual_asset_id: Annotated[int | None, Field(ge=1)] = None
    transfer_account_id: Annotated[int | None, Field(ge=1)] = None
    secondary_instrument_id: Annotated[int | None, Field(ge=1)] = None
    secondary_manual_asset_id: Annotated[int | None, Field(ge=1)] = None
    secondary_quantity: PositiveDecimal | None = None
    fee_instrument_id: Annotated[int | None, Field(ge=1)] = None
    fee_manual_asset_id: Annotated[int | None, Field(ge=1)] = None
    fee_quantity: PositiveDecimal | None = None
    total_value: NonNegativeDecimal | None = None
    valuation_method: Annotated[str | None, Field(max_length=20)] = None
    settlement_conversion_method: Annotated[str | None, Field(max_length=32)] = None
    transfer_group_id: Annotated[str | None, Field(min_length=1, max_length=64)] = None
    note: str | None = None


class AssetTransferCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_account_id: Annotated[int, Field(ge=1)]
    destination_account_id: Annotated[int, Field(ge=1)]
    out_instrument_id: Annotated[int | None, Field(ge=1)] = None
    out_manual_asset_id: Annotated[int | None, Field(ge=1)] = None
    out_quantity: PositiveDecimal
    in_instrument_id: Annotated[int | None, Field(ge=1)] = None
    in_manual_asset_id: Annotated[int | None, Field(ge=1)] = None
    in_quantity: PositiveDecimal
    out_executed_at: datetime
    in_executed_at: datetime
    currency: Annotated[str, Field(min_length=3, max_length=3)]
    fx_rate: PositiveDecimal | None = None
    transfer_group_id: Annotated[str, Field(min_length=1, max_length=64)]
    note: str | None = None


class ExternalTransferCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: Annotated[int, Field(ge=1)]
    direction: Literal["in", "out"]
    instrument_id: Annotated[int | None, Field(ge=1)] = None
    manual_asset_id: Annotated[int | None, Field(ge=1)] = None
    quantity: PositiveDecimal
    executed_at: datetime
    currency: Annotated[str, Field(min_length=3, max_length=3)]
    fx_rate: PositiveDecimal | None = None
    total_value: NonNegativeDecimal | None = None
    valuation_method: Annotated[str | None, Field(max_length=20)] = None
    note: str | None = None


class TokenMigrationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: Annotated[int, Field(ge=1)]
    out_instrument_id: Annotated[int | None, Field(ge=1)] = None
    out_manual_asset_id: Annotated[int | None, Field(ge=1)] = None
    out_quantity: PositiveDecimal
    in_instrument_id: Annotated[int | None, Field(ge=1)] = None
    in_manual_asset_id: Annotated[int | None, Field(ge=1)] = None
    in_quantity: PositiveDecimal
    out_executed_at: datetime
    in_executed_at: datetime
    currency: Annotated[str, Field(min_length=3, max_length=3)]
    fx_rate: PositiveDecimal | None = None
    transfer_group_id: Annotated[str, Field(min_length=1, max_length=64)]
    note: str | None = None


class TransactionRead(BaseModel):
    id: int
    account_id: int
    account_name: str
    account_currency: str
    transaction_type: str
    executed_at: datetime
    quantity: DecimalJSON
    unit_price: DecimalJSON
    fee: DecimalJSON
    currency: str
    fx_rate: DecimalJSON
    instrument_id: int | None
    manual_asset_id: int | None
    asset_kind: str | None
    symbol: str | None
    asset_name: str | None
    transfer_account_id: int | None
    transfer_account_name: str | None
    secondary_instrument_id: int | None = None
    secondary_manual_asset_id: int | None = None
    secondary_quantity: DecimalJSON | None = None
    fee_instrument_id: int | None = None
    fee_manual_asset_id: int | None = None
    fee_quantity: DecimalJSON | None = None
    total_value: DecimalJSON | None = None
    valuation_method: str | None = None
    settlement_conversion_method: str | None = None
    fee_audits: list[dict[str, Any]] = Field(default_factory=list)
    transfer_group_id: str | None = None
    note: str | None
    created_at: datetime
    updated_at: datetime


class AssetTransferRead(BaseModel):
    out_transaction: TransactionRead
    in_transaction: TransactionRead


# ---------------------------------------------------------------------------
# Manual assets and valuations
# ---------------------------------------------------------------------------


class ManualAssetCreate(BaseModel):
    symbol: Annotated[str, Field(min_length=1, max_length=32)]
    name: Annotated[str, Field(min_length=1, max_length=255)]
    asset_type: Annotated[str, Field(max_length=20)] = "other"
    currency: Annotated[str, Field(min_length=3, max_length=3)]
    unit: Annotated[str, Field(max_length=32)] = "adet"
    note: str | None = None


class ManualAssetUpdate(BaseModel):
    symbol: Annotated[str | None, Field(min_length=1, max_length=32)] = None
    name: Annotated[str | None, Field(min_length=1, max_length=255)] = None
    asset_type: Annotated[str | None, Field(max_length=20)] = None
    currency: Annotated[str | None, Field(min_length=3, max_length=3)] = None
    unit: Annotated[str | None, Field(max_length=32)] = None
    note: str | None = None
    is_active: bool | None = None


class ManualAssetValuationCreate(BaseModel):
    valuation_date: date
    unit_price: PositiveDecimal
    note: str | None = None


class ManualAssetValuationRead(BaseModel):
    id: int
    manual_asset_id: int
    valuation_date: date
    unit_price: DecimalJSON
    source: str
    note: str | None
    created_at: datetime


class ManualAssetRead(BaseModel):
    id: int
    symbol: str
    name: str
    asset_type: str
    currency: str
    unit: str
    note: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
    latest_valuation: ManualAssetValuationRead | None = None


# ---------------------------------------------------------------------------
# FX rates
# ---------------------------------------------------------------------------


class FxRateManualCreate(BaseModel):
    base_currency: Annotated[str, Field(min_length=3, max_length=3)]
    quote_currency: Annotated[str, Field(min_length=3, max_length=3)]
    rate: PositiveDecimal
    as_of_date: date | None = None
    note: str | None = None


class FxRateRead(BaseModel):
    base_currency: str
    quote_currency: str
    rate: DecimalJSON
    as_of_date: date
    source: str
    fetched_at: datetime


class FxRateUpsertResponse(BaseModel):
    created: bool
    rate: FxRateRead


class FxRefreshItemRead(BaseModel):
    base_currency: str
    quote_currency: str
    provider_symbol: str
    success: bool
    rate: DecimalJSON | None = None
    as_of_date: date | None = None
    source: str | None = None
    error: str | None = None


class FxRefreshResponse(BaseModel):
    results: list[FxRefreshItemRead]


# ---------------------------------------------------------------------------
# Portfolio overview
# ---------------------------------------------------------------------------


class CashBalanceRead(BaseModel):
    currency: str
    cash_balance: DecimalJSON
    cash_balance_reporting: DecimalJSON | None


class WarningDetailRead(BaseModel):
    code: str
    base_currency: str | None = None
    quote_currency: str | None = None
    required_date: date | None = None
    observed_date: date | None = None
    context: str | None = None


class UsedFxRateRead(BaseModel):
    base_currency: str
    quote_currency: str
    rate: DecimalJSON
    as_of_date: date
    source: str
    fetched_at: datetime
    age_days: int
    stale: bool


class PortfolioSummaryRead(BaseModel):
    display_currency: str
    reporting_currency: str | None = None
    total_value: DecimalJSON | None
    total_positions_value: DecimalJSON | None
    total_cash_value: DecimalJSON | None
    total_cost_basis: DecimalJSON | None
    unrealized_pnl: DecimalJSON | None
    unrealized_price_effect: DecimalJSON | None
    unrealized_fx_effect: DecimalJSON | None
    realized_pnl: DecimalJSON | None
    realized_price_effect: DecimalJSON | None
    realized_fx_effect: DecimalJSON | None
    dividend_income: DecimalJSON | None
    reward_income: DecimalJSON | None = None
    reward_income_reporting: DecimalJSON | None = None
    fees: DecimalJSON | None
    total_value_reporting: DecimalJSON | None = None
    total_positions_value_reporting: DecimalJSON | None = None
    total_cash_value_reporting: DecimalJSON | None = None
    total_cost_basis_reporting: DecimalJSON | None = None
    unrealized_pnl_reporting: DecimalJSON | None = None
    unrealized_price_effect_reporting: DecimalJSON | None = None
    unrealized_fx_effect_reporting: DecimalJSON | None = None
    realized_pnl_reporting: DecimalJSON | None = None
    realized_price_effect_reporting: DecimalJSON | None = None
    realized_fx_effect_reporting: DecimalJSON | None = None
    return_pct_reporting: DecimalJSON | None = None
    missing_historical_fx_count: int = 0
    missing_current_fx_count: int = 0
    stale_price_count: int = 0
    stale_fx_pair_count: int = 0
    used_fx_rates: list[UsedFxRateRead] = Field(default_factory=list)
    cash_balances: list[CashBalanceRead] = Field(default_factory=list)
    position_count: int
    account_count: int
    missing_price_count: int
    missing_fx_count: int
    valued_positions_value_reporting: DecimalJSON | None = None
    partial_total_value_reporting: DecimalJSON | None = None
    unvalued_position_count: int = 0
    total_value_complete: bool = True
    pending_import_source_rows: int = 0
    pending_import_position_count: int = 0
    warnings: list[str] = Field(default_factory=list)
    warning_details: list[WarningDetailRead] = Field(default_factory=list)


class PortfolioAccountRead(BaseModel):
    account_id: int
    name: str
    broker: str | None
    account_type: str
    currency: str
    is_active: bool
    note: str | None
    cash_balance: DecimalJSON
    cash_balance_display: DecimalJSON | None
    cash_balance_reporting: DecimalJSON | None = None
    fx_rate_to_display: DecimalJSON | None
    deposits: DecimalJSON
    withdrawals: DecimalJSON
    fees_total: DecimalJSON
    dividends_net: DecimalJSON
    reward_income: DecimalJSON
    reward_income_display: DecimalJSON | None
    reward_income_reporting: DecimalJSON | None = None
    transfer_in: DecimalJSON
    transfer_out: DecimalJSON
    transaction_count: int
    warnings: list[str] = Field(default_factory=list)
    warning_details: list[WarningDetailRead] = Field(default_factory=list)


class PortfolioPositionRead(BaseModel):
    asset_kind: str
    instrument_id: int | None
    manual_asset_id: int | None
    symbol: str
    name: str
    detail: str | None
    currency: str
    quantity: DecimalJSON
    pending_quantity: DecimalJSON | None = None
    pending_source_row_count: int = 0
    quantity_status: str = "complete"
    total_bought_quantity: DecimalJSON
    avg_cost: DecimalJSON | None
    cost_basis: DecimalJSON | None
    market_value: DecimalJSON | None
    unrealized_pnl: DecimalJSON | None
    realized_pnl: DecimalJSON | None
    dividends: DecimalJSON
    reward_income: DecimalJSON
    fees: DecimalJSON
    current_price: DecimalJSON | None
    price_date: date | None
    price_source: str | None
    market_value_display: DecimalJSON | None
    cost_basis_display: DecimalJSON | None
    unrealized_pnl_display: DecimalJSON | None
    price_effect_display: DecimalJSON | None
    fx_effect_display: DecimalJSON | None
    realized_pnl_display: DecimalJSON | None
    dividends_display: DecimalJSON | None
    reward_income_display: DecimalJSON | None
    fees_display: DecimalJSON | None
    market_value_reporting: DecimalJSON | None = None
    cost_basis_reporting: DecimalJSON | None = None
    unrealized_pnl_reporting: DecimalJSON | None = None
    price_effect_reporting: DecimalJSON | None = None
    fx_effect_reporting: DecimalJSON | None = None
    reward_income_reporting: DecimalJSON | None = None
    return_pct_reporting: DecimalJSON | None = None
    warnings: list[str] = Field(default_factory=list)
    warning_details: list[WarningDetailRead] = Field(default_factory=list)


class AllocationEntryRead(BaseModel):
    kind: str
    label: str
    symbol: str | None
    currency: str | None
    value: DecimalJSON
    percentage: DecimalJSON | None


class PortfolioOverviewResponse(BaseModel):
    display_currency: str
    reporting_currency: str | None = None
    generated_at: datetime
    summary: PortfolioSummaryRead
    accounts: list[PortfolioAccountRead]
    positions: list[PortfolioPositionRead]
    allocation_by_asset: list[AllocationEntryRead]
    allocation_by_currency: list[AllocationEntryRead]
    fx_rates: list[FxRateRead]


# ---------------------------------------------------------------------------
# Broker import (M8.1)
# ---------------------------------------------------------------------------


class ImportRowRead(BaseModel):
    index: int
    section: str
    status: str
    transaction_type: str | None
    executed_at: datetime | None
    symbol: str | None
    description: str | None
    quantity: DecimalJSON | None
    unit_price: DecimalJSON | None
    fee: DecimalJSON
    currency: str | None
    fx_rate_file: DecimalJSON | None
    cash_amount: DecimalJSON | None
    ibkr_realized_pl: DecimalJSON | None
    instrument_id: int | None
    instrument_symbol: str | None
    transfer_source_currency: str | None = None
    transfer_dest_currency: str | None = None
    fee_currency: str | None = None
    duplicate_possible: bool
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    raw: dict[str, str] = Field(default_factory=dict)
    # Binance Stage 1 read-only preview fields (additive; absent for IBKR rows).
    source_row_number: int | None = None
    account: str | None = None
    operation: str | None = None
    coin: str | None = None
    change: str | None = None
    classification: str | None = None
    ledger_effect: str | None = None
    event_group_id: str | None = None
    requires_user_decision: bool = False
    decision_codes: list[str] = Field(default_factory=list)
    remark_safe: str | None = None
    identity_strength: str | None = None
    duplicate_kind: str | None = None
    reward_category: str | None = None
    overlap_status: str | None = None


class BinanceOperationCountRead(BaseModel):
    operation: str
    count: int
    classification: list[str]
    status_counts: dict[str, int]
    decision_required_count: int
    coin_count: int


class BinanceCoinReconciliationRead(BaseModel):
    coin: str
    row_count: int
    positive_rows: int
    negative_rows: int
    raw_net_quantity: str
    raw_net_direction: str
    ledger_net_quantity: str
    ledger_net_direction: str
    opening_balance_required: bool
    minimum_opening_quantity: str
    raw_minimum_opening_quantity: str
    raw_opening_balance_required: bool
    ledger_opening_balance_required: bool
    first_negative_at: datetime | None
    first_raw_negative_at: datetime | None
    note: str
    pending_row_count: int = 0
    pending_net_quantity: str = "0"


class BinanceLegRead(BaseModel):
    direction: str
    role: str
    coin: str
    quantity: str


class BinancePairingRead(BaseModel):
    method: str
    ambiguous: bool


class BinanceEventRead(BaseModel):
    event_group_id: str
    kind: str
    status: str
    executed_at: str | None = None
    executed_at_end: str | None = None
    account: str | None = None
    source_rows: list[int]
    legs: list[BinanceLegRead]
    pairing: BinancePairingRead | None = None
    decision_codes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    base_coin: str | None = None
    base_quantity: str | None = None
    settlement_coin: str | None = None
    settlement_quantity: str | None = None
    fee_coin: str | None = None
    fee_quantity: str | None = None
    implied_settlement_per_base: str | None = None
    fee_ratio_to_base: str | None = None
    related_reward_rows: list[int] = Field(default_factory=list)
    remark_safe: str | None = None
    valuation_note: str | None = None
    identity_strength: str | None = None
    overlap_status: str | None = None
    valuation_status: str | None = None
    valuation_required: bool | None = None
    valuation_optional: bool | None = None
    total_value: str | None = None
    valuation_method: str | None = None
    verified_price: str | None = None
    verified_price_available: bool | None = None
    source_coin: str | None = None
    source_quantity: str | None = None
    bnb_quantity: str | None = None
    source_row_index: int | None = None
    bnb_row_index: int | None = None
    reward_category: str | None = None
    reward_coin: str | None = None
    reward_quantity: str | None = None
    operation: str | None = None
    row_index: int | None = None
    coin: str | None = None
    quantity: str | None = None
    direction: str | None = None
    out_coin: str | None = None
    out_quantity: str | None = None
    in_coin: str | None = None
    in_quantity: str | None = None
    out_row_index: int | None = None
    in_row_index: int | None = None
    pending_status: str | None = None
    pending_kind: str | None = None
    candidate_key: str | None = None
    principal_quantity: str | None = None
    settlement_quantity: str | None = None
    yield_quantity: str | None = None
    raw_signed_net: str | None = None
    overlap_matched_rows: list[int] = Field(default_factory=list)
    auto_action: str | None = None
    auto_reason: str | None = None
    auto_total_value: str | None = None
    auto_valuation_method: str | None = None
    external_transfer_source: str | None = None


class BinanceDecisionItemRead(BaseModel):
    decision_code: str
    kind: str
    event_group_id: str | None
    source_rows: list[int]
    coins: list[str]
    executed_at: str | None
    message: str


class BinancePairingNoteRead(BaseModel):
    event_group_id: str
    kind: str
    method: str
    ambiguous: bool
    source_rows: list[int]
    note: str


class BinancePreviewRead(BaseModel):
    broker: str
    format_type: str
    encoding: str
    delimiter: str
    header: list[str]
    source_timezone_hint: str
    timezone_applied: bool
    timezone_confirmation_required: bool
    timezone_note: str
    stage1_read_only: bool
    commit_enabled: bool
    plan_version: str | None = None
    plan_hash: str | None = None
    account_currency: str | None = None
    commit_blocked_reasons: list[str] = Field(default_factory=list)
    overlap: dict[str, Any] = Field(default_factory=dict)
    pending_summary: dict[str, Any] = Field(default_factory=dict)
    pending_items: list[dict[str, Any]] = Field(default_factory=list)
    auto_pending_summary: dict[str, Any] = Field(default_factory=dict)
    opening_balances: list[dict[str, Any]] = Field(default_factory=list)
    reward_summary: dict[str, Any] = Field(default_factory=dict)
    reward_valuation_groups: list[dict[str, Any]] = Field(default_factory=list)
    valuation_requirements: list[dict[str, Any]] = Field(default_factory=list)
    summary: dict[str, Any]
    classification_counts: dict[str, int]
    status_counts: dict[str, int]
    operation_counts: list[BinanceOperationCountRead]
    coin_reconciliation: list[BinanceCoinReconciliationRead]
    events: list[BinanceEventRead]
    decision_items: list[BinanceDecisionItemRead]
    pairing_notes: list[BinancePairingNoteRead]
    duplicate_policy: list[str]


class ImportEstimatedPosition(BaseModel):
    symbol: str
    quantity: DecimalJSON
    avg_cost: DecimalJSON
    cost_basis: DecimalJSON


class ImportPreviewResponse(BaseModel):
    broker: str
    format_type: str
    base_currency: str | None
    file_hash: str
    file_name: str
    file_size: int
    plan_hash: str | None = None
    commit_blocked_reasons: list[str] = Field(default_factory=list)
    summary: dict[str, int]
    currencies: list[str]
    rows: list[ImportRowRead]
    estimated_positions: list[ImportEstimatedPosition]
    estimated_cash_by_currency: dict[str, DecimalJSON]
    cash_ending_by_currency: dict[str, DecimalJSON] = Field(default_factory=dict)
    instrument_info: list[dict] = Field(default_factory=list)
    open_positions: list[dict]
    reconciliation_warnings: list[str] = Field(default_factory=list)
    file_warnings: list[str] = Field(default_factory=list)
    binance: BinancePreviewRead | None = None


class ImportRowDecision(BaseModel):
    index: int
    include: bool = True
    quantity: PositiveDecimal | None = None
    unit_price: PositiveDecimal | None = None
    fee: NonNegativeDecimal | None = None
    fx_rate: PositiveDecimal | None = None
    instrument_id: Annotated[int | None, Field(ge=1)] = None
    transaction_type: Annotated[str | None, Field(max_length=20)] = None


class BinanceSwapPairDecision(BaseModel):
    out_index: int
    in_index: int
    usd_value: NonNegativeDecimal


class BinanceEventDecision(BaseModel):
    event_group_id: Annotated[str, Field(min_length=1, max_length=64)]
    decision_code: Annotated[str, Field(min_length=1, max_length=64)]
    action: Annotated[str, Field(min_length=1, max_length=32)]
    valuation: NonNegativeDecimal | None = None
    valuation_method: Annotated[str | None, Field(max_length=20)] = None
    pairs: list[BinanceSwapPairDecision] = Field(default_factory=list)


class BinanceValuationInput(BaseModel):
    source_index: Annotated[int | None, Field(ge=0)] = None
    event_group_id: Annotated[str | None, Field(max_length=64)] = None
    coin: Annotated[str | None, Field(max_length=32)] = None
    date: DateType | None = None
    price: NonNegativeDecimal | None = None
    total_value: NonNegativeDecimal | None = None
    valuation_method: Annotated[str | None, Field(max_length=20)] = None


class ImportCommitPayload(BaseModel):
    file_hash: Annotated[str, Field(min_length=64, max_length=64)]
    account_by_currency: dict[str, int]
    rows: list[ImportRowDecision] = Field(default_factory=list)
    allow_duplicate_indexes: list[int] = Field(default_factory=list)
    plan_hash: Annotated[str | None, Field(min_length=1, max_length=64)] = None
    event_decisions: list[BinanceEventDecision] = Field(default_factory=list)
    valuations: list[BinanceValuationInput] = Field(default_factory=list)


class ImportCommitResponse(BaseModel):
    file_hash: str
    created_count: int
    created_ids: list[int]
    by_type: dict[str, int]
    overview: PortfolioOverviewResponse
    plan_hash: str | None = None
    batch_id: int | None = None
    batch_status: str | None = None
    imported_source_rows: int | None = None
    already_imported_count: int | None = None
    skipped_rows: int | None = None
    pending_count: int | None = None
    pending_source_rows: int | None = None
    candidate_matches_count: int | None = None
    audit_row_count: int | None = None
