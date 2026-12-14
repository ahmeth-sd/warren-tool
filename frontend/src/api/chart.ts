import { useQuery } from "@tanstack/react-query";
import { apiGetRaw } from "./client";

export type ChartTimeframe = "1d" | "1wk";

export type DataSufficiency = "sufficient" | "partial" | "insufficient";

export interface ChartBar {
  bar_date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number | null;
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
  bar_count: number;
  history_bar_count: number;
  first_bar_date: string | null;
  as_of_bar_date: string | null;
  last_close: number | null;
  source_provider: string | null;
  data_delay_note: string | null;
  data_sufficiency: DataSufficiency;
  warnings: string[];
  bars: ChartBar[];
  series: ChartSeries;
  support_resistance: SupportResistance;
}

export const DEFAULT_CHART_LIMIT = 500;

export function chartDataQueryKey(
  instrumentId: number | null,
  timeframe: ChartTimeframe,
  limit: number,
) {
  return ["chart-data", instrumentId, timeframe, limit] as const;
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
