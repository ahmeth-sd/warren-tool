import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ChartData, ChartSeries, InstrumentTimeframe } from "../../../api/chart";
import { ChartWorkspace } from "../ChartWorkspace";

const mocks = vi.hoisted(() => {
  type CreatePriceLineMock = (options?: unknown) => {
    applyOptions: ReturnType<typeof vi.fn>;
    options: ReturnType<typeof vi.fn>;
  };

  const makeSeries = () => ({
    setData: vi.fn(),
    applyOptions: vi.fn(),
    createPriceLine: vi.fn<CreatePriceLineMock>(() => ({
      applyOptions: vi.fn(),
      options: vi.fn(),
    })),
    removePriceLine: vi.fn(),
  });

  const makeChart = () => {
    const paneList = [0, 1, 2, 3].map(() => ({
      setVisible: vi.fn(),
      setStretchFactor: vi.fn(),
      setHeight: vi.fn(),
      moveTo: vi.fn(),
    }));
    type AddSeriesMock = (
      definition?: unknown,
      options?: unknown,
      paneIndex?: number,
    ) => ReturnType<typeof makeSeries>;
    return {
      addSeries: vi.fn<AddSeriesMock>(() => makeSeries()),
      panes: vi.fn(() => paneList),
      paneList,
      timeScale: vi.fn(() => ({ fitContent: vi.fn() })),
      remove: vi.fn(),
      applyOptions: vi.fn(),
      resize: vi.fn(),
    };
  };

  type CreateChartMock = (container?: HTMLElement, options?: unknown) => ReturnType<typeof makeChart>;
  const createChart = vi.fn<CreateChartMock>(() => makeChart());

  return { createChart, makeChart };
});

vi.mock("lightweight-charts", () => ({
  createChart: mocks.createChart,
  CandlestickSeries: "candlestick",
  HistogramSeries: "histogram",
  LineSeries: "line",
  LineStyle: { Solid: 0, Dotted: 1, Dashed: 2 },
  ColorType: { Solid: "solid" },
  CrosshairMode: { Normal: 0 },
}));

const INSTRUMENTS = [
  {
    id: 1,
    symbol: "AAPL",
    exchange: "NASDAQ",
    currency: "USD",
    asset_type: "stock",
    name: "Apple Inc.",
    timezone: "America/New_York",
    is_active: true,
    provider_mappings: [],
  },
  {
    id: 2,
    symbol: "MSFT",
    exchange: "NASDAQ",
    currency: "USD",
    asset_type: "stock",
    name: "Microsoft Corporation",
    timezone: "America/New_York",
    is_active: true,
    provider_mappings: [],
  },
];

const SERIES: ChartSeries = {
  sma_20: [null, 100.8, 100.9],
  sma_50: [null, null, 100.7],
  sma_200: [null, null, null],
  ema_12: [null, 100.8, 100.9],
  ema_26: [null, null, 100.8],
  ema_50: [null, null, null],
  bollinger_upper: [null, 102, 102.1],
  bollinger_basis: [null, 100.8, 100.9],
  bollinger_lower: [null, 99.6, 99.7],
  rsi_14: [null, 55, 54],
  macd_line: [null, 0.4, 0.3],
  macd_signal: [null, 0.2, 0.25],
  macd_histogram: [null, 0.2, 0.05],
};

const EMPTY_SERIES: ChartSeries = {
  sma_20: [],
  sma_50: [],
  sma_200: [],
  ema_12: [],
  ema_26: [],
  ema_50: [],
  bollinger_upper: [],
  bollinger_basis: [],
  bollinger_lower: [],
  rsi_14: [],
  macd_line: [],
  macd_signal: [],
  macd_histogram: [],
};

function makeChartData(overrides: Partial<ChartData> = {}): ChartData {
  return {
    schema_version: "1.0.0",
    instrument_id: 1,
    symbol: "AAPL",
    exchange: "NASDAQ",
    currency: "USD",
    timeframe: "1d",
    bar_count: 3,
    history_bar_count: 3,
    first_bar_date: "2024-01-01",
    as_of_bar_date: "2024-01-03",
    last_close: 100.2,
    source_provider: "yfinance",
    data_delay_note: "End-of-day data may be delayed.",
    data_sufficiency: "sufficient",
    warnings: [],
    bars: [
      { bar_date: "2024-01-01", open: 100, high: 101, low: 99, close: 100.5, volume: 1_000 },
      { bar_date: "2024-01-02", open: 101, high: 102, low: 100, close: 101.5, volume: 1_100 },
      { bar_date: "2024-01-03", open: 100.5, high: 101.5, low: 99.5, close: 100.2, volume: 900 },
    ],
    series: SERIES,
    support_resistance: {
      supports: [
        {
          zone_low: 98,
          zone_high: 100,
          level: 99,
          touches: 3,
          strength: 3,
          last_touch_date: "2023-12-20",
        },
      ],
      resistances: [
        {
          zone_low: 102,
          zone_high: 104,
          level: 103,
          touches: 2,
          strength: 2,
          last_touch_date: "2024-01-02",
        },
      ],
    },
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function makeTimeframe(overrides: Partial<InstrumentTimeframe> = {}): InstrumentTimeframe {
  return {
    timeframe: "1d",
    label: "Günlük",
    is_intraday: false,
    bar_count: 3,
    first_bar_date: "2024-01-01",
    first_bar_timestamp: null,
    as_of_bar_date: "2024-01-03",
    as_of_bar_timestamp: null,
    last_bar_complete: true,
    incomplete_bar_count: 0,
    timezone: "America/New_York",
    data_delay_note: "End-of-day data may be delayed.",
    ...overrides,
  };
}

const DEFAULT_TIMEFRAMES: InstrumentTimeframe[] = [
  makeTimeframe(),
  makeTimeframe({
    timeframe: "1wk",
    label: "Haftalık",
    bar_count: 2,
  }),
];

function stubFetch(options: {
  chartData?: ChartData;
  chartDataSequence?: ChartData[];
  chartStatus?: number;
  chartPending?: boolean;
  pendingInstrumentId?: number;
  timeframesByInstrument?: Record<number, InstrumentTimeframe[]>;
  timeframesStatus?: number;
  timeframesPending?: boolean;
} = {}) {
  const chartData = options.chartData ?? makeChartData();
  let chartDataCall = 0;
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    if (url.endsWith("/instruments")) {
      return Promise.resolve(jsonResponse(INSTRUMENTS));
    }
    if (url.includes("/ai-reports")) {
      return Promise.resolve(jsonResponse({ items: [], total: 0 }));
    }
    const timeframesMatch = /\/instruments\/(\d+)\/timeframes/.exec(url);
    if (timeframesMatch) {
      if (options.timeframesPending) {
        return new Promise<Response>(() => {});
      }
      if (options.timeframesStatus && options.timeframesStatus !== 200) {
        return Promise.resolve(
          jsonResponse({ detail: "Zaman dilimi hatası" }, options.timeframesStatus),
        );
      }
      const instrumentId = Number(timeframesMatch[1]);
      const body =
        options.timeframesByInstrument?.[instrumentId] ?? DEFAULT_TIMEFRAMES;
      return Promise.resolve(jsonResponse(body));
    }
    if (url.includes("/chart-data")) {
      if (options.chartPending) {
        return new Promise<Response>(() => {});
      }
      if (
        options.pendingInstrumentId != null &&
        url.includes(`/instruments/${options.pendingInstrumentId}/chart-data`)
      ) {
        return new Promise<Response>(() => {});
      }
      if (options.chartStatus && options.chartStatus !== 200) {
        return Promise.resolve(jsonResponse({ detail: "Grafik verisi hatası" }, options.chartStatus));
      }
      const sequence = options.chartDataSequence;
      const body = sequence
        ? (sequence[Math.min(chartDataCall, sequence.length - 1)] ?? chartData)
        : chartData;
      chartDataCall += 1;
      return Promise.resolve(jsonResponse(body));
    }
    return Promise.resolve(jsonResponse({}, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderWorkspace() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <ChartWorkspace />
    </QueryClientProvider>,
  );
}

function lastChart() {
  const results = mocks.createChart.mock.results;
  const chart = results[results.length - 1]?.value;
  if (!chart) {
    throw new Error("chart was not created");
  }
  return chart;
}

describe("ChartWorkspace", () => {
  beforeEach(() => {
    mocks.createChart.mockClear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("creates a single v5 chart with autoSize and explicit pane indexes", async () => {
    stubFetch();
    renderWorkspace();

    await waitFor(() => {
      expect(mocks.createChart).toHaveBeenCalledTimes(1);
    });

    const options = mocks.createChart.mock.calls[0]?.[1] as { autoSize?: boolean };
    expect(options?.autoSize).toBe(true);

    const chart = lastChart();
    expect(chart.addSeries).toHaveBeenCalledTimes(15);
    const paneIndexes = chart.addSeries.mock.calls.map((call: unknown[]) => call[2]);
    expect(paneIndexes).toEqual([0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 2, 3, 3, 3]);

    const candle = chart.addSeries.mock.results[0]?.value;
    await waitFor(() => {
      expect(candle?.setData.mock.calls.at(-1)?.[0]).toHaveLength(3);
    });
    const candles = candle?.setData.mock.calls.at(-1)?.[0] as { time: string }[];
    expect(candles[0]?.time).toBe("2024-01-01");
  });

  it("toggles an overlay without recreating the chart", async () => {
    stubFetch();
    renderWorkspace();
    await waitFor(() => {
      expect(mocks.createChart).toHaveBeenCalledTimes(1);
    });

    const chart = lastChart();
    const sma200 = chart.addSeries.mock.results[4]?.value;

    fireEvent.click(screen.getByRole("button", { name: "SMA 200" }));

    expect(sma200?.applyOptions).toHaveBeenLastCalledWith({ visible: true });
    expect(mocks.createChart).toHaveBeenCalledTimes(1);
  });

  it("toggles an RSI pane visibility via the v5 pane API", async () => {
    stubFetch();
    renderWorkspace();
    await waitFor(() => {
      expect(mocks.createChart).toHaveBeenCalledTimes(1);
    });

    const chart = lastChart();
    fireEvent.click(screen.getByRole("button", { name: "RSI (14)" }));

    expect(chart.paneList[2]?.setVisible).toHaveBeenLastCalledWith(false);
  });

  it("does not recreate the chart when the timeframe changes", async () => {
    const fetchMock = stubFetch();
    renderWorkspace();
    await waitFor(() => {
      expect(mocks.createChart).toHaveBeenCalledTimes(1);
    });

    fireEvent.click(await screen.findByRole("button", { name: "Haftalık" }));

    await waitFor(() => {
      const urls = fetchMock.mock.calls.map((call) => String(call[0]));
      expect(urls.some((url) => url.includes("timeframe=1wk"))).toBe(true);
    });
    expect(mocks.createChart).toHaveBeenCalledTimes(1);
  });

  it("requests new data when another instrument is selected", async () => {
    const fetchMock = stubFetch();
    renderWorkspace();
    await waitFor(() => {
      expect(mocks.createChart).toHaveBeenCalledTimes(1);
    });

    fireEvent.change(screen.getByLabelText("Enstrüman"), { target: { value: "2" } });

    await waitFor(() => {
      const urls = fetchMock.mock.calls.map((call) => String(call[0]));
      expect(urls.some((url) => url.includes("/instruments/2/chart-data"))).toBe(true);
    });
    expect(mocks.createChart).toHaveBeenCalledTimes(1);
  });

  it("keeps the selected instrument when the timeframe changes", async () => {
    const fetchMock = stubFetch();
    renderWorkspace();
    await waitFor(() => {
      expect(mocks.createChart).toHaveBeenCalledTimes(1);
    });

    fireEvent.change(screen.getByLabelText("Enstrüman"), { target: { value: "2" } });
    await waitFor(() => {
      const urls = fetchMock.mock.calls.map((call) => String(call[0]));
      expect(urls.some((url) => url.includes("/instruments/2/chart-data"))).toBe(true);
    });

    fireEvent.click(await screen.findByRole("button", { name: "Haftalık" }));

    await waitFor(() => {
      const urls = fetchMock.mock.calls.map((call) => String(call[0]));
      expect(
        urls.some(
          (url) => url.includes("/instruments/2/chart-data") && url.includes("timeframe=1wk"),
        ),
      ).toBe(true);
    });
    expect(mocks.createChart).toHaveBeenCalledTimes(1);
  });

  it("shows a Turkish loading state while chart data is pending", async () => {
    stubFetch({ chartPending: true });
    renderWorkspace();

    expect(await screen.findByText("Grafik verisi yükleniyor...")).toBeInTheDocument();
  });

  it("shows a Turkish empty state when no bars are stored", async () => {
    stubFetch({
      chartData: makeChartData({
        bar_count: 0,
        history_bar_count: 0,
        first_bar_date: null,
        as_of_bar_date: null,
        last_close: null,
        bars: [],
        series: EMPTY_SERIES,
        data_sufficiency: "insufficient",
        warnings: ["no_bars"],
        support_resistance: { supports: [], resistances: [] },
      }),
    });
    renderWorkspace();

    expect(await screen.findByText("Seçili zaman diliminde saklı veri yok")).toBeInTheDocument();
  });

  it("shows a Turkish error state and retry action", async () => {
    stubFetch({ chartStatus: 500 });
    renderWorkspace();

    expect(await screen.findByText("Grafik verisi alınamadı")).toBeInTheDocument();
    expect(screen.getByText("Grafik verisi hatası")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Tekrar dene" })).toBeInTheDocument();
  });

  it("shows the insufficient-data warning while keeping the chart mounted", async () => {
    stubFetch({
      chartData: makeChartData({
        data_sufficiency: "partial",
        warnings: ["insufficient_bars_for_sma_200"],
      }),
    });
    renderWorkspace();

    expect(
      await screen.findByText("Bu zaman dilimi için geçmiş veri kısmi"),
    ).toBeInTheDocument();
    expect(screen.getByTestId("price-chart")).toBeInTheDocument();
  });

  it("renders the last-data date, EOD note and support/resistance zones", async () => {
    stubFetch();
    renderWorkspace();

    expect(await screen.findByText(/Son veri: 03\.01\.2024/)).toBeInTheDocument();
    expect(screen.getByText("End-of-day data may be delayed.")).toBeInTheDocument();
    expect(screen.getByText("Destek bölgeleri")).toBeInTheDocument();
    expect(screen.getByText("Direnç bölgeleri")).toBeInTheDocument();
    expect(screen.getByText(/3 temas/)).toBeInTheDocument();
  });

  it("draws support/resistance zones as candle price lines", async () => {
    stubFetch();
    renderWorkspace();
    await waitFor(() => {
      expect(mocks.createChart).toHaveBeenCalledTimes(1);
    });

    const chart = lastChart();
    const candle = chart.addSeries.mock.results[0]?.value;
    await waitFor(() => {
      expect(candle?.createPriceLine).toHaveBeenCalledTimes(6);
    });
  });

  it("removes old support/resistance price lines when chart data changes", async () => {
    stubFetch({
      chartDataSequence: [makeChartData(), makeChartData({ timeframe: "1wk" })],
    });
    renderWorkspace();
    await waitFor(() => {
      expect(mocks.createChart).toHaveBeenCalledTimes(1);
    });

    const chart = lastChart();
    const candle = chart.addSeries.mock.results[0]?.value;
    await waitFor(() => {
      expect(candle?.createPriceLine).toHaveBeenCalledTimes(6);
    });
    const firstPriceLine = candle?.createPriceLine.mock.results[0]?.value;

    fireEvent.click(await screen.findByRole("button", { name: "Haftalık" }));

    await waitFor(() => {
      expect(candle?.removePriceLine).toHaveBeenCalledTimes(6);
    });
    expect(candle?.removePriceLine).toHaveBeenCalledWith(firstPriceLine);

    await waitFor(() => {
      expect(candle?.createPriceLine).toHaveBeenCalledTimes(12);
    });
    expect(mocks.createChart).toHaveBeenCalledTimes(1);
  });

  it("removes the chart on unmount", async () => {
    stubFetch();
    const { unmount } = renderWorkspace();
    await waitFor(() => {
      expect(mocks.createChart).toHaveBeenCalledTimes(1);
    });

    const chart = lastChart();
    unmount();

    expect(chart.remove).toHaveBeenCalledTimes(1);
  });

  it("renders timeframe options from the API and requests the selected timeframe", async () => {
    const timeframes = [
      makeTimeframe({
        timeframe: "1h",
        label: "1 saat",
        is_intraday: true,
        as_of_bar_timestamp: "2024-01-03T15:30:00-05:00",
      }),
      makeTimeframe(),
      makeTimeframe({ timeframe: "1wk", label: "Haftalık" }),
    ];
    const fetchMock = stubFetch({ timeframesByInstrument: { 1: timeframes, 2: timeframes } });
    renderWorkspace();

    const hourly = await screen.findByRole("button", { name: "1 saat" });
    expect(screen.getByRole("button", { name: "Günlük" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Haftalık" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /4 saat/i })).toBeNull();

    fireEvent.click(hourly);

    await waitFor(() => {
      const urls = fetchMock.mock.calls.map((call) => String(call[0]));
      expect(urls.some((url) => url.includes("chart-data") && url.includes("timeframe=1h"))).toBe(
        true,
      );
    });
  });

  it("updates timeframe options for the selected instrument and avoids unsupported choices", async () => {
    const fetchMock = stubFetch({
      timeframesByInstrument: {
        1: DEFAULT_TIMEFRAMES,
        2: [
          makeTimeframe({
            timeframe: "1h",
            label: "1 saat",
            is_intraday: true,
          }),
          makeTimeframe(),
        ],
      },
    });
    renderWorkspace();
    await screen.findByRole("button", { name: "Haftalık" });

    fireEvent.click(screen.getByRole("button", { name: "Haftalık" }));
    await waitFor(() => {
      const urls = fetchMock.mock.calls.map((call) => String(call[0]));
      expect(urls.some((url) => url.includes("instruments/1/chart-data") && url.includes("timeframe=1wk"))).toBe(
        true,
      );
    });

    fireEvent.change(screen.getByLabelText("Enstrüman"), { target: { value: "2" } });

    expect(await screen.findByRole("button", { name: "1 saat" })).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Haftalık" })).toBeNull();
    });

    await waitFor(() => {
      const urls = fetchMock.mock.calls.map((call) => String(call[0]));
      expect(
        urls.some(
          (url) => url.includes("instruments/2/chart-data") && url.includes("timeframe=1d"),
        ),
      ).toBe(true);
      expect(
        urls.some(
          (url) => url.includes("instruments/2/chart-data") && url.includes("timeframe=1wk"),
        ),
      ).toBe(false);
    });
  });

  it("shows loading, error and empty states for timeframe metadata", async () => {
    stubFetch({ timeframesPending: true });
    const first = renderWorkspace();
    expect(await screen.findByText("Zaman dilimleri yükleniyor...")).toBeInTheDocument();
    first.unmount();
    vi.unstubAllGlobals();

    stubFetch({ timeframesStatus: 500 });
    const second = renderWorkspace();
    expect(await screen.findByText("Zaman dilimleri alınamadı")).toBeInTheDocument();
    expect(screen.getByText("Zaman dilimi hatası")).toBeInTheDocument();
    second.unmount();
    vi.unstubAllGlobals();

    stubFetch({ timeframesByInstrument: { 1: [], 2: [] } });
    renderWorkspace();
    expect(await screen.findByText("Saklı veri bulunan zaman dilimi yok")).toBeInTheDocument();
  });

  it("shows intraday metadata, incomplete-bar warning and exchange-local chart times", async () => {
    const hourlyBars = [
      {
        bar_date: "2024-01-03",
        bar_timestamp: "2024-01-03T14:30:00-05:00",
        open: 100,
        high: 101,
        low: 99,
        close: 100.5,
        volume: 1_000,
        is_complete: true,
      },
      {
        bar_date: "2024-01-03",
        bar_timestamp: "2024-01-03T15:30:00-05:00",
        open: 100.5,
        high: 101.5,
        low: 100,
        close: 101,
        volume: 900,
        is_complete: false,
      },
    ];
    const intraday = makeChartData({
      timeframe: "1h",
      is_intraday: true,
      timezone: "America/New_York",
      bar_count: 2,
      history_bar_count: 2,
      first_bar_date: "2024-01-03",
      first_bar_timestamp: "2024-01-03T14:30:00-05:00",
      as_of_bar_date: "2024-01-03",
      as_of_bar_timestamp: "2024-01-03T15:30:00-05:00",
      last_close: 101,
      data_delay_note: "Intraday data may be delayed and is not a live quote.",
      warnings: ["incomplete_last_bar"],
      bar_scope: "all_stored_bars",
      last_bar_complete: false,
      incomplete_bar_count: 1,
      bars: hourlyBars,
      series: {
        ...SERIES,
        sma_20: [null, 100.8],
        sma_50: [null, 100.7],
        sma_200: [null, null],
        ema_12: [null, 100.9],
        ema_26: [null, 100.8],
        ema_50: [null, null],
        bollinger_upper: [null, 102],
        bollinger_basis: [null, 100.9],
        bollinger_lower: [null, 99.8],
        rsi_14: [null, 54],
        macd_line: [null, 0.3],
        macd_signal: [null, 0.25],
        macd_histogram: [null, 0.05],
      },
    });
    stubFetch({
      timeframesByInstrument: {
        1: [makeTimeframe(), makeTimeframe({ timeframe: "1h", label: "1 saat", is_intraday: true })],
        2: DEFAULT_TIMEFRAMES,
      },
      chartDataSequence: [makeChartData(), intraday],
    });
    renderWorkspace();
    await screen.findByText(/Son veri: 03\.01\.2024/);

    fireEvent.click(screen.getByRole("button", { name: "1 saat" }));

    expect(
      await screen.findByText(/Son bar: 03\.01\.2024 15:30 \(America\/New_York\)/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Son fiyat:/)).toBeInTheDocument();
    expect(screen.queryByText(/Son veri kapanışı/)).toBeNull();
    expect(screen.getByText("Son bar tamamlanmamış")).toBeInTheDocument();
    expect(
      screen.getByText(/Teknik analiz ve AI raporu yalnızca tamamlanmış barları kullanır/),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Intraday data may be delayed and is not a live quote."),
    ).toBeInTheDocument();

    const chart = lastChart();
    const candle = chart.addSeries.mock.results[0]?.value;
    await waitFor(() => {
      const points = candle?.setData.mock.calls.at(-1)?.[0] as { time: number | string }[];
      expect(points).toHaveLength(2);
      expect(points[0]?.time).toBe(Math.floor(Date.parse("2024-01-03T14:30:00-05:00") / 1000));
      expect(points[1]?.time).toBe(Math.floor(Date.parse("2024-01-03T15:30:00-05:00") / 1000));
    });
    const appliedOptions = chart.applyOptions.mock.calls.at(-1)?.[0] as {
      timeScale?: { timeVisible?: boolean };
    };
    expect(appliedOptions.timeScale?.timeVisible).toBe(true);
  });

  it("never displays the previous instrument's payload while the new instrument loads", async () => {
    stubFetch({ pendingInstrumentId: 2 });
    renderWorkspace();
    expect(await screen.findByText(/Son veri: 03\.01\.2024/)).toBeInTheDocument();

    const chart = lastChart();
    const candle = chart.addSeries.mock.results[0]?.value;

    fireEvent.change(screen.getByLabelText("Enstrüman"), { target: { value: "2" } });

    await waitFor(() => {
      expect(screen.queryByText(/Son veri: 03\.01\.2024/)).toBeNull();
      expect(candle?.setData.mock.calls.at(-1)?.[0]).toEqual([]);
    });
    expect(screen.getByText("Grafik verisi yükleniyor...")).toBeInTheDocument();
  });
});
