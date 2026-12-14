import type { ChartVisibility } from "./usePriceChart";

export type VisibilityKey = keyof ChartVisibility;

export const OVERLAY_TOGGLES: { key: VisibilityKey; label: string }[] = [
  { key: "sma20", label: "SMA 20" },
  { key: "sma50", label: "SMA 50" },
  { key: "sma200", label: "SMA 200" },
  { key: "ema12", label: "EMA 12" },
  { key: "ema26", label: "EMA 26" },
  { key: "ema50", label: "EMA 50" },
  { key: "bollinger", label: "Bollinger" },
  { key: "supportResistance", label: "Destek/Direnç" },
];

export const PANE_TOGGLES: { key: VisibilityKey; label: string }[] = [
  { key: "rsi", label: "RSI (14)" },
  { key: "macd", label: "MACD (12/26/9)" },
];
