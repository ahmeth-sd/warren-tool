import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, apiDelete, apiGetRaw, apiPatchRaw, apiPostRaw } from "./client";

export type TrendClassification = "positive" | "neutral" | "negative" | "insufficient_data";
export type DataStatus = "current" | "partial" | "stale" | "missing" | "error";

export interface DashboardSyncState {
  timeframe: string;
  last_status: string | null;
  last_fetched_at: string | null;
  last_bar_date: string | null;
  last_bar_complete: boolean | null;
  data_delay_note: string | null;
  cache_valid: boolean;
  last_error: string | null;
}

export interface DashboardAIReportSummary {
  id: number;
  as_of_bar_date: string;
  created_at: string;
  headline: string;
  schema_version: string;
  model_name: string;
  provider_name: string;
  timeframe: string;
  is_legacy: boolean;
}

export interface DashboardLatestAIReport extends DashboardAIReportSummary {
  instrument_id: number;
  symbol: string;
  name: string;
}

export interface SnapshotZone {
  zone_low: number;
  zone_high: number;
  level: number;
  touches: number;
  strength: number;
  last_touch_date: string;
}

export interface DashboardSnapshot {
  timeframe: "1d" | "1wk";
  as_of_bar_date: string | null;
  last_close: number | null;
  source_provider: string | null;
  data_delay_note: string | null;
  bar_count: number;
  data_sufficiency: "sufficient" | "partial" | "insufficient";
  warnings: string[];
  excluded_incomplete_bars: number;
  last_bar_complete: boolean | null;
  indicators: {
    sma_50: number | null;
    sma_200: number | null;
    rsi_14: number | null;
    macd: {
      line: number | null;
      signal: number | null;
      histogram: number | null;
    };
  };
  support_resistance: {
    supports: SnapshotZone[];
    resistances: SnapshotZone[];
  };
}

export interface DashboardInstrument {
  instrument_id: number;
  symbol: string;
  exchange: string;
  currency: string;
  asset_type: string;
  name: string;
  timezone: string;
  is_active: boolean;
  sort_order: number;
  last_close: number | null;
  last_close_date: string | null;
  daily_snapshot: DashboardSnapshot | null;
  daily_trend: TrendClassification;
  daily_data_status: DataStatus;
  daily_data_age_days: number | null;
  weekly_snapshot: DashboardSnapshot | null;
  weekly_trend: TrendClassification;
  weekly_data_status: DataStatus;
  weekly_data_age_days: number | null;
  data_source: string | null;
  last_sync_at: string | null;
  last_sync_status: string | null;
  sync_states: DashboardSyncState[];
  latest_ai_report: DashboardAIReportSummary | null;
  warnings: string[];
}

export interface DashboardSummary {
  total_instruments: number;
  daily_positive: number;
  daily_neutral: number;
  daily_negative: number;
  daily_insufficient: number;
  weekly_positive: number;
  weekly_neutral: number;
  weekly_negative: number;
  weekly_insufficient: number;
  data_issues_count: number;
  stale_or_missing_count: number;
  last_successful_sync: string | null;
  latest_ai_report: DashboardLatestAIReport | null;
}

export interface DashboardResponse {
  summary: DashboardSummary;
  instruments: DashboardInstrument[];
  generated_at: string;
}

export interface WatchlistSearchResult {
  id: number;
  symbol: string;
  exchange: string;
  currency: string;
  asset_type: string;
  name: string;
  timezone: string;
  is_active: boolean;
  is_in_watchlist: boolean;
}

export interface SingleSyncResult {
  instrument_id: number;
  timeframe: string;
  provider_name: string;
  provider_symbol: string;
  cache_hit: boolean;
  inserted: number;
  updated: number;
  last_bar_date: string | null;
  last_bar_timestamp: string | null;
  last_bar_complete: boolean | null;
  fetched_at: string | null;
  data_delay_note: string | null;
}

export interface BulkSyncItemResult {
  instrument_id: number;
  symbol: string;
  success: boolean;
  timeframe: string;
  inserted: number;
  updated: number;
  last_bar_date: string | null;
  last_bar_complete: boolean | null;
  fetched_at: string | null;
  data_delay_note: string | null;
  error: string | null;
  cache_hit: boolean;
}

export interface BulkSyncResponse {
  timeframe: string;
  results: BulkSyncItemResult[];
  started_at: string;
  completed_at: string;
}

export interface InstrumentSyncSummary {
  success: boolean;
  error?: string;
  timeframes: string[];
}

export const DASHBOARD_QUERY_KEY = ["dashboard"] as const;
export const WATCHLIST_SEARCH_QUERY_KEY = ["watchlist-search"] as const;

export const DASHBOARD_SYNC_TIMEFRAMES = ["1d", "1wk"] as const;

export function dashboardErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 0) {
      return "Backend sunucusuna bağlanılamadı. Sunucunun çalıştığından emin olun.";
    }
    return error.detail ?? error.message;
  }
  return error instanceof Error ? error.message : "Beklenmedik bir hata oluştu.";
}

export function syncErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.status) {
      case 0:
        return "Backend sunucusuna bağlanılamadı. Sunucunun çalıştığından emin olun.";
      case 404:
        return "Enstrüman bulunamadı.";
      case 409:
        return error.detail ?? "Senkronizasyon şu anda başlatılamıyor.";
      case 422:
        return error.detail ?? "Sağlayıcı verisi doğrulanamadı.";
      case 502:
        return "Piyasa verisi sağlayıcısına ulaşılamadı veya geçerli veri döndürmedi.";
      default:
        return error.detail ?? `Sunucu ${error.status} hata kodu döndürdü.`;
    }
  }
  return error instanceof Error ? error.message : "Beklenmeyen bir hata oluştu.";
}

/** Fetch the complete dashboard payload in one read-only request. */
export async function fetchDashboard(signal?: AbortSignal): Promise<DashboardResponse> {
  const result = await apiGetRaw<DashboardResponse>("/dashboard", { signal });
  return result.data;
}

export function useDashboard() {
  return useQuery({
    queryKey: DASHBOARD_QUERY_KEY,
    queryFn: ({ signal }) => fetchDashboard(signal),
    refetchInterval: 60_000,
  });
}

/** Search active instruments by symbol or name (for adding to watchlist). */
export async function searchWatchlistInstruments(
  query: string,
  signal?: AbortSignal,
): Promise<WatchlistSearchResult[]> {
  const params = new URLSearchParams({ q: query });
  const result = await apiGetRaw<WatchlistSearchResult[]>(
    `/watchlist/search?${params.toString()}`,
    { signal },
  );
  return result.data;
}

export function useWatchlistSearch(query: string) {
  const normalized = query.trim();
  return useQuery({
    queryKey: [...WATCHLIST_SEARCH_QUERY_KEY, normalized] as const,
    queryFn: ({ signal }) => searchWatchlistInstruments(normalized, signal),
    enabled: normalized.length > 0,
  });
}

function useInvalidateDashboard() {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: DASHBOARD_QUERY_KEY }),
      queryClient.invalidateQueries({ queryKey: WATCHLIST_SEARCH_QUERY_KEY }),
    ]);
}

export function useAddToWatchlist() {
  const invalidate = useInvalidateDashboard();
  return useMutation({
    mutationFn: (instrumentId: number) =>
      apiPostRaw<unknown>("/watchlist", { instrument_id: instrumentId }),
    onSuccess: () => {
      void invalidate();
    },
  });
}

export function useRemoveFromWatchlist() {
  const invalidate = useInvalidateDashboard();
  return useMutation({
    mutationFn: (instrumentId: number) => apiDelete(`/watchlist/${instrumentId}`),
    onSuccess: () => {
      void invalidate();
    },
  });
}

export function useReorderWatchlist() {
  const invalidate = useInvalidateDashboard();
  return useMutation({
    mutationFn: (items: { instrument_id: number; sort_order: number }[]) =>
      apiPatchRaw<{ status: string }>("/watchlist/reorder", { items }),
    onSuccess: () => {
      void invalidate();
    },
  });
}

function invalidateAfterSync(queryClient: ReturnType<typeof useQueryClient>) {
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: DASHBOARD_QUERY_KEY }),
    queryClient.invalidateQueries({ queryKey: ["chart-data"] }),
    queryClient.invalidateQueries({ queryKey: ["instrument-timeframes"] }),
  ]);
}

/**
 * Manually sync one instrument over the dashboard timeframes (daily + weekly).
 * Calls are sequential and stop on the first error for that instrument.
 */
export async function syncInstrumentOnDemand(
  instrumentId: number,
  timeframes: readonly string[] = DASHBOARD_SYNC_TIMEFRAMES,
): Promise<InstrumentSyncSummary> {
  const completed: string[] = [];
  for (const timeframe of timeframes) {
    try {
      const params = new URLSearchParams({ timeframe, refresh: "true" });
      await apiPostRaw<SingleSyncResult>(
        `/instruments/${instrumentId}/sync?${params.toString()}`,
      );
      completed.push(timeframe);
    } catch (error) {
      return {
        success: false,
        error: syncErrorMessage(error),
        timeframes: completed,
      };
    }
  }
  return { success: true, timeframes: completed };
}

/**
 * Manually bulk-sync the watchlist through the backend bulk endpoint, one
 * timeframe at a time.  Per-instrument results (including partial failures)
 * are merged across timeframes.
 */
export async function syncWatchlistOnDemand(
  instrumentIds: number[],
  timeframes: readonly string[] = DASHBOARD_SYNC_TIMEFRAMES,
): Promise<Record<number, InstrumentSyncSummary>> {
  const merged: Record<number, { success: boolean; errors: string[]; timeframes: string[] }> =
    {};
  for (const instrumentId of instrumentIds) {
    merged[instrumentId] = { success: true, errors: [], timeframes: [] };
  }

  for (const timeframe of timeframes) {
    let response: BulkSyncResponse | null = null;
    let requestError: string | null = null;
    try {
      const result = await apiPostRaw<BulkSyncResponse>("/dashboard/sync", {
        timeframe,
        instrument_ids: instrumentIds,
      });
      response = result.data;
    } catch (error) {
      requestError = syncErrorMessage(error);
    }

    for (const instrumentId of instrumentIds) {
      const entry = merged[instrumentId];
      if (!entry) {
        continue;
      }
      if (requestError) {
        entry.success = false;
        entry.errors.push(`${timeframe}: ${requestError}`);
        continue;
      }
      const item = response?.results.find((row) => row.instrument_id === instrumentId);
      if (!item) {
        entry.success = false;
        entry.errors.push(`${timeframe}: Sonuç alınamadı.`);
        continue;
      }
      if (item.success) {
        entry.timeframes.push(timeframe);
      } else {
        entry.success = false;
        entry.errors.push(`${timeframe}: ${item.error ?? "Senkronizasyon başarısız."}`);
      }
    }
  }

  const summaries: Record<number, InstrumentSyncSummary> = {};
  for (const [rawId, entry] of Object.entries(merged)) {
    summaries[Number(rawId)] = entry.success
      ? { success: true, timeframes: entry.timeframes }
      : { success: false, error: entry.errors.join(" · "), timeframes: entry.timeframes };
  }
  return summaries;
}

export function useInvalidateDashboardAfterSync() {
  const queryClient = useQueryClient();
  return () => invalidateAfterSync(queryClient);
}
