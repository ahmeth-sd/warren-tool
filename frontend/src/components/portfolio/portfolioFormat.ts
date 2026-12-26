import type {
  ManualAssetType,
  PortfolioPosition,
  TransactionType,
} from "../../api/portfolio";
import { formatIsoDateTime } from "../chart/timeFormat";

export const CURRENCY_LABELS: Record<string, string> = {
  TRY: "Türk Lirası (TRY)",
  USD: "ABD Doları (USD)",
  EUR: "Euro (EUR)",
};

export const TRANSACTION_TYPE_LABELS: Record<TransactionType, string> = {
  BUY: "Alış",
  SELL: "Satış",
  DEPOSIT: "Para Yatırma",
  WITHDRAWAL: "Para Çekme",
  FEE: "Ücret",
  DIVIDEND: "Temettü",
  TRANSFER: "Hesaplar Arası Transfer",
};

export const ACCOUNT_TYPE_LABELS: Record<string, string> = {
  broker: "Broker",
  bank: "Banka",
  crypto: "Kripto",
  manual: "Manuel",
  other: "Diğer",
};

export const MANUAL_ASSET_TYPE_LABELS: Record<string, string> = {
  gold: "Altın",
  ppf: "PPF",
  other: "Diğer",
};

export const ASSET_KIND_LABELS: Record<string, string> = {
  instrument: "Enstrüman",
  manual_asset: "Manuel Varlık",
  cash: "Nakit",
};

export const PORTFOLIO_WARNING_LABELS: Record<string, string> = {
  missing_price: "Fiyat verisi yok",
  missing_fx: "Döviz kuru yok",
  missing_historical_fx: "Geçmiş işlem tarihi için kur yok",
  missing_current_fx: "Güncel değerleme için kur yok",
  stale_price: "Fiyat verisi güncel değil",
  stale_fx: "Döviz kuru güncel değil",
  unknown_cost_basis: "Maliyet tabanı bilinmiyor (açılış)",
};

export const TRANSACTION_TYPE_OPTIONS: {
  value: TransactionType;
  label: string;
}[] = (Object.keys(TRANSACTION_TYPE_LABELS) as TransactionType[]).map((value) => ({
  value,
  label: TRANSACTION_TYPE_LABELS[value],
}));

export const CASH_ONLY_TRANSACTION_TYPES: ReadonlySet<TransactionType> = new Set([
  "DEPOSIT",
  "WITHDRAWAL",
  "FEE",
]);

export const ASSET_REQUIRED_TRANSACTION_TYPES: ReadonlySet<TransactionType> = new Set([
  "BUY",
  "SELL",
]);

export const FEE_ALLOWED_TRANSACTION_TYPES: ReadonlySet<TransactionType> = new Set([
  "BUY",
  "SELL",
  "DIVIDEND",
]);

export function portfolioWarningLabel(code: string): string {
  return PORTFOLIO_WARNING_LABELS[code] ?? code;
}

export function formatPortfolioDate(iso: string | null | undefined): string {
  return formatIsoDateTime(iso) ?? "—";
}

export function formatPortfolioDateTime(iso: string | null | undefined): string {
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
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(value);
  } catch {
    return `${currency} ${value.toFixed(2)}`;
  }
}

export function formatSignedMoney(
  value: number | null | undefined,
  currency: string,
): string {
  if (value == null) {
    return "—";
  }
  const absolute = formatMoney(Math.abs(value), currency);
  if (value > 0) {
    return `+${absolute}`;
  }
  if (value < 0) {
    return `-${absolute}`;
  }
  return absolute;
}

export function pnlToneClass(value: number | null | undefined): string {
  if (value == null || value === 0) {
    return "text-slate-600";
  }
  return value > 0 ? "text-emerald-700" : "text-rose-700";
}

export function formatQuantity(value: number | null | undefined): string {
  if (value == null) {
    return "—";
  }
  return new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 8 }).format(value);
}

export function formatPercent(value: number | null | undefined): string {
  if (value == null) {
    return "—";
  }
  return `${new Intl.NumberFormat("tr-TR", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(value)}%`;
}

export function formatRate(value: number | null | undefined): string {
  if (value == null) {
    return "—";
  }
  return new Intl.NumberFormat("tr-TR", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 6,
  }).format(value);
}

export function manualAssetTypeLabel(value: string): string {
  return MANUAL_ASSET_TYPE_LABELS[value] ?? value;
}

export function accountTypeLabel(value: string): string {
  return ACCOUNT_TYPE_LABELS[value] ?? value;
}

export function assetKindLabel(value: string): string {
  return ASSET_KIND_LABELS[value] ?? value;
}

export function positionWarnings(position: PortfolioPosition): string[] {
  return position.warnings.map(portfolioWarningLabel);
}

export function manualAssetTypeOptions(): { value: ManualAssetType; label: string }[] {
  return (Object.keys(MANUAL_ASSET_TYPE_LABELS) as ManualAssetType[]).map((value) => ({
    value,
    label: MANUAL_ASSET_TYPE_LABELS[value] ?? value,
  }));
}
