import { formatIsoDateTime } from "../chart/timeFormat";
import type { DataStatus, TrendClassification } from "../../api/dashboard";

export const TREND_LABELS: Record<TrendClassification, string> = {
  positive: "Olumlu",
  neutral: "Nötr",
  negative: "Olumsuz",
  insufficient_data: "Yetersiz veri",
};

export const DATA_STATUS_LABELS: Record<DataStatus, string> = {
  current: "Güncel",
  partial: "Kısmi veri",
  stale: "Eski veri",
  missing: "Veri yok",
  error: "Veri hatası",
};

export const WARNING_LABELS: Record<string, string> = {
  missing_daily_data: "Günlük veri yok",
  missing_weekly_data: "Haftalık veri yok",
  stale_daily_data: "Günlük veri eski",
  stale_weekly_data: "Haftalık veri eski",
  partial_daily_data: "Günlük veri kısmi",
  partial_weekly_data: "Haftalık veri kısmi",
  invalid_daily_data: "Günlük veri bozuk",
  invalid_weekly_data: "Haftalık veri bozuk",
  incomplete_daily_bars_excluded: "Tamamlanmamış günlük bar dışlandı",
  incomplete_weekly_bars_excluded: "Tamamlanmamış haftalık bar dışlandı",
  sync_failed_1d: "Günlük senkronizasyon başarısız",
  sync_failed_1wk: "Haftalık senkronizasyon başarısız",
};

export function warningLabel(code: string): string {
  return WARNING_LABELS[code] ?? code;
}

export function formatDate(iso: string | null | undefined): string {
  return formatIsoDateTime(iso) ?? "—";
}

export function formatDateTime(iso: string | null | undefined): string {
  return formatIsoDateTime(iso) ?? "—";
}

export function formatMoney(value: number | null | undefined, currency: string): string {
  if (value == null) {
    return "—";
  }
  try {
    return new Intl.NumberFormat("tr-TR", {
      style: "currency",
      currency,
      maximumFractionDigits: 2,
    }).format(value);
  } catch {
    return value.toFixed(2);
  }
}

export function formatNumber(value: number | null | undefined, digits = 2): string {
  if (value == null) {
    return "—";
  }
  return new Intl.NumberFormat("tr-TR", {
    maximumFractionDigits: digits,
  }).format(value);
}
