import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  apiDelete,
  apiGetRaw,
  apiPatchRaw,
  apiPostRaw,
  apiPutRaw,
} from "./client";
import { buildApiUrl } from "./config";

export const SUPPORTED_CURRENCIES = ["TRY", "USD", "EUR"] as const;
export type Currency = (typeof SUPPORTED_CURRENCIES)[number];

// Types selectable in the existing manual transaction and IBKR import flows.
export const TRANSACTION_TYPES = [
  "BUY",
  "SELL",
  "DEPOSIT",
  "WITHDRAWAL",
  "FEE",
  "DIVIDEND",
  "TRANSFER",
] as const;
export const ADVANCED_TRANSACTION_TYPES = [
  "OPENING_BALANCE",
  "SWAP",
  "REWARD",
  "ASSET_TRANSFER_IN",
  "ASSET_TRANSFER_OUT",
  "EXTERNAL_TRANSFER_IN",
  "EXTERNAL_TRANSFER_OUT",
  "TOKEN_MIGRATION_IN",
  "TOKEN_MIGRATION_OUT",
] as const;
export const ALL_TRANSACTION_TYPES = [
  ...TRANSACTION_TYPES,
  ...ADVANCED_TRANSACTION_TYPES,
] as const;
export type TransactionType = (typeof ALL_TRANSACTION_TYPES)[number];

export const MANUAL_ASSET_TYPES = ["gold", "ppf", "other"] as const;
export type ManualAssetType = (typeof MANUAL_ASSET_TYPES)[number];

export const ACCOUNT_TYPES = ["broker", "bank", "crypto", "manual", "other"] as const;
export type AccountType = (typeof ACCOUNT_TYPES)[number];

export interface CashBalance {
  currency: Currency;
  cash_balance: number;
  cash_balance_reporting: number | null;
}

export interface WarningDetail {
  code: string;
  base_currency: string | null;
  quote_currency: string | null;
  required_date: string | null;
  observed_date: string | null;
  context: string | null;
}

export interface UsedFxRate {
  base_currency: Currency;
  quote_currency: Currency;
  rate: number;
  as_of_date: string;
  source: string;
  fetched_at: string;
  age_days: number;
  stale: boolean;
}

export interface PortfolioSummary {
  display_currency: Currency;
  reporting_currency: Currency | null;
  total_value: number | null;
  total_positions_value: number | null;
  total_cash_value: number | null;
  total_cost_basis: number | null;
  unrealized_pnl: number | null;
  unrealized_price_effect: number | null;
  unrealized_fx_effect: number | null;
  realized_pnl: number | null;
  realized_price_effect: number | null;
  realized_fx_effect: number | null;
  dividend_income: number | null;
  reward_income: number | null;
  reward_income_reporting: number | null;
  fees: number | null;
  total_value_reporting: number | null;
  total_positions_value_reporting: number | null;
  total_cash_value_reporting: number | null;
  total_cost_basis_reporting: number | null;
  unrealized_pnl_reporting: number | null;
  unrealized_price_effect_reporting: number | null;
  unrealized_fx_effect_reporting: number | null;
  realized_pnl_reporting: number | null;
  realized_price_effect_reporting: number | null;
  realized_fx_effect_reporting: number | null;
  return_pct_reporting: number | null;
  missing_historical_fx_count: number;
  missing_current_fx_count: number;
  stale_price_count: number;
  stale_fx_pair_count: number;
  used_fx_rates: UsedFxRate[];
  cash_balances: CashBalance[];
  position_count: number;
  account_count: number;
  missing_price_count: number;
  missing_fx_count: number;
  valued_positions_value_reporting: number | null;
  partial_total_value_reporting: number | null;
  unvalued_position_count: number;
  total_value_complete: boolean;
  pending_import_source_rows: number;
  pending_import_position_count: number;
  warnings: string[];
  warning_details: WarningDetail[];
}

export interface PortfolioAccountView {
  account_id: number;
  name: string;
  broker: string | null;
  account_type: string;
  currency: Currency;
  is_active: boolean;
  note: string | null;
  cash_balance: number;
  cash_balance_display: number | null;
  cash_balance_reporting: number | null;
  fx_rate_to_display: number | null;
  deposits: number;
  withdrawals: number;
  fees_total: number;
  dividends_net: number;
  reward_income: number;
  reward_income_display: number | null;
  reward_income_reporting: number | null;
  transfer_in: number;
  transfer_out: number;
  transaction_count: number;
  warnings: string[];
  warning_details: WarningDetail[];
}

export interface PortfolioPosition {
  asset_kind: string;
  instrument_id: number | null;
  manual_asset_id: number | null;
  symbol: string;
  name: string;
  detail: string | null;
  currency: Currency;
  quantity: number;
  pending_quantity: number | null;
  pending_source_row_count: number;
  quantity_status: "complete" | "partial";
  total_bought_quantity: number;
  avg_cost: number | null;
  cost_basis: number | null;
  market_value: number | null;
  unrealized_pnl: number | null;
  realized_pnl: number | null;
  dividends: number;
  reward_income: number;
  fees: number;
  current_price: number | null;
  price_date: string | null;
  price_source: string | null;
  market_value_display: number | null;
  cost_basis_display: number | null;
  unrealized_pnl_display: number | null;
  price_effect_display: number | null;
  fx_effect_display: number | null;
  realized_pnl_display: number | null;
  dividends_display: number | null;
  reward_income_display: number | null;
  fees_display: number | null;
  market_value_reporting: number | null;
  cost_basis_reporting: number | null;
  unrealized_pnl_reporting: number | null;
  price_effect_reporting: number | null;
  fx_effect_reporting: number | null;
  reward_income_reporting: number | null;
  return_pct_reporting: number | null;
  warnings: string[];
  warning_details: WarningDetail[];
}

export interface AllocationEntry {
  kind: string;
  label: string;
  symbol: string | null;
  currency: string | null;
  value: number;
  percentage: number | null;
}

export interface FxRate {
  base_currency: Currency;
  quote_currency: Currency;
  rate: number;
  as_of_date: string;
  source: string;
  fetched_at: string;
}

export interface PortfolioOverview {
  display_currency: Currency;
  reporting_currency: Currency | null;
  generated_at: string;
  summary: PortfolioSummary;
  accounts: PortfolioAccountView[];
  positions: PortfolioPosition[];
  allocation_by_asset: AllocationEntry[];
  allocation_by_currency: AllocationEntry[];
  fx_rates: FxRate[];
}

export interface AccountRecord {
  id: number;
  name: string;
  broker: string | null;
  currency: Currency;
  account_type: string;
  note: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface AccountPayload {
  name: string;
  currency: Currency;
  broker?: string | null;
  account_type?: AccountType;
  note?: string | null;
  is_active?: boolean;
}

export interface TransactionRecord {
  id: number;
  account_id: number;
  account_name: string;
  account_currency: Currency;
  transaction_type: TransactionType;
  executed_at: string;
  quantity: number;
  unit_price: number;
  fee: number;
  currency: Currency;
  fx_rate: number;
  instrument_id: number | null;
  manual_asset_id: number | null;
  asset_kind: string | null;
  symbol: string | null;
  asset_name: string | null;
  transfer_account_id: number | null;
  transfer_account_name: string | null;
  secondary_instrument_id: number | null;
  secondary_manual_asset_id: number | null;
  secondary_quantity: number | null;
  fee_instrument_id: number | null;
  fee_manual_asset_id: number | null;
  fee_quantity: number | null;
  total_value: number | null;
  valuation_method: string | null;
  settlement_conversion_method: string | null;
  fee_audits: {
    instrument_id?: number;
    symbol?: string;
    quantity?: string;
    treatment?: string;
  }[];
  transfer_group_id: string | null;
  note: string | null;
  created_at: string;
  updated_at: string;
}

export interface TransactionPayload {
  account_id: number;
  transaction_type: TransactionType;
  executed_at: string;
  quantity: number;
  unit_price: number;
  fee: number;
  currency: Currency;
  fx_rate?: number | null;
  instrument_id?: number | null;
  manual_asset_id?: number | null;
  transfer_account_id?: number | null;
  secondary_instrument_id?: number | null;
  secondary_manual_asset_id?: number | null;
  secondary_quantity?: number | null;
  fee_instrument_id?: number | null;
  fee_manual_asset_id?: number | null;
  fee_quantity?: number | null;
  total_value?: number | null;
  valuation_method?: string | null;
  transfer_group_id?: string | null;
  note?: string | null;
}

export interface ManualAssetValuation {
  id: number;
  manual_asset_id: number;
  valuation_date: string;
  unit_price: number;
  source: string;
  note: string | null;
  created_at: string;
}

export interface ManualAssetRecord {
  id: number;
  symbol: string;
  name: string;
  asset_type: string;
  currency: Currency;
  unit: string;
  note: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
  latest_valuation: ManualAssetValuation | null;
}

export interface ManualAssetPayload {
  symbol: string;
  name: string;
  asset_type: ManualAssetType;
  currency: Currency;
  unit?: string;
  note?: string | null;
  is_active?: boolean;
}

export interface ManualAssetValuationPayload {
  valuation_date: string;
  unit_price: number;
  note?: string | null;
}

export interface FxRatePayload {
  base_currency: Currency;
  quote_currency: Currency;
  rate: number;
  as_of_date?: string | null;
  note?: string | null;
}

export interface FxRateUpsertResponse {
  created: boolean;
  rate: FxRate;
}

export interface FxRefreshItem {
  base_currency: Currency;
  quote_currency: Currency;
  provider_symbol: string;
  success: boolean;
  rate: number | null;
  as_of_date: string | null;
  source: string | null;
  error: string | null;
}

export interface FxRefreshResponse {
  results: FxRefreshItem[];
}

export const PORTFOLIO_QUERY_KEY = ["portfolio"] as const;

export function portfolioErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.status) {
      case 0:
        return "Backend sunucusuna bağlanılamadı. Sunucunun çalıştığından emin olun.";
      case 404:
        return error.detail ?? "Kayıt bulunamadı.";
      case 409:
        return error.detail ?? "İşlem mevcut portföy kayıtlarıyla çakışıyor.";
      case 422:
        return error.detail ?? "Girilen bilgiler doğrulanamadı.";
      case 502:
        return "Piyasa verisi sağlayıcısına ulaşılamadı veya geçerli veri döndürmedi.";
      default:
        return error.detail ?? `Sunucu ${error.status} hata kodu döndürdü.`;
    }
  }
  return error instanceof Error ? error.message : "Beklenmedik bir hata oluştu.";
}

// ---------------------------------------------------------------------------
// Fetch functions
// ---------------------------------------------------------------------------

export async function fetchPortfolioOverview(
  reportingCurrency: Currency,
  signal?: AbortSignal,
): Promise<PortfolioOverview> {
  const params = new URLSearchParams({ reporting_currency: reportingCurrency });
  const result = await apiGetRaw<PortfolioOverview>(`/portfolio?${params.toString()}`, {
    signal,
  });
  return result.data;
}

export async function fetchPortfolioAccounts(signal?: AbortSignal): Promise<AccountRecord[]> {
  const result = await apiGetRaw<AccountRecord[]>("/portfolio/accounts", { signal });
  return result.data;
}

export async function fetchTransactions(signal?: AbortSignal): Promise<TransactionRecord[]> {
  const params = new URLSearchParams({ limit: "1000" });
  const result = await apiGetRaw<TransactionRecord[]>(
    `/portfolio/transactions?${params.toString()}`,
    { signal },
  );
  return result.data;
}

export async function fetchManualAssets(signal?: AbortSignal): Promise<ManualAssetRecord[]> {
  const result = await apiGetRaw<ManualAssetRecord[]>("/portfolio/manual-assets", { signal });
  return result.data;
}

export async function fetchManualAssetValuations(
  manualAssetId: number,
  signal?: AbortSignal,
): Promise<ManualAssetValuation[]> {
  const result = await apiGetRaw<ManualAssetValuation[]>(
    `/portfolio/manual-assets/${manualAssetId}/valuations`,
    { signal },
  );
  return result.data;
}

export async function fetchFxRates(signal?: AbortSignal): Promise<FxRate[]> {
  const result = await apiGetRaw<FxRate[]>("/portfolio/fx-rates", { signal });
  return result.data;
}

// ---------------------------------------------------------------------------
// API operations
// ---------------------------------------------------------------------------

export async function createAccount(payload: AccountPayload): Promise<AccountRecord> {
  const result = await apiPostRaw<AccountRecord>("/portfolio/accounts", payload);
  return result.data;
}

export async function updateAccount(
  accountId: number,
  payload: Partial<AccountPayload>,
): Promise<AccountRecord> {
  const result = await apiPatchRaw<AccountRecord>(`/portfolio/accounts/${accountId}`, payload);
  return result.data;
}

export async function deleteAccount(accountId: number): Promise<void> {
  await apiDelete(`/portfolio/accounts/${accountId}`);
}

function duplicateQuery(allowDuplicate: boolean): string {
  return allowDuplicate ? "?allow_duplicate=true" : "";
}

export async function createTransaction(
  payload: TransactionPayload,
  allowDuplicate = false,
): Promise<TransactionRecord> {
  const result = await apiPostRaw<TransactionRecord>(
    `/portfolio/transactions${duplicateQuery(allowDuplicate)}`,
    payload,
  );
  return result.data;
}

export async function updateTransaction(
  transactionId: number,
  payload: TransactionPayload,
  allowDuplicate = false,
): Promise<TransactionRecord> {
  const result = await apiPutRaw<TransactionRecord>(
    `/portfolio/transactions/${transactionId}${duplicateQuery(allowDuplicate)}`,
    payload,
  );
  return result.data;
}

export async function deleteTransaction(transactionId: number): Promise<void> {
  await apiDelete(`/portfolio/transactions/${transactionId}`);
}

export async function createManualAsset(payload: ManualAssetPayload): Promise<ManualAssetRecord> {
  const result = await apiPostRaw<ManualAssetRecord>("/portfolio/manual-assets", payload);
  return result.data;
}

export async function updateManualAsset(
  manualAssetId: number,
  payload: Partial<ManualAssetPayload>,
): Promise<ManualAssetRecord> {
  const result = await apiPatchRaw<ManualAssetRecord>(
    `/portfolio/manual-assets/${manualAssetId}`,
    payload,
  );
  return result.data;
}

export async function deleteManualAsset(manualAssetId: number): Promise<void> {
  await apiDelete(`/portfolio/manual-assets/${manualAssetId}`);
}

export async function createManualAssetValuation(
  manualAssetId: number,
  payload: ManualAssetValuationPayload,
): Promise<ManualAssetValuation> {
  const result = await apiPostRaw<ManualAssetValuation>(
    `/portfolio/manual-assets/${manualAssetId}/valuations`,
    payload,
  );
  return result.data;
}

export async function createFxRate(payload: FxRatePayload): Promise<FxRateUpsertResponse> {
  const result = await apiPostRaw<FxRateUpsertResponse>("/portfolio/fx-rates", payload);
  return result.data;
}

export async function refreshFxRates(): Promise<FxRefreshResponse> {
  const result = await apiPostRaw<FxRefreshResponse>("/portfolio/fx-rates/refresh");
  return result.data;
}

// ---------------------------------------------------------------------------
// Broker import (M8.1)
// ---------------------------------------------------------------------------

export interface ImportRow {
  index: number;
  section: string;
  status: string;
  transaction_type: string | null;
  executed_at: string | null;
  symbol: string | null;
  description: string | null;
  quantity: number | null;
  unit_price: number | null;
  fee: number;
  currency: string | null;
  fx_rate_file: number | null;
  cash_amount: number | null;
  ibkr_realized_pl: number | null;
  instrument_id: number | null;
  instrument_symbol: string | null;
  transfer_source_currency: string | null;
  transfer_dest_currency: string | null;
  fee_currency: string | null;
  duplicate_possible: boolean;
  warnings: string[];
  errors: string[];
  raw: Record<string, string>;
  source_row_number?: number | null;
  account?: string | null;
  operation?: string | null;
  coin?: string | null;
  change?: string | null;
  classification?: string | null;
  ledger_effect?: string | null;
  event_group_id?: string | null;
  requires_user_decision?: boolean;
  decision_codes?: string[];
  remark_safe?: string | null;
  identity_strength?: string | null;
  duplicate_kind?: string | null;
  reward_category?: string | null;
  overlap_status?: string | null;
}

export interface BinanceOperationCount {
  operation: string;
  count: number;
  classification: string[];
  status_counts: Record<string, number>;
  decision_required_count: number;
  coin_count: number;
}

export interface BinanceCoinReconciliation {
  coin: string;
  row_count: number;
  positive_rows: number;
  negative_rows: number;
  raw_net_quantity: string;
  raw_net_direction: string;
  ledger_net_quantity: string;
  ledger_net_direction: string;
  opening_balance_required: boolean;
  minimum_opening_quantity: string;
  raw_minimum_opening_quantity: string;
  raw_opening_balance_required: boolean;
  ledger_opening_balance_required: boolean;
  first_negative_at: string | null;
  first_raw_negative_at: string | null;
  note: string;
  pending_row_count?: number;
  pending_net_quantity?: string;
}

export interface BinanceLeg {
  direction: string;
  role: string;
  coin: string;
  quantity: string;
}

export interface BinanceEvent {
  event_group_id: string;
  kind: string;
  status: string;
  executed_at?: string | null;
  executed_at_end?: string | null;
  account?: string | null;
  source_rows: number[];
  legs: BinanceLeg[];
  pairing?: { method: string; ambiguous: boolean } | null;
  decision_codes: string[];
  warnings: string[];
  base_coin?: string | null;
  base_quantity?: string | null;
  settlement_coin?: string | null;
  settlement_quantity?: string | null;
  fee_coin?: string | null;
  fee_quantity?: string | null;
  implied_settlement_per_base?: string | null;
  fee_ratio_to_base?: string | null;
  related_reward_rows?: number[];
  remark_safe?: string | null;
  valuation_note?: string | null;
  identity_strength?: string | null;
  overlap_status?: string | null;
  valuation_status?: string | null;
  valuation_required?: boolean | null;
  valuation_optional?: boolean | null;
  total_value?: string | null;
  valuation_method?: string | null;
  verified_price?: string | null;
  verified_price_available?: boolean | null;
  source_coin?: string | null;
  source_quantity?: string | null;
  bnb_quantity?: string | null;
  source_row_index?: number | null;
  bnb_row_index?: number | null;
  reward_category?: string | null;
  reward_coin?: string | null;
  reward_quantity?: string | null;
  operation?: string | null;
  row_index?: number | null;
  coin?: string | null;
  quantity?: string | null;
  direction?: string | null;
  out_coin?: string | null;
  out_quantity?: string | null;
  in_coin?: string | null;
  in_quantity?: string | null;
  out_row_index?: number | null;
  in_row_index?: number | null;
  pending_status?: string | null;
  pending_kind?: string | null;
  candidate_key?: string | null;
  principal_quantity?: string | null;
  yield_quantity?: string | null;
  raw_signed_net?: string | null;
  overlap_matched_rows?: number[];
  auto_action?: string | null;
  auto_reason?: string | null;
  auto_total_value?: string | null;
  auto_valuation_method?: string | null;
  external_transfer_source?: string | null;
}

export interface BinancePendingItem {
  event_group_id: string;
  candidate_key: string;
  kind: string;
  pending_kind?: string | null;
  pending_status: string;
  coin: string | null;
  executed_at?: string | null;
  executed_at_end?: string | null;
  account?: string | null;
  source_rows: number[];
  principal_quantity?: string | null;
  settlement_quantity?: string | null;
  yield_quantity?: string | null;
  raw_signed_net?: string | null;
  amount_invariant_checked?: boolean;
  amount_invariant_matches?: boolean;
  overlap_status?: string | null;
  overlap_matched_rows?: number[];
  note: string;
  ledger_effect: string;
}

export interface BinanceRewardValuationGroup {
  coin: string | null;
  date: string;
  reward_category: string;
  operations: string[];
  source_indexes: number[];
  count: number;
  total_quantity: string;
}

export interface BinanceValuationRequirement {
  event_group_id: string;
  source_rows: number[];
  kind: string;
  coin: string | null;
  date: string | null;
  quantity: string | null;
  operation: string | null;
  reward_category: string | null;
  message: string;
}

export interface BinanceDecisionItem {
  decision_code: string;
  kind: string;
  event_group_id: string | null;
  source_rows: number[];
  coins: string[];
  executed_at: string | null;
  message: string;
}

export interface BinancePairingNote {
  event_group_id: string;
  kind: string;
  method: string;
  ambiguous: boolean;
  source_rows: number[];
  note: string;
}

export interface BinancePreviewSummary {
  total_rows?: number;
  classified?: number;
  operation_count?: number;
  coin_count?: number;
  needs_valuation?: number;
  reward_valuation_required?: number;
  small_asset_exchange_events?: number;
  reward_events?: number;
  internal_no_ledger?: number;
  already_imported_source_rows?: number;
  already_imported_transactions?: number;
  strong_ref_rows?: number;
  duplicate_candidate_rows?: number;
  error?: number;
  unsupported?: number;
  pending_rows?: number;
  total_pending_source_rows: number;
  new_pending_source_rows: number;
  partial_new_pending_source_rows: number;
  already_pending_source_rows: number;
  total_pending_events: number;
  new_pending_event_count: number;
  already_pending_event_count: number;
  di_ds_pending_rows: number;
  di_ds_candidate_rows: number;
  di_ds_unresolved_rows: number;
  di_ds_candidate_events: number;
  di_ds_unresolved_events: number;
  [key: string]: number | undefined;
}

export interface BinancePreview {
  broker: string;
  format_type: string;
  encoding: string;
  delimiter: string;
  header: string[];
  source_timezone_hint: string;
  timezone_applied: boolean;
  timezone_confirmation_required: boolean;
  timezone_note: string;
  stage1_read_only: boolean;
  commit_enabled: boolean;
  plan_version?: string | null;
  plan_hash?: string | null;
  account_currency?: string | null;
  commit_blocked_reasons?: string[];
  overlap?: {
    same_file_imported?: boolean;
    previous_candidate_keys?: number;
    exact_overlap_rows?: number;
    already_imported_source_rows?: number;
    already_imported_transactions?: number;
    already_imported_events?: number;
    partial_overlap_events?: number;
  };
  pending_summary?: {
    pending_rows?: number;
    di_ds_pending_rows?: number;
    di_ds_candidate_rows?: number;
    di_ds_unresolved_rows?: number;
    di_ds_candidate_events?: number;
    di_ds_unresolved_events?: number;
    total_pending_source_rows?: number;
    new_pending_source_rows?: number;
    partial_new_pending_source_rows?: number;
    already_pending_source_rows?: number;
    total_pending_events?: number;
    new_pending_event_count?: number;
    already_pending_event_count?: number;
    candidate_pending_rows?: number;
    unresolved_pending_rows?: number;
    candidate_pending_events?: number;
    unresolved_pending_events?: number;
    already_pending_events?: number;
    partial_pending_events?: number;
    new_pending_events?: number;
    candidate_status?: string;
    unresolved_status?: string;
    ledger_effect?: string;
  };
  pending_items?: BinancePendingItem[];
  auto_pending_summary?: {
    pending_events?: number;
    pending_rows?: number;
    planned_import_events?: number;
    planned_import_rows?: number;
    opening_balance_planned?: number;
    opening_balance_pending?: number;
    opening_balance_already_pending?: number;
    opening_balance_total_pending?: number;
    total_pending_source_rows?: number;
    new_pending_source_rows?: number;
    partial_new_pending_source_rows?: number;
    already_pending_source_rows?: number;
    total_pending_events?: number;
    by_status?: Record<string, number>;
    by_reason?: Record<string, number>;
    by_kind?: Record<string, number>;
    planned_import_by_kind?: Record<string, number>;
  };
  opening_balances?: Array<{
    coin: string;
    quantity?: string | null;
    status: string;
    action: string;
    reason: string;
    executed_at?: string | null;
    source_rows?: number[];
    pending_status?: string | null;
    candidate_key?: string | null;
  }>;
  reward_summary?: {
    total_events?: number;
    by_category?: Record<string, number>;
    valuation_required?: number;
    verified_price_events?: number;
  };
  reward_valuation_groups?: BinanceRewardValuationGroup[];
  valuation_requirements?: BinanceValuationRequirement[];
  summary: BinancePreviewSummary;
  classification_counts: Record<string, number>;
  status_counts: Record<string, number>;
  operation_counts: BinanceOperationCount[];
  coin_reconciliation: BinanceCoinReconciliation[];
  events: BinanceEvent[];
  decision_items: BinanceDecisionItem[];
  pairing_notes: BinancePairingNote[];
  duplicate_policy: string[];
}

export interface ImportEstimatedPosition {
  symbol: string;
  quantity: number;
  avg_cost: number;
  cost_basis: number;
}

export interface ImportPreview {
  broker: string;
  format_type: string;
  base_currency: string | null;
  file_hash: string;
  file_name: string;
  file_size: number;
  plan_hash?: string | null;
  commit_blocked_reasons?: string[];
  summary: Record<string, number>;
  currencies: string[];
  rows: ImportRow[];
  estimated_positions: ImportEstimatedPosition[];
  estimated_cash_by_currency: Record<string, number>;
  cash_ending_by_currency: Record<string, number>;
  instrument_info: Array<Record<string, string | null>>;
  open_positions: Array<Record<string, string | null>>;
  reconciliation_warnings: string[];
  file_warnings: string[];
  binance?: BinancePreview | null;
}

export interface ImportRowDecision {
  index: number;
  include: boolean;
  quantity?: number;
  unit_price?: number;
  fee?: number;
  fx_rate?: number;
  instrument_id?: number;
  transaction_type?: string;
}

export interface BinanceSwapPairDecision {
  out_index: number;
  in_index: number;
  usd_value: number;
}

export interface BinanceEventDecision {
  event_group_id: string;
  decision_code: string;
  action: string;
  valuation?: number;
  valuation_method?: string;
  pairs?: BinanceSwapPairDecision[];
}

export interface BinanceValuationInput {
  source_index?: number;
  event_group_id?: string;
  coin?: string;
  date?: string;
  price?: number;
  total_value?: number;
  valuation_method?: string;
}

export interface ImportCommitPayload {
  file_hash: string;
  account_by_currency: Record<string, number>;
  rows: ImportRowDecision[];
  allow_duplicate_indexes: number[];
  plan_hash?: string;
  event_decisions?: BinanceEventDecision[];
  valuations?: BinanceValuationInput[];
}

export interface ImportCommitResult {
  file_hash: string;
  created_count: number;
  created_ids: number[];
  by_type: Record<string, number>;
  overview: PortfolioOverview;
  plan_hash?: string | null;
  batch_id?: number | null;
  batch_status?: string | null;
  imported_source_rows?: number | null;
  already_imported_count?: number | null;
  skipped_rows?: number | null;
  pending_count?: number | null;
  pending_source_rows?: number | null;
  candidate_matches_count?: number | null;
  audit_row_count?: number | null;
}

async function postFormData<T>(path: string, form: FormData): Promise<T> {
  let response: Response;
  try {
    response = await fetch(buildApiUrl(path), { method: "POST", body: form });
  } catch (error) {
    throw new ApiError(
      "Backend sunucusuna bağlanılamadı. Sunucunun çalıştığından emin olun.",
      0,
      error instanceof Error ? error.message : undefined,
    );
  }
  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    const detail =
      payload && typeof payload === "object" && "detail" in payload
        ? String((payload as { detail?: unknown }).detail ?? "")
        : undefined;
    throw new ApiError(
      detail || `Sunucu ${response.status} hata kodu döndürdü.`,
      response.status,
      detail,
    );
  }
  if (payload === null) {
    throw new ApiError("Sunucudan geçerli JSON yanıtı alınamadı.", response.status);
  }
  return payload as T;
}

export async function previewBrokerImport(file: File): Promise<ImportPreview> {
  const form = new FormData();
  form.append("file", file);
  return postFormData<ImportPreview>("/portfolio/import/preview", form);
}

export async function commitBrokerImport(
  file: File,
  payload: ImportCommitPayload,
): Promise<ImportCommitResult> {
  const form = new FormData();
  form.append("file", file);
  form.append("payload", JSON.stringify(payload));
  return postFormData<ImportCommitResult>("/portfolio/import/commit", form);
}

// ---------------------------------------------------------------------------
// Query hooks
// ---------------------------------------------------------------------------

export function usePortfolioOverview(displayCurrency: Currency) {
  return useQuery({
    queryKey: [...PORTFOLIO_QUERY_KEY, "overview", displayCurrency] as const,
    queryFn: ({ signal }) => fetchPortfolioOverview(displayCurrency, signal),
  });
}

export function usePortfolioAccounts() {
  return useQuery({
    queryKey: [...PORTFOLIO_QUERY_KEY, "accounts"] as const,
    queryFn: ({ signal }) => fetchPortfolioAccounts(signal),
  });
}

export function useTransactions() {
  return useQuery({
    queryKey: [...PORTFOLIO_QUERY_KEY, "transactions"] as const,
    queryFn: ({ signal }) => fetchTransactions(signal),
  });
}

export function useManualAssets() {
  return useQuery({
    queryKey: [...PORTFOLIO_QUERY_KEY, "manual-assets"] as const,
    queryFn: ({ signal }) => fetchManualAssets(signal),
  });
}

export function useManualAssetValuations(manualAssetId: number | null) {
  return useQuery({
    queryKey: [...PORTFOLIO_QUERY_KEY, "valuations", manualAssetId] as const,
    queryFn: ({ signal }) => fetchManualAssetValuations(manualAssetId ?? 0, signal),
    enabled: manualAssetId !== null,
  });
}

export function useFxRates() {
  return useQuery({
    queryKey: [...PORTFOLIO_QUERY_KEY, "fx-rates"] as const,
    queryFn: ({ signal }) => fetchFxRates(signal),
  });
}

function useInvalidatePortfolio() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: PORTFOLIO_QUERY_KEY });
}

// ---------------------------------------------------------------------------
// Mutation hooks
// ---------------------------------------------------------------------------

export function useCreateAccount() {
  const invalidate = useInvalidatePortfolio();
  return useMutation({
    mutationFn: (payload: AccountPayload) => createAccount(payload),
    onSuccess: () => invalidate(),
  });
}

export function useUpdateAccount() {
  const invalidate = useInvalidatePortfolio();
  return useMutation({
    mutationFn: ({ accountId, payload }: { accountId: number; payload: Partial<AccountPayload> }) =>
      updateAccount(accountId, payload),
    onSuccess: () => invalidate(),
  });
}

export function useDeleteAccount() {
  const invalidate = useInvalidatePortfolio();
  return useMutation({
    mutationFn: (accountId: number) => deleteAccount(accountId),
    onSuccess: () => invalidate(),
  });
}

export function useCreateTransaction() {
  const invalidate = useInvalidatePortfolio();
  return useMutation({
    mutationFn: ({
      payload,
      allowDuplicate = false,
    }: {
      payload: TransactionPayload;
      allowDuplicate?: boolean;
    }) => createTransaction(payload, allowDuplicate),
    onSuccess: () => invalidate(),
  });
}

export function useUpdateTransaction() {
  const invalidate = useInvalidatePortfolio();
  return useMutation({
    mutationFn: ({
      transactionId,
      payload,
      allowDuplicate = false,
    }: {
      transactionId: number;
      payload: TransactionPayload;
      allowDuplicate?: boolean;
    }) => updateTransaction(transactionId, payload, allowDuplicate),
    onSuccess: () => invalidate(),
  });
}

export function useDeleteTransaction() {
  const invalidate = useInvalidatePortfolio();
  return useMutation({
    mutationFn: (transactionId: number) => deleteTransaction(transactionId),
    onSuccess: () => invalidate(),
  });
}

export function useCreateManualAsset() {
  const invalidate = useInvalidatePortfolio();
  return useMutation({
    mutationFn: (payload: ManualAssetPayload) => createManualAsset(payload),
    onSuccess: () => invalidate(),
  });
}

export function useUpdateManualAsset() {
  const invalidate = useInvalidatePortfolio();
  return useMutation({
    mutationFn: ({
      manualAssetId,
      payload,
    }: {
      manualAssetId: number;
      payload: Partial<ManualAssetPayload>;
    }) => updateManualAsset(manualAssetId, payload),
    onSuccess: () => invalidate(),
  });
}

export function useDeleteManualAsset() {
  const invalidate = useInvalidatePortfolio();
  return useMutation({
    mutationFn: (manualAssetId: number) => deleteManualAsset(manualAssetId),
    onSuccess: () => invalidate(),
  });
}

export function useCreateManualAssetValuation() {
  const invalidate = useInvalidatePortfolio();
  return useMutation({
    mutationFn: ({
      manualAssetId,
      payload,
    }: {
      manualAssetId: number;
      payload: ManualAssetValuationPayload;
    }) => createManualAssetValuation(manualAssetId, payload),
    onSuccess: () => invalidate(),
  });
}

export function useCreateFxRate() {
  const invalidate = useInvalidatePortfolio();
  return useMutation({
    mutationFn: (payload: FxRatePayload) => createFxRate(payload),
    onSuccess: () => invalidate(),
  });
}

export function useRefreshFxRates() {
  const invalidate = useInvalidatePortfolio();
  return useMutation({
    mutationFn: () => refreshFxRates(),
    onSuccess: () => invalidate(),
  });
}

export function usePreviewBrokerImport() {
  return useMutation({
    mutationFn: (file: File) => previewBrokerImport(file),
  });
}

export function useCommitBrokerImport() {
  const invalidate = useInvalidatePortfolio();
  return useMutation({
    mutationFn: ({ file, payload }: { file: File; payload: ImportCommitPayload }) =>
      commitBrokerImport(file, payload),
    onSuccess: () => invalidate(),
  });
}
