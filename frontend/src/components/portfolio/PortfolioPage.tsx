import { useState } from "react";
import { useInstruments } from "../../api/instruments";
import {
  SUPPORTED_CURRENCIES,
  portfolioErrorMessage,
  useManualAssets,
  usePortfolioOverview,
  type Currency,
} from "../../api/portfolio";
import { ChartStatus } from "../chart/ChartStatus";
import { AccountsPanel } from "./AccountsPanel";
import { FxRatesPanel } from "./FxRatesPanel";
import { ImportPanel } from "./ImportPanel";
import { ManualAssetsPanel } from "./ManualAssetsPanel";
import { PortfolioAllocationCharts } from "./PortfolioAllocationCharts";
import { PortfolioSummaryCards } from "./PortfolioSummaryCards";
import { PositionsTable } from "./PositionsTable";
import { TransactionsPanel } from "./TransactionsPanel";
import { CURRENCY_LABELS, portfolioWarningLabel } from "./portfolioFormat";

interface PortfolioPageProps {
  onOpenInvestor?: () => void;
}

export function PortfolioPage({ onOpenInvestor }: PortfolioPageProps = {}) {
  const [displayCurrency, setDisplayCurrency] = useState<Currency>("TRY");
  const [selectedManualAssetId, setSelectedManualAssetId] = useState<number | null>(null);

  const overviewQuery = usePortfolioOverview(displayCurrency);
  const instrumentsQuery = useInstruments();
  const manualAssetsQuery = useManualAssets();

  const overview = overviewQuery.data;
  const accounts = overview?.accounts ?? [];
  const instruments = instrumentsQuery.data ?? [];
  const manualAssets = manualAssetsQuery.data ?? [];
  const isEmpty =
    overview != null &&
    overview.accounts.length === 0 &&
    overview.positions.length === 0 &&
    overview.allocation_by_asset.length === 0;

  return (
    <div className="space-y-6" data-testid="portfolio-page">
      <section className="flex flex-wrap items-end justify-between gap-4 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div>
          <h2 className="text-xl font-bold tracking-tight text-slate-900">Portföy Yönetimi</h2>
          <p className="mt-1 max-w-2xl text-sm text-slate-600">
            İşlem defterine dayalı çok para birimli portföy takibi. Pozisyonlar, nakit, maliyet
            tabanı, gerçekleşmiş/gerçekleşmemiş kâr-zarar ve döviz kuru etkisi backend'de
            ağırlıklı ortalama maliyet yöntemiyle hesaplanır; manuel varlıklar piyasa verisine
            zorlanmaz.
          </p>
          {onOpenInvestor ? (
            <button
              type="button"
              onClick={onOpenInvestor}
              className="mt-2 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
            >
              Yatırımcı profili ve karar günlüğü sayfasına git →
            </button>
          ) : null}
        </div>
        <div className="text-right">
          <label
            htmlFor="portfolio-display-currency"
            className="block text-xs font-medium text-slate-600"
          >
            Raporlama Para Birimi
          </label>
          <select
            id="portfolio-display-currency"
            value={displayCurrency}
            onChange={(event) => setDisplayCurrency(event.target.value as Currency)}
            className="mt-1 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm"
          >
            {SUPPORTED_CURRENCIES.map((currency) => (
              <option key={currency} value={currency}>
                {CURRENCY_LABELS[currency] ?? currency}
              </option>
            ))}
          </select>
          {overview ? (
            <p className="mt-2 max-w-xs text-xs text-slate-500" data-testid="portfolio-data-dates">
              Fiyat tarihleri pozisyon bazında, kullanılan FX kurları çift bazında özet kartında
              gösterilir.
            </p>
          ) : null}
        </div>
      </section>

      {overviewQuery.isLoading ? (
        <ChartStatus variant="loading" title="Portföy yükleniyor..." />
      ) : overviewQuery.isError ? (
        <ChartStatus
          variant="error"
          title="Portföy özeti alınamadı"
          message={portfolioErrorMessage(overviewQuery.error)}
          onRetry={() => void overviewQuery.refetch()}
        />
      ) : overview ? (
        <>
          {overview.summary.missing_price_count > 0 ||
          overview.summary.missing_fx_count > 0 ||
          overview.summary.stale_price_count > 0 ||
          overview.summary.stale_fx_pair_count > 0 ? (
            <div
              role="status"
              data-testid="portfolio-missing-data-banner"
              className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
            >
              <p className="font-medium">Eksik veya eski değerleme verisi var</p>
              <p className="mt-1">
                {overview.summary.missing_price_count > 0
                  ? `${overview.summary.missing_price_count} pozisyonun güncel fiyatı yok. `
                  : ""}
                {overview.summary.stale_price_count > 0
                  ? `${overview.summary.stale_price_count} pozisyonun fiyat verisi eski. `
                  : ""}
                {overview.summary.missing_historical_fx_count > 0
                  ? `${overview.summary.missing_historical_fx_count} pozisyon için tarihsel kur eksik. `
                  : ""}
                {overview.summary.missing_current_fx_count > 0
                  ? `${overview.summary.missing_current_fx_count} hesap/pozisyon için güncel kur eksik. `
                  : ""}
                {overview.summary.stale_fx_pair_count > 0
                  ? `${overview.summary.stale_fx_pair_count} kullanılan kur çifti eski. `
                  : ""}
                Eksik veriler tahmin edilmez ve eski veriler güncelmiş gibi gösterilmez; ilgili
                toplamlar hesaplanamaz olarak işaretlenir.
                {overview.summary.warnings.length > 0
                  ? ` Uyarılar: ${overview.summary.warnings
                      .map(portfolioWarningLabel)
                      .join(", ")}.`
                  : ""}
              </p>
            </div>
          ) : null}

          {(overview.summary.pending_import_source_rows ?? 0) > 0 ? (
            <div
              role="status"
              data-testid="portfolio-pending-import-banner"
              className="rounded-lg border border-indigo-200 bg-indigo-50 px-4 py-3 text-sm text-indigo-950"
            >
              <p className="font-medium">Binance kaynak aktarımı tamamlanmadı</p>
              <p className="mt-1">
                {overview.summary.pending_import_source_rows} pending kaynak satırı ledger dışında;
                {(overview.summary.pending_import_position_count ?? 0) > 0
                  ? ` ${overview.summary.pending_import_position_count} pozisyonun doğrulanmış miktarı nihai kaynak bakiyesi değildir.`
                  : " doğrulanmış pozisyon miktarları nihai kaynak bakiyesi değildir."}
                Pending miktarlar maliyet/K-Z hesabına dahil edilmez; ayrı “Pending” sütununda
                gösterilir.
              </p>
            </div>
          ) : null}

          {isEmpty ? (
            <div
              data-testid="portfolio-empty-state"
              className="rounded-lg border border-slate-200 bg-white px-4 py-4 text-sm text-slate-600"
            >
              <p className="font-medium text-slate-800">Portföy boş</p>
              <p className="mt-1">
                Henüz hesap veya işlem yok. Aşağıdan ilk hesabınızı oluşturup para yatırma, alış
                veya manuel varlık kaydı ekleyebilirsiniz. Boş portföy geçerli bir başlangıç
                durumudur.
              </p>
            </div>
          ) : null}

          <PortfolioSummaryCards summary={overview.summary} />

          <PortfolioAllocationCharts
            byAsset={overview.allocation_by_asset}
            byCurrency={overview.allocation_by_currency}
            displayCurrency={overview.display_currency}
          />

          <PositionsTable
            positions={overview.positions}
            displayCurrency={overview.reporting_currency ?? overview.display_currency}
          />

          <div className="grid gap-4">
            <AccountsPanel accounts={accounts} displayCurrency={overview.display_currency} />
            <TransactionsPanel
              accounts={accounts}
              manualAssets={manualAssets}
              instruments={instruments}
            />
            <ImportPanel accounts={accounts} instruments={instruments} />
            <ManualAssetsPanel
              selectedId={selectedManualAssetId}
              onSelect={setSelectedManualAssetId}
            />
            <FxRatesPanel />
          </div>

          {instrumentsQuery.isError ? (
            <p role="alert" className="text-xs text-amber-700">
              Enstrüman listesi alınamadı: {portfolioErrorMessage(instrumentsQuery.error)}
            </p>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
