import type {
  DashboardAIReportSummary,
  DashboardInstrument,
  DashboardLatestAIReport,
  DashboardResponse,
  DashboardSnapshot,
  DashboardSummary,
  DashboardSyncState,
} from "../api/dashboard";

export function makeSnapshot(overrides: Partial<DashboardSnapshot> = {}): DashboardSnapshot {
  return {
    timeframe: "1d",
    as_of_bar_date: "2026-06-03",
    last_close: 102.5,
    source_provider: "yfinance",
    data_delay_note: null,
    bar_count: 220,
    data_sufficiency: "sufficient",
    warnings: [],
    excluded_incomplete_bars: 0,
    last_bar_complete: true,
    indicators: {
      sma_50: 100,
      sma_200: 95,
      rsi_14: 61.2,
      macd: { line: 2, signal: 1.5, histogram: 0.5 },
    },
    support_resistance: {
      supports: [
        {
          zone_low: 95,
          zone_high: 97,
          level: 96,
          touches: 3,
          strength: 2,
          last_touch_date: "2026-05-20",
        },
      ],
      resistances: [
        {
          zone_low: 105,
          zone_high: 107,
          level: 106,
          touches: 2,
          strength: 2,
          last_touch_date: "2026-05-25",
        },
      ],
    },
    ...overrides,
  };
}

export function makeSyncState(overrides: Partial<DashboardSyncState> = {}): DashboardSyncState {
  return {
    timeframe: "1d",
    last_status: "success",
    last_fetched_at: "2026-06-04T09:30:00",
    last_bar_date: "2026-06-03",
    last_bar_complete: true,
    data_delay_note: null,
    cache_valid: false,
    last_error: null,
    ...overrides,
  };
}

export function makeReportSummary(
  overrides: Partial<DashboardAIReportSummary> = {},
): DashboardAIReportSummary {
  return {
    id: 7,
    as_of_bar_date: "2026-06-03",
    created_at: "2026-06-04T10:00:00",
    headline: "AAPL uzun vadeli teknik görünüm",
    schema_version: "2.0.0",
    model_name: "mock-model",
    provider_name: "mock",
    timeframe: "1d",
    is_legacy: false,
    ...overrides,
  };
}

export function makeLatestReport(
  overrides: Partial<DashboardLatestAIReport> = {},
): DashboardLatestAIReport {
  return {
    ...makeReportSummary(),
    instrument_id: 1,
    symbol: "AAPL",
    name: "Apple Inc.",
    ...overrides,
  };
}

export function makeInstrument(
  overrides: Partial<DashboardInstrument> = {},
): DashboardInstrument {
  const dailySnapshot = overrides.daily_snapshot ?? makeSnapshot();
  const weeklySnapshot =
    overrides.weekly_snapshot !== undefined
      ? overrides.weekly_snapshot
      : makeSnapshot({ timeframe: "1wk", as_of_bar_date: "2026-06-01" });
  return {
    instrument_id: 1,
    symbol: "AAPL",
    exchange: "NASDAQ",
    currency: "USD",
    asset_type: "equity",
    name: "Apple Inc.",
    timezone: "America/New_York",
    is_active: true,
    sort_order: 0,
    last_close: 102.5,
    last_close_date: "2026-06-03",
    daily_snapshot: dailySnapshot,
    daily_trend: "positive",
    daily_data_status: "current",
    daily_data_age_days: 1,
    weekly_snapshot: weeklySnapshot,
    weekly_trend: "positive",
    weekly_data_status: "current",
    weekly_data_age_days: 3,
    data_source: "yfinance",
    last_sync_at: "2026-06-04T09:30:00",
    last_sync_status: "success",
    sync_states: [
      makeSyncState(),
      makeSyncState({
        timeframe: "1wk",
        last_bar_date: "2026-06-01",
        last_fetched_at: "2026-06-04T09:31:00",
      }),
    ],
    latest_ai_report: null,
    warnings: [],
    ...overrides,
  };
}

function summarize(instruments: DashboardInstrument[]): DashboardSummary {
  const count = (trend: DashboardInstrument["daily_trend"]) =>
    instruments.filter((item) => item.daily_trend === trend).length;
  const weeklyCount = (trend: DashboardInstrument["weekly_trend"]) =>
    instruments.filter((item) => item.weekly_trend === trend).length;
  return {
    total_instruments: instruments.length,
    daily_positive: count("positive"),
    daily_neutral: count("neutral"),
    daily_negative: count("negative"),
    daily_insufficient: count("insufficient_data"),
    weekly_positive: weeklyCount("positive"),
    weekly_neutral: weeklyCount("neutral"),
    weekly_negative: weeklyCount("negative"),
    weekly_insufficient: weeklyCount("insufficient_data"),
    data_issues_count: instruments.filter((item) => item.warnings.length > 0).length,
    stale_or_missing_count: instruments.filter(
      (item) =>
        item.daily_data_status === "stale" ||
        item.daily_data_status === "missing" ||
        item.weekly_data_status === "stale" ||
        item.weekly_data_status === "missing",
    ).length,
    last_successful_sync: "2026-06-04T09:30:00",
    latest_ai_report: null,
  };
}

export function makeDashboard(overrides: Partial<DashboardResponse> = {}): DashboardResponse {
  const instruments = overrides.instruments ?? [makeInstrument()];
  const baseSummary = summarize(instruments);
  const latestReportFromRows =
    instruments
      .map((item) =>
        item.latest_ai_report
          ? {
              ...item.latest_ai_report,
              instrument_id: item.instrument_id,
              symbol: item.symbol,
              name: item.name,
            }
          : null,
      )
      .filter((item): item is DashboardLatestAIReport => item != null)
      .sort((a, b) => b.created_at.localeCompare(a.created_at))[0] ?? null;

  return {
    summary: {
      ...baseSummary,
      latest_ai_report: latestReportFromRows,
      ...(overrides.summary ?? {}),
    },
    instruments,
    generated_at: overrides.generated_at ?? "2026-06-04T14:00:00",
  };
}
