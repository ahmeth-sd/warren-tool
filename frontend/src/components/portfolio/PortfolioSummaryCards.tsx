import type { ReactNode } from "react";
import type { PortfolioSummary } from "../../api/portfolio";
import {
  formatMoney,
  formatPercent,
  formatPortfolioDate,
  formatRate,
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
  const currency = summary.reporting_currency ?? summary.display_currency;
  const hasMissingData =
    summary.missing_price_count > 0 ||
    summary.missing_fx_count > 0 ||
    summary.stale_price_count > 0 ||
    summary.stale_fx_pair_count > 0 ||
    summary.warnings.length > 0;
  const cashBalances = summary.cash_balances ?? [];
  const usedFxRates = summary.used_fx_rates ?? [];

  return (
    <section aria-label="Portföy özeti" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
      <SummaryCard title="Toplam Piyasa Değeri" testId="summary-total-value">
        <p className="text-2xl font-semibold text-slate-900">
          {formatMoney(summary.total_value_reporting, currency)}
        </p>
        {summary.total_value_reporting == null ? (
          <p className="mt-1 text-xs text-amber-700">
            Eksik fiyat veya döviz kuru nedeniyle toplam değer hesaplanamıyor; eksik veriler tahmin
            edilmez. Aşağıdaki kısmi tutar tüm portföy değildir.
          </p>
        ) : null}
        {summary.total_value_reporting == null &&
        summary.partial_total_value_reporting != null ? (
          <div
            className="mt-2 rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-900"
            data-testid="summary-partial-total"
          >
            <div className="flex justify-between gap-3">
              <span>Bilinen kısmi değer (tüm portföy değildir)</span>
              <span className="font-semibold">
                {formatMoney(summary.partial_total_value_reporting, currency)}
              </span>
            </div>
            <p className="mt-1">
              {summary.unvalued_position_count} pozisyon değerlenemedi; bu tutar yalnızca fiyatı
              bilinen pozisyonlar ve nakitten oluşur.
            </p>
          </div>
        ) : null}
        <dl className="mt-3 space-y-1 text-xs">
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Pozisyonlar</dt>
            <dd className="font-medium">
              {formatMoney(summary.total_positions_value_reporting, currency)}
            </dd>
          </div>
          {summary.total_value_reporting == null ? (
            <div className="flex justify-between gap-3">
              <dt className="text-slate-500">Değerlenen pozisyonlar</dt>
              <dd className="font-medium">
                {formatMoney(summary.valued_positions_value_reporting, currency)}
              </dd>
            </div>
          ) : null}
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Nakit</dt>
            <dd className="font-medium">
              {formatMoney(summary.total_cash_value_reporting, currency)}
            </dd>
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
          {formatMoney(summary.total_cost_basis_reporting, currency)}
        </p>
        <p className="mt-1 text-xs text-slate-500">
          Ağırlıklı ortalama maliyet yöntemi; maliyet tabanı işlem anındaki kurlarla raporlama para
          biriminde korunur.
        </p>
      </SummaryCard>

      <SummaryCard title="Gerçekleşmemiş K/Z" testId="summary-unrealized">
        <p className="text-2xl">
          <PnlValue value={summary.unrealized_pnl_reporting} currency={currency} />
        </p>
        <dl className="mt-3 space-y-1 text-xs">
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Gerçekleşmemiş Pozisyon Getirisi</dt>
            <dd className="font-medium">{formatPercent(summary.return_pct_reporting)}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Fiyat etkisi</dt>
            <dd>
              <PnlValue value={summary.unrealized_price_effect_reporting} currency={currency} />
            </dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Kur etkisi</dt>
            <dd>
              <PnlValue value={summary.unrealized_fx_effect_reporting} currency={currency} />
            </dd>
          </div>
        </dl>
      </SummaryCard>

      <SummaryCard title="Gerçekleşmiş K/Z" testId="summary-realized">
        <p className="text-2xl">
          <PnlValue value={summary.realized_pnl_reporting} currency={currency} />
        </p>
        <dl className="mt-3 space-y-1 text-xs">
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Fiyat etkisi (satış kuruyla)</dt>
            <dd>
              <PnlValue value={summary.realized_price_effect_reporting} currency={currency} />
            </dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Kur etkisi</dt>
            <dd>
              <PnlValue value={summary.realized_fx_effect_reporting} currency={currency} />
            </dd>
          </div>
        </dl>
      </SummaryCard>

      <SummaryCard title="Nakit, Temettü ve Ücretler" testId="summary-cash">
        <dl className="space-y-1 text-xs">
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Toplam nakit ({currency})</dt>
            <dd className="font-medium">
              {formatMoney(summary.total_cash_value_reporting, currency)}
            </dd>
          </div>
          {cashBalances.map((balance) => (
            <div key={balance.currency} className="flex justify-between gap-3">
              <dt className="text-slate-500">Nakit ({balance.currency})</dt>
              <dd className="font-medium">
                {formatMoney(balance.cash_balance, balance.currency)}
                <span className="ml-1 text-slate-500">
                  ({formatMoney(balance.cash_balance_reporting, currency)})
                </span>
              </dd>
            </div>
          ))}
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Net temettü geliri</dt>
            <dd className="font-medium">
              {formatMoney(summary.dividend_income, summary.display_currency)}
            </dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Toplam ücret ve komisyon</dt>
            <dd className="font-medium">{formatMoney(summary.fees, summary.display_currency)}</dd>
          </div>
        </dl>
      </SummaryCard>

      <SummaryCard title="Ödül Geliri (nakit dışı)" testId="summary-reward-income">
        {summary.reward_income_reporting == null ? (
          <p className="text-2xl font-semibold text-slate-400" data-testid="reward-income-missing">
            —
          </p>
        ) : (
          <p className="text-2xl font-semibold text-slate-900">
            {formatMoney(summary.reward_income_reporting, currency)}
          </p>
        )}
        <p className="mt-1 text-xs text-slate-500">
          Nakit, piyasa değeri, K/Z veya getiri yüzdesine dahil edilmez. Eksik döviz kuru
          tahmin edilmediğinde değer gösterilmez.
        </p>
        {summary.reward_income_reporting == null ? (
          <p className="mt-2 text-xs text-amber-700">
            Eksik döviz kuru nedeniyle ödül geliri hesaplanamıyor; eksik veriler tahmin edilmez.
          </p>
        ) : null}
      </SummaryCard>

      <SummaryCard
        title="Veri Kalitesi"
        tone={hasMissingData ? "warning" : "default"}
        testId="summary-data-quality"
      >
        <p className="text-2xl font-semibold text-slate-900">
          {summary.missing_price_count +
            summary.missing_historical_fx_count +
            summary.missing_current_fx_count +
            summary.stale_price_count +
            summary.stale_fx_pair_count}
        </p>
        <p className="mt-1 text-xs text-slate-600">
          eksik veya eski fiyat/kur nedeniyle dikkat gerektiren kayıt
        </p>
        <dl className="mt-2 space-y-1 text-xs">
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Fiyatı eksik pozisyon</dt>
            <dd className="font-medium">{summary.missing_price_count}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Fiyatı eski pozisyon</dt>
            <dd className="font-medium">{summary.stale_price_count}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Tarihsel kuru eksik pozisyon</dt>
            <dd className="font-medium">{summary.missing_historical_fx_count}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Güncel kuru eksik pozisyon/hesap</dt>
            <dd className="font-medium">{summary.missing_current_fx_count}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-slate-500">Eski kullanılan kur çifti</dt>
            <dd className="font-medium">{summary.stale_fx_pair_count}</dd>
          </div>
        </dl>
        {summary.warnings.length > 0 ? (
          <p className="mt-2 text-xs font-medium text-amber-800">
            {summary.warnings.map(portfolioWarningLabel).join(" · ")}
          </p>
        ) : (
          <p className="mt-2 text-xs text-slate-500">Tüm değerlemeler için güncel veri mevcut.</p>
        )}
      </SummaryCard>

      <SummaryCard title="Kullanılan FX Kurları" testId="summary-used-fx">
        {usedFxRates.length === 0 ? (
          <p className="text-xs text-slate-500">
            Farklı para birimi dönüşümü gerekmiyor; kur kullanılmadı.
          </p>
        ) : (
          <dl className="space-y-2 text-xs">
            {usedFxRates.map((fx) => (
              <div
                key={`${fx.base_currency}-${fx.quote_currency}`}
                className="flex flex-wrap items-center justify-between gap-2"
                data-testid={`used-fx-${fx.base_currency}-${fx.quote_currency}`}
              >
                <dt className="font-medium text-slate-700">
                  {fx.base_currency}/{fx.quote_currency}
                  <span className="ml-1 font-normal text-slate-500">
                    {formatRate(fx.rate)}
                  </span>
                </dt>
                <dd className="flex items-center gap-2">
                  <span className="text-slate-600">
                    Kur tarihi: {formatPortfolioDate(fx.as_of_date)}
                  </span>
                  {fx.stale ? (
                    <span
                      className="inline-flex rounded-full border border-amber-300 bg-amber-50 px-2 py-0.5 font-medium text-amber-800"
                      data-testid={`stale-fx-${fx.base_currency}-${fx.quote_currency}`}
                    >
                      Eski veri ({fx.age_days} gün)
                    </span>
                  ) : (
                    <span className="inline-flex rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 font-medium text-emerald-700">
                      Güncel
                    </span>
                  )}
                </dd>
              </div>
            ))}
          </dl>
        )}
      </SummaryCard>
    </section>
  );
}
