import type { ReactNode } from "react";
import type { PortfolioSummary } from "../../api/portfolio";
import {
  formatMoney,
  formatSignedMoney,
  pnlToneClass,
  portfolioWarningLabel,
} from "./portfolioFormat";

interface PortfolioSummaryCardsProps {
  summary: PortfolioSummary;
}

function SummaryCard({
  title,
  children,
  tone = "default",
  testId,
}: {
  title: string;
  children: ReactNode;
  tone?: "default" | "warning";
  testId?: string;
}) {
  return (
    <div
      data-testid={testId}
      className={`rounded-xl border p-4 shadow-sm ${
        tone === "warning" ? "border-amber-200 bg-amber-50" : "border-slate-200 bg-white"
      }`}
    >
      <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{title}</p>
      <div className="mt-2 text-sm text-slate-800">{children}</div>
    </div>
  );
}

function PnlValue({
  value,
  currency,
}: {
  value: number | null;
  currency: string;
}) {
  return (
    <span className={`font-semibold ${pnlToneClass(value)}`}>
      {formatSignedMoney(value, currency)}
    </span>
  );
}

export function PortfolioSummaryCards({ summary }: PortfolioSummaryCardsProps) {
  const currency = summary.display_currency;
  const hasMissingData =
    summary.missing_price_count > 0 ||
    summary.missing_fx_count > 0 ||
    summary.warnings.length > 0;

  return (
    <section aria-label="Portföy özeti" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
      <SummaryCard title="Toplam Değer" testId="summary-total-value">
        <p className="text-2xl font-semibold text-slate-900">
          {formatMoney(summary.total_value, currency)}
        </p>
        {summary.total_value == null ? (
          <p className="mt-1 text-xs text-amber-700">
            Eksik fiyat veya döviz kuru nedeniyle toplam değer hesaplanamıyor; eksik veriler tahmin
            edilmez.
          </p>
        ) : null}
        <dl className="mt-3 space-y-1 text-xs">
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Pozisyonlar</dt>
            <dd className="font-medium">
              {formatMoney(summary.total_positions_value, currency)}
            </dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Nakit</dt>
            <dd className="font-medium">{formatMoney(summary.total_cash_value, currency)}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Pozisyon / Hesap</dt>
            <dd className="font-medium">
              {summary.position_count} / {summary.account_count}
            </dd>
          </div>
        </dl>
      </SummaryCard>

      <SummaryCard title="Toplam Maliyet" testId="summary-total-cost">
        <p className="text-2xl font-semibold text-slate-900">
          {formatMoney(summary.total_cost_basis, currency)}
        </p>
        <p className="mt-1 text-xs text-slate-500">
          Ağırlıklı ortalama maliyet yöntemi; işlem anındaki kurlarla hesaplanan maliyet tabanı
          bugünkü kura çevrilir.
        </p>
      </SummaryCard>

      <SummaryCard title="Gerçekleşmemiş K/Z" testId="summary-unrealized">
        <p className="text-2xl">
          <PnlValue value={summary.unrealized_pnl} currency={currency} />
        </p>
        <dl className="mt-3 space-y-1 text-xs">
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Fiyat etkisi</dt>
            <dd>
              <PnlValue value={summary.unrealized_price_effect} currency={currency} />
            </dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Kur etkisi</dt>
            <dd>
              <PnlValue value={summary.unrealized_fx_effect} currency={currency} />
            </dd>
          </div>
        </dl>
      </SummaryCard>

      <SummaryCard title="Gerçekleşmiş K/Z" testId="summary-realized">
        <p className="text-2xl">
          <PnlValue value={summary.realized_pnl} currency={currency} />
        </p>
        <dl className="mt-3 space-y-1 text-xs">
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Fiyat etkisi (satış kuruyla)</dt>
            <dd>
              <PnlValue value={summary.realized_price_effect} currency={currency} />
            </dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Kur etkisi</dt>
            <dd>
              <PnlValue value={summary.realized_fx_effect} currency={currency} />
            </dd>
          </div>
        </dl>
      </SummaryCard>

      <SummaryCard title="Nakit, Temettü ve Ücretler" testId="summary-cash">
        <dl className="space-y-1 text-xs">
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Toplam nakit ({currency})</dt>
            <dd className="font-medium">{formatMoney(summary.total_cash_value, currency)}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Net temettü geliri</dt>
            <dd className="font-medium">{formatMoney(summary.dividend_income, currency)}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Toplam ücret ve komisyon</dt>
            <dd className="font-medium">{formatMoney(summary.fees, currency)}</dd>
          </div>
        </dl>
      </SummaryCard>

      <SummaryCard
        title="Veri Kalitesi"
        tone={hasMissingData ? "warning" : "default"}
        testId="summary-data-quality"
      >
        <p className="text-2xl font-semibold text-slate-900">
          {summary.missing_price_count + summary.missing_fx_count}
        </p>
        <p className="mt-1 text-xs text-slate-600">
          fiyatı veya kuru eksik olduğu için değerlenemeyen kayıt
        </p>
        <dl className="mt-2 space-y-1 text-xs">
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Fiyatı eksik pozisyon</dt>
            <dd className="font-medium">{summary.missing_price_count}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Kuru eksik pozisyon/hesap</dt>
            <dd className="font-medium">{summary.missing_fx_count}</dd>
          </div>
        </dl>
        {summary.warnings.length > 0 ? (
          <p className="mt-2 text-xs font-medium text-amber-800">
            {summary.warnings.map(portfolioWarningLabel).join(" · ")}
          </p>
        ) : (
          <p className="mt-2 text-xs text-slate-500">Tüm değerlemeler için veri mevcut.</p>
        )}
      </SummaryCard>
    </section>
  );
}
