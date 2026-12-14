import { ColorType, CrosshairMode, LineStyle } from "lightweight-charts";

export const CHART_COLORS = {
  background: "#ffffff",
  text: "#334155",
  grid: "#e2e8f0",
  border: "#cbd5e1",
  candleUp: "#16a34a",
  candleDown: "#dc2626",
  volumeUp: "rgba(22, 163, 74, 0.45)",
  volumeDown: "rgba(220, 38, 38, 0.45)",
  sma20: "#2563eb",
  sma50: "#f59e0b",
  sma200: "#7c3aed",
  ema12: "#0891b2",
  ema26: "#db2777",
  ema50: "#65a30d",
  bollinger: "#94a3b8",
  rsi: "#7c3aed",
  macdLine: "#2563eb",
  macdSignal: "#f59e0b",
  macdHistUp: "#16a34a",
  macdHistDown: "#dc2626",
  reference: "#94a3b8",
  support: "#16a34a",
  resistance: "#dc2626",
} as const;

export const ZONE_LINE_STYLE = {
  solid: LineStyle.Solid,
  dotted: LineStyle.Dotted,
} as const;

/** Chart-level options shared by the single multi-pane chart instance. */
export function buildChartOptions() {
  return {
    autoSize: true,
    layout: {
      background: { type: ColorType.Solid, color: CHART_COLORS.background },
      textColor: CHART_COLORS.text,
      panes: {
        separatorColor: CHART_COLORS.border,
        separatorHoverColor: CHART_COLORS.grid,
        enableResize: true,
      },
    },
    grid: {
      vertLines: { color: CHART_COLORS.grid },
      horzLines: { color: CHART_COLORS.grid },
    },
    crosshair: {
      mode: CrosshairMode.Normal,
    },
    rightPriceScale: {
      borderColor: CHART_COLORS.border,
    },
    timeScale: {
      borderColor: CHART_COLORS.border,
      timeVisible: false,
      secondsVisible: false,
    },
    localization: {
      locale: "tr-TR",
    },
  };
}
