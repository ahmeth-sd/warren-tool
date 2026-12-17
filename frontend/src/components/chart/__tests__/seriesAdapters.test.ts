import { describe, expect, it } from "vitest";
import type { ChartBar, PriceLevelZone } from "../../../api/chart";
import { CHART_COLORS } from "../chartOptions";
import {
  buildZoneLines,
  lastSeriesValue,
  toCandles,
  toLinePoints,
  toMacdHistogramPoints,
  toVolumePoints,
  toZoneLines,
} from "../seriesAdapters";

const BARS: ChartBar[] = [
  {
    bar_date: "2024-01-01",
    open: 100,
    high: 101,
    low: 99,
    close: 100.5,
    volume: 1_000,
  },
  {
    bar_date: "2024-01-02",
    open: 101,
    high: 102,
    low: 100,
    close: 101.5,
    volume: null,
  },
  {
    bar_date: "2024-01-03",
    open: 100.5,
    high: 101.5,
    low: 99.5,
    close: 100.2,
    volume: 900,
  },
];

const SUPPORT: PriceLevelZone = {
  zone_low: 98,
  zone_high: 100,
  level: 99,
  touches: 3,
  strength: 3,
  last_touch_date: "2023-12-20",
};

describe("seriesAdapters", () => {
  it("maps backend bars to candlestick points without changing values", () => {
    expect(toCandles(BARS)).toEqual([
      { time: "2024-01-01", open: 100, high: 101, low: 99, close: 100.5 },
      { time: "2024-01-02", open: 101, high: 102, low: 100, close: 101.5 },
      { time: "2024-01-03", open: 100.5, high: 101.5, low: 99.5, close: 100.2 },
    ]);
  });

  it("aligns line series with bar dates and drops warm-up nulls", () => {
    const points = toLinePoints(BARS, [null, 101.2, null]);

    expect(points).toEqual([{ time: "2024-01-02", value: 101.2 }]);
  });

  it("rejects misaligned line series in development and test", () => {
    expect(() => toLinePoints(BARS, [1, 2])).toThrow(/bars and series must be aligned/);
  });

  it("rejects misaligned MACD histogram series in development and test", () => {
    expect(() => toMacdHistogramPoints(BARS, [0.4, 0.2])).toThrow(
      /bars and series must be aligned/,
    );
  });

  it("skips bars without volume and colors volume by candle direction", () => {
    const points = toVolumePoints(BARS);

    expect(points).toEqual([
      { time: "2024-01-01", value: 1_000, color: CHART_COLORS.volumeUp },
      { time: "2024-01-03", value: 900, color: CHART_COLORS.volumeDown },
    ]);
  });

  it("colors MACD histogram by sign and drops nulls", () => {
    const points = toMacdHistogramPoints(BARS, [0.4, null, -0.2]);

    expect(points).toEqual([
      { time: "2024-01-01", value: 0.4, color: CHART_COLORS.macdHistUp },
      { time: "2024-01-03", value: -0.2, color: CHART_COLORS.macdHistDown },
    ]);
  });

  it("expands a zone into low/level/high lines without inventing levels", () => {
    const specs = toZoneLines([SUPPORT], "support");

    expect(specs.map((spec) => spec.price)).toEqual([98, 99, 100]);
    expect(specs.map((spec) => spec.lineStyle)).toEqual(["dotted", "solid", "dotted"]);
    expect(specs.every((spec) => spec.color === CHART_COLORS.support)).toBe(true);
    // Only the level line carries the visible label; boundaries stay unlabeled.
    expect(specs.map((spec) => spec.title)).toEqual([
      "",
      expect.stringContaining("Destek 1"),
      "",
    ]);
    expect(specs[1]?.title).toContain("3 temas");
    expect(specs.map((spec) => spec.showAxisLabel)).toEqual([false, true, false]);
  });

  it("draws a single labeled line for zero-width zones", () => {
    const specs = toZoneLines(
      [{ zone_low: 99, zone_high: 99, level: 99, touches: 1, strength: 1, last_touch_date: "2024-01-02" }],
      "support",
    );

    expect(specs).toHaveLength(1);
    expect(specs[0]?.price).toBe(99);
    expect(specs[0]?.title).toContain("Destek 1");
    expect(specs[0]?.title).toContain("1 temas");
  });

  it("builds support and resistance lines from a full chart payload", () => {
    const specs = buildZoneLines({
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
      data_delay_note: null,
      data_sufficiency: "sufficient",
      warnings: [],
      bars: BARS,
      series: {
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
      },
      support_resistance: { supports: [SUPPORT], resistances: [] },
    });

    expect(specs).toHaveLength(3);
    expect(specs[0]?.color).toBe(CHART_COLORS.support);
  });

  it("returns the last non-null series value for the legend", () => {
    expect(lastSeriesValue([null, 1, null, 2, null])).toBe(2);
    expect(lastSeriesValue([null, null])).toBeNull();
    expect(lastSeriesValue(undefined)).toBeNull();
  });

  it("uses provider epoch seconds for intraday bars without altering OHLCV", () => {
    const intradayBars: ChartBar[] = [
      {
        ...BARS[0]!,
        bar_timestamp: "2024-01-03T14:30:00-05:00",
        is_complete: true,
      },
      {
        ...BARS[1]!,
        bar_timestamp: "2024-01-03T15:30:00-05:00",
        is_complete: false,
      },
    ];
    const expected0 = Math.floor(Date.parse("2024-01-03T14:30:00-05:00") / 1000);
    const expected1 = Math.floor(Date.parse("2024-01-03T15:30:00-05:00") / 1000);

    expect(toCandles(intradayBars, true)).toEqual([
      { time: expected0, open: 100, high: 101, low: 99, close: 100.5 },
      { time: expected1, open: 101, high: 102, low: 100, close: 101.5 },
    ]);
    expect(toLinePoints(intradayBars, [null, 101.2], true)).toEqual([
      { time: expected1, value: 101.2 },
    ]);
    expect(toVolumePoints(intradayBars, true)[0]?.time).toBe(expected0);
    expect(toMacdHistogramPoints(intradayBars, [0.4, -0.2], true).map((p) => p.time)).toEqual([
      expected0,
      expected1,
    ]);
  });
});
