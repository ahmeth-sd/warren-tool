import type { InstrumentSummary } from "../api/instruments";
import type {
  AccountRecord,
  FxRate,
  ManualAssetRecord,
  ManualAssetValuation,
  PortfolioAccountView,
  PortfolioOverview,
  PortfolioPosition,
  PortfolioSummary,
  TransactionRecord,
} from "../api/portfolio";

export function makePortfolioSummary(
  overrides: Partial<PortfolioSummary> = {},
): PortfolioSummary {
  return {
    display_currency: "TRY",
    reporting_currency: "TRY",
    total_value: 109488,
    total_positions_value: 23040,
    total_cash_value: 86448,
    total_cost_basis: 18090,
    unrealized_pnl: 4950,
    unrealized_price_effect: 3744,
    unrealized_fx_effect: 1206,
    realized_pnl: 3998,
    realized_price_effect: 3596,
    realized_fx_effect: 402,
    dividend_income: 540,
    reward_income: 0,
    reward_income_reporting: 0,
    fees: 272,
    total_value_reporting: 109488,
    total_positions_value_reporting: 23040,
    total_cash_value_reporting: 86448,
    total_cost_basis_reporting: 18090,
    unrealized_pnl_reporting: 4950,
    unrealized_price_effect_reporting: 3744,
    unrealized_fx_effect_reporting: 1206,
    realized_pnl_reporting: 3998,
    realized_price_effect_reporting: 3596,
    realized_fx_effect_reporting: 402,
    return_pct_reporting: 27.363184,
    missing_historical_fx_count: 0,
    missing_current_fx_count: 0,
    stale_price_count: 0,
    stale_fx_pair_count: 0,
    used_fx_rates: [
      {
        base_currency: "USD",
        quote_currency: "TRY",
        rate: 32.5,
        as_of_date: "2026-06-03",
        source: "manual",
        fetched_at: "2026-06-03T12:00:00",
        age_days: 0,
        stale: false,
      },
    ],
    cash_balances: [
      {
        currency: "TRY",
        cash_balance: 86448,
        cash_balance_reporting: 86448,
      },
    ],
    position_count: 2,
    account_count: 1,
    missing_price_count: 0,
    missing_fx_count: 0,
    valued_positions_value_reporting: 23040,
    partial_total_value_reporting: 109488,
    unvalued_position_count: 0,
    total_value_complete: true,
    pending_import_source_rows: 0,
    pending_import_position_count: 0,
    warnings: [],
    warning_details: [],
    ...overrides,
  };
}

export function makeAccountView(
  overrides: Partial<PortfolioAccountView> = {},
): PortfolioAccountView {
  return {
    account_id: 1,
    name: "Ana Hesap",
    broker: "Demo Broker",
    account_type: "broker",
    currency: "TRY",
    is_active: true,
    note: null,
    cash_balance: 86448,
    cash_balance_display: 86448,
    cash_balance_reporting: 86448,
    fx_rate_to_display: 1,
    deposits: 100000,
    withdrawals: 0,
    fees_total: 272,
    dividends_net: 540,
    reward_income: 0,
    reward_income_display: 0,
    reward_income_reporting: 0,
    transfer_in: 0,
    transfer_out: 0,
    transaction_count: 2,
    warnings: [],
    warning_details: [],
    ...overrides,
  };
}

export function makePosition(overrides: Partial<PortfolioPosition> = {}): PortfolioPosition {
  return {
    asset_kind: "instrument",
    instrument_id: 1,
    manual_asset_id: null,
    symbol: "AAPL",
    name: "Apple Inc.",
    detail: null,
    currency: "USD",
    quantity: 10,
    pending_quantity: 0,
    pending_source_row_count: 0,
    quantity_status: "complete",
    total_bought_quantity: 10,
    avg_cost: 180,
    cost_basis: 1800,
    market_value: 2050,
    unrealized_pnl: 250,
    realized_pnl: 120,
    dividends: 30,
    reward_income: 0,
    fees: 12,
    current_price: 205,
    price_date: "2026-06-03",
    price_source: "yfinance",
    market_value_display: 2050,
    cost_basis_display: 1800,
    unrealized_pnl_display: 250,
    price_effect_display: 180,
    fx_effect_display: 70,
    realized_pnl_display: 120,
    dividends_display: 30,
    reward_income_display: 0,
    fees_display: 12,
    market_value_reporting: 2050,
    cost_basis_reporting: 1800,
    unrealized_pnl_reporting: 250,
    price_effect_reporting: 180,
    fx_effect_reporting: 70,
    reward_income_reporting: 0,
    return_pct_reporting: 13.888889,
    warnings: [],
    warning_details: [],
    ...overrides,
  };
}

export function makeOverview(
  overrides: Partial<Omit<PortfolioOverview, "summary">> & {
    summary?: Partial<PortfolioSummary>;
  } = {},
): PortfolioOverview {
  const accounts = overrides.accounts ?? [makeAccountView()];
  const positions = overrides.positions ?? [makePosition()];
  const summary = makePortfolioSummary({
    account_count: accounts.length,
    position_count: positions.length,
    ...(overrides.summary ?? {}),
  });
  return {
    display_currency: "TRY",
    reporting_currency: "TRY",
    generated_at: "2026-06-04T14:00:00",
    accounts,
    positions,
    allocation_by_asset:
      overrides.allocation_by_asset ?? [
        {
          kind: "position",
          label: "AAPL",
          symbol: "AAPL",
          currency: "USD",
          value: 2050,
          percentage: 1.87,
        },
        {
          kind: "cash",
          label: "Ana Hesap Nakit",
          symbol: null,
          currency: "TRY",
          value: 86448,
          percentage: 78.96,
        },
      ],
    allocation_by_currency:
      overrides.allocation_by_currency ?? [
        {
          kind: "currency",
          label: "TRY",
          symbol: null,
          currency: "TRY",
          value: 86448,
          percentage: 78.96,
        },
        {
          kind: "currency",
          label: "USD",
          symbol: null,
          currency: "USD",
          value: 23040,
          percentage: 21.04,
        },
      ],
    fx_rates: overrides.fx_rates ?? [makeFxRate()],
    ...overrides,
    summary,
  };
}

export function makeAccountRecord(overrides: Partial<AccountRecord> = {}): AccountRecord {
  return {
    id: 1,
    name: "Ana Hesap",
    broker: "Demo Broker",
    currency: "TRY",
    account_type: "broker",
    note: null,
    is_active: true,
    created_at: "2026-06-01T09:00:00",
    updated_at: "2026-06-01T09:00:00",
    ...overrides,
  };
}

export function makeTransaction(overrides: Partial<TransactionRecord> = {}): TransactionRecord {
  return {
    id: 1,
    account_id: 1,
    account_name: "Ana Hesap",
    account_currency: "TRY",
    transaction_type: "BUY",
    executed_at: "2026-06-01T10:00:00",
    quantity: 10,
    unit_price: 180,
    fee: 12,
    currency: "USD",
    fx_rate: 32.5,
    instrument_id: 1,
    manual_asset_id: null,
    asset_kind: "instrument",
    symbol: "AAPL",
    asset_name: "Apple Inc.",
    transfer_account_id: null,
    transfer_account_name: null,
    secondary_instrument_id: null,
    secondary_manual_asset_id: null,
    secondary_quantity: null,
    fee_instrument_id: null,
    fee_manual_asset_id: null,
    fee_quantity: null,
    total_value: null,
    valuation_method: null,
    settlement_conversion_method: null,
    fee_audits: [],
    transfer_group_id: null,
    note: "İlk alış",
    created_at: "2026-06-01T10:00:00",
    updated_at: "2026-06-01T10:00:00",
    ...overrides,
  };
}

export function makeManualAsset(overrides: Partial<ManualAssetRecord> = {}): ManualAssetRecord {
  return {
    id: 1,
    symbol: "ALTIN",
    name: "Cumhuriyet Altını",
    asset_type: "gold",
    currency: "TRY",
    unit: "adet",
    note: null,
    is_active: true,
    created_at: "2026-06-01T09:00:00",
    updated_at: "2026-06-01T09:00:00",
    latest_valuation: makeValuation(),
    ...overrides,
  };
}

export function makeValuation(
  overrides: Partial<ManualAssetValuation> = {},
): ManualAssetValuation {
  return {
    id: 1,
    manual_asset_id: 1,
    valuation_date: "2026-06-03",
    unit_price: 42000,
    source: "manual",
    note: null,
    created_at: "2026-06-03T12:00:00",
    ...overrides,
  };
}

export function makeFxRate(overrides: Partial<FxRate> = {}): FxRate {
  return {
    base_currency: "USD",
    quote_currency: "TRY",
    rate: 32.5,
    as_of_date: "2026-06-03",
    source: "manual",
    fetched_at: "2026-06-03T12:00:00",
    ...overrides,
  };
}

export function makeInstrumentSummary(
  overrides: Partial<InstrumentSummary> = {},
): InstrumentSummary {
  return {
    id: 1,
    symbol: "AAPL",
    exchange: "NASDAQ",
    currency: "USD",
    asset_type: "equity",
    name: "Apple Inc.",
    timezone: "America/New_York",
    is_active: true,
    provider_mappings: [],
    ...overrides,
  };
}
