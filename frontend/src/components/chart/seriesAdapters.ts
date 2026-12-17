import type { Time, UTCTimestamp } from "lightweight-charts";
import type { ChartBar, ChartData, PriceLevelZone } from "../../api/chart";
import { CHART_COLORS } from "./chartOptions";

/**
 * Pure presentation adapters: API payload in, Lightweight Charts point shapes
 * out.  They only re-index and drop warm-up nulls -- no indicator or
 * support/resistance math happens on the client.
 */

export type ChartTimeValue = Time;

export interface CandlePoint {
  time: ChartTimeValue;
  open: number;
  high: number;
  low: number;
  close: number;
}

export interface LinePoint {
  time: ChartTimeValue;
  value: number;
}

export interface ColoredPoint {
  time: ChartTimeValue;
  value: number;
  color: string;
}

export interface ZoneLineSpec {
  price: number;
  color: string;
  title: string;
  lineStyle: "solid" | "dotted";
  /** Only the zone level line carries a title and axis label. */
  showAxisLabel: boolean;
}

/**
 * Convert provider-local intraday timestamps to epoch seconds (UTCTimestamp).
 * Lightweight Charts renders these with our exchange-timezone formatter, so
 * the displayed exchange-local day/hour never shifts.
 */
function epochSeconds(timestamp: string): ChartTimeValue {
  return Math.floor(Date.parse(timestamp) / 1000) as UTCTimestamp;
}

function barTime(bar: ChartBar, isIntraday: boolean): ChartTimeValue {
  if (isIntraday) {
    return epochSeconds(bar.bar_timestamp ?? bar.bar_date);
  }
  return bar.bar_date;
}

export function toCandles(bars: ChartBar[], isIntraday = false): CandlePoint[] {
  return bars.map((bar) => ({
    time: barTime(bar, isIntraday),
    open: bar.open,
    high: bar.high,
    low: bar.low,
    close: bar.close,
  }));
}

/**
 * Fail loudly in development/test when the backend contract is violated.
 * Production keeps the previous defensive behaviour (truncate to the shorter
 * array) so a bad payload cannot crash the whole workspace.
 */
function assertAlignedSeries(
  bars: ChartBar[],
  series: (number | null)[],
  adapter: string,
): void {
  if (bars.length === series.length) {
    return;
  }
  if (import.meta.env.DEV) {
    throw new Error(
      `${adapter}: bars and series must be aligned ` +
        `(received ${bars.length} bars and ${series.length} values)`,
    );
  }
}

export function toLinePoints(
  bars: ChartBar[],
  series: (number | null)[] | undefined,
  isIntraday = false,
): LinePoint[] {
  if (!series) {
    return [];
  }
  assertAlignedSeries(bars, series, "toLinePoints");
  const points: LinePoint[] = [];
  const length = Math.min(bars.length, series.length);
  for (let index = 0; index < length; index += 1) {
    const value = series[index];
    const bar = bars[index];
    if (value == null || bar == null) {
      continue;
    }
    points.push({ time: barTime(bar, isIntraday), value });
  }
  return points;
}

export function toVolumePoints(bars: ChartBar[], isIntraday = false): ColoredPoint[] {
  const points: ColoredPoint[] = [];
  for (const bar of bars) {
    if (bar.volume == null) {
      continue;
    }
    points.push({
      time: barTime(bar, isIntraday),
      value: bar.volume,
      color: bar.close >= bar.open ? CHART_COLORS.volumeUp : CHART_COLORS.volumeDown,
    });
  }
  return points;
}

export function toMacdHistogramPoints(
  bars: ChartBar[],
  series: (number | null)[] | undefined,
  isIntraday = false,
): ColoredPoint[] {
  if (!series) {
    return [];
  }
  assertAlignedSeries(bars, series, "toMacdHistogramPoints");
  const points: ColoredPoint[] = [];
  const length = Math.min(bars.length, series.length);
  for (let index = 0; index < length; index += 1) {
    const value = series[index];
    const bar = bars[index];
    if (value == null || bar == null) {
      continue;
    }
    points.push({
      time: barTime(bar, isIntraday),
      value,
      color: value >= 0 ? CHART_COLORS.macdHistUp : CHART_COLORS.macdHistDown,
    });
  }
  return points;
}

/** Return the last non-null value of a backend series (for the legend only). */
export function lastSeriesValue(series: (number | null)[] | undefined): number | null {
  if (!series) {
    return null;
  }
  for (let index = series.length - 1; index >= 0; index -= 1) {
    const value = series[index];
    if (value != null) {
      return value;
    }
  }
  return null;
}

/**
 * Expand one backend zone into price lines without repeating its label.
 *
 * Only the zone `level` (the mean of the clustered pivot prices) gets the
 * visible title/axis label.  The zone_low/zone_high boundaries are drawn as
 * unlabeled dotted lines so the band stays visible, and are skipped entirely
 * for zero-width (single-touch) zones where all three prices coincide.
 * Boundaries are never invented here; they come from the API.
 */
export function toZoneLines(
  zones: PriceLevelZone[],
  side: "support" | "resistance",
): ZoneLineSpec[] {
  const color = side === "support" ? CHART_COLORS.support : CHART_COLORS.resistance;
  const label = side === "support" ? "Destek" : "Direnç";
  const specs: ZoneLineSpec[] = [];
  zones.forEach((zone, index) => {
    const title = `${label} ${index + 1} · ${zone.touches} temas`;
    if (zone.zone_low < zone.level) {
      specs.push({
        price: zone.zone_low,
        color,
        title: "",
        lineStyle: "dotted",
        showAxisLabel: false,
      });
    }
    specs.push({ price: zone.level, color, title, lineStyle: "solid", showAxisLabel: true });
    if (zone.zone_high > zone.level) {
      specs.push({
        price: zone.zone_high,
        color,
        title: "",
        lineStyle: "dotted",
        showAxisLabel: false,
      });
    }
  });
  return specs;
}

export function buildZoneLines(data: ChartData): ZoneLineSpec[] {
  return [
    ...toZoneLines(data.support_resistance.supports, "support"),
    ...toZoneLines(data.support_resistance.resistances, "resistance"),
  ];
}
