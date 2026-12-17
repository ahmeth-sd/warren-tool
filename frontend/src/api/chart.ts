import { useQuery } from "@tanstack/react-query";
import { apiGetRaw } from "./client";

/** Provider-native timeframes supported by the backend (no resampling). */
export type ChartTimeframe =
  | "1m"
  | "2m"
  | "5m"
  | "15m"
  | "30m"
  | "1h"
  | "90m"
  | "1d"
  | "5d"
  | "1wk"
  | "1mo"
  | "3mo";

export type DataSufficiency = "sufficient" | "partial" | "insufficient";

export interface ChartBar {
  bar_date: string;
  bar_timestamp?: string | null;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number | null;
  is_complete?: boolean;
}

export interface ChartSeries {
  sma_20: (number | null)[];
  sma_50: (number | null)[];
  sma_200: (number | null)[];
  ema_12: (number | null)[];
  ema_26: (number | null)[];
  ema_50: (number | null)[];
  bollinger_upper: (number | null)[];
  bollinger_basis: (number | null)[];
  bollinger_lower: (number | null)[];
  rsi_14: (number | null)[];
  macd_line: (number | null)[];
  macd_signal: (number | null)[];
  macd_histogram: (number | null)[];
}

export interface PriceLevelZone {
  zone_low: number;
  zone_high: number;
  level: number;
  touches: number;
  strength: number;
  last_touch_date: string;
}

export interface SupportResistance {
  supports: PriceLevelZone[];
  resistances: PriceLevelZone[];
}

export interface ChartData {
  schema_version: string;
  instrument_id: number;
  symbol: string;
  exchange: string;
  currency: string;
  timeframe: ChartTimeframe;
  is_intraday?: boolean;
  timezone?: string | null;
  bar_count: number;
  history_bar_count: number;
  first_bar_date: string | null;
  first_bar_timestamp?: string | null;
  as_of_bar_date: string | null;
  as_of_bar_timestamp?: string | null;
  last_close: number | null;
  source_provider: string | null;
  data_delay_note: string | null;
  data_sufficiency: DataSufficiency;
  warnings: string[];
  bar_scope?: "all_stored_bars";
  last_bar_complete?: boolean | null;
  incomplete_bar_count?: number;
  bars: ChartBar[];
  series: ChartSeries;
  support_resistance: SupportResistance;
}

export interface InstrumentTimeframe {
  timeframe: ChartTimeframe;
  label: string;
  is_intraday: boolean;
  bar_count: number;
  first_bar_date: string | null;
  first_bar_timestamp: string | null;
  as_of_bar_date: string | null;
  as_of_bar_timestamp: string | null;
  last_bar_complete: boolean | null;
  incomplete_bar_count: number;
  timezone: string;
  data_delay_note: string | null;
}

export const DEFAULT_CHART_LIMIT = 500;

export function chartDataQueryKey(
  instrumentId: number | null,
  timeframe: ChartTimeframe,
  limit: number,
) {
  return ["chart-data", instrumentId, timeframe, limit] as const;
}

export function instrumentTimeframesQueryKey(instrumentId: number | null) {
  return ["instrument-timeframes", instrumentId] as const;
}

/** Fetch the backend-computed chart series; no indicator math happens here. */
export async function fetchChartData(
  instrumentId: number,
  timeframe: ChartTimeframe,
  limit: number,
  signal?: AbortSignal,
): Promise<ChartData> {
  const params = new URLSearchParams({
    timeframe,
    limit: String(limit),
  });
  const result = await apiGetRaw<ChartData>(
    `/instruments/${instrumentId}/chart-data?${params.toString()}`,
    { signal },
  );
  return result.data;
}

export function useChartData(
  instrumentId: number | null,
  timeframe: ChartTimeframe,
  limit: number = DEFAULT_CHART_LIMIT,
) {
  return useQuery({
    queryKey: chartDataQueryKey(instrumentId, timeframe, limit),
    queryFn: ({ signal }) =>
      fetchChartData(instrumentId as number, timeframe, limit, signal),
    enabled: instrumentId != null,
  });
}

/** Fetch the timeframes that have stored bars for one instrument. */
export async function fetchInstrumentTimeframes(
  instrumentId: number,
  signal?: AbortSignal,
): Promise<InstrumentTimeframe[]> {
  const result = await apiGetRaw<InstrumentTimeframe[]>(
    `/instruments/${instrumentId}/timeframes`,
    { signal },
  );
  return result.data;
}

export function useInstrumentTimeframes(instrumentId: number | null) {
  return useQuery({
    queryKey: instrumentTimeframesQueryKey(instrumentId),
    queryFn: ({ signal }) =>
      fetchInstrumentTimeframes(instrumentId as number, signal),
    enabled: instrumentId != null,
  });
}
