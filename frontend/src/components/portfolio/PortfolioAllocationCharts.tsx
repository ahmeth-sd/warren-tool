import type { AllocationEntry } from "../../api/portfolio";
import { formatMoney, formatPercent } from "./portfolioFormat";

interface PortfolioAllocationChartsProps {
  byAsset: AllocationEntry[];
  byCurrency: AllocationEntry[];
  displayCurrency: string;
}

const BAR_COLORS = [
  "bg-sky-500",
  "bg-emerald-500",
  "bg-amber-500",
  "bg-violet-500",
  "bg-rose-500",
  "bg-cyan-500",
  "bg-orange-500",
  "bg-slate-500",
];

function AllocationList({
  entries,
  displayCurrency,
  testId,
}: {
  entries: AllocationEntry[];
  displayCurrency: string;
  testId: string;
}) {
  if (entries.length === 0) {
    return (
      <p className="text-sm text-slate-500" data-testid={`${testId}-empty`}>
        Dağılım için değerlenebilir pozisyon veya nakit yok.
      </p>
    );
  }
  const anyMissingPercent = entries.every((entry) => entry.percentage == null);
  return (
    <div className="space-y-3" data-testid={testId}>
      {entries.map((entry, index) => {
        const percent = entry.percentage;
        const width = percent == null ? 0 : Math.max(0, Math.min(100, percent));
        const color = BAR_COLORS[index % BAR_COLORS.length];
        return (
          <div key={`${entry.kind}-${entry.label}-${entry.currency ?? ""}`}>
            <div className="flex items-baseline justify-between gap-3 text-sm">
              <span className="font-medium text-slate-800">
                {entry.label}
                {entry.currency ? (
                  <span className="ml-1 text-xs font-normal text-slate-500">
                    ({entry.currency})
                  </span>
                ) : null}
              </span>
              <span className="text-right text-xs text-slate-600">
                {formatMoney(entry.value, displayCurrency)}
                {percent != null ? ` · ${formatPercent(percent)}` : " · %—"}
              </span>
            </div>
            <div className="mt-1 h-2.5 w-full overflow-hidden rounded-full bg-slate-100">
              <div
                className={`h-full rounded-full ${color}`}
                style={{ width: `${width}%` }}
                role="presentation"
              />
            </div>
          </div>
        );
      })}
      {anyMissingPercent ? (
        <p className="text-xs text-amber-700">
          Toplam değer eksik olduğu için yüzdeler hesaplanamıyor; tutarlar görüntüleme para biriminde
          gösteriliyor.
        </p>
      ) : null}
    </div>
  );
}

export function PortfolioAllocationCharts({
  byAsset,
  byCurrency,
  displayCurrency,
}: PortfolioAllocationChartsProps) {
  return (
    <section aria-label="Dağılım" className="grid gap-4 lg:grid-cols-2">
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <h3 className="text-base font-semibold text-slate-900">Varlık Dağılımı</h3>
        <p className="mb-3 mt-1 text-xs text-slate-500">
          Pozisyonlar ve nakit dahil, görüntüleme para birimi ({displayCurrency}) üzerinden.
        </p>
        <AllocationList
          entries={byAsset}
          displayCurrency={displayCurrency}
          testId="allocation-by-asset"
        />
      </div>
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <h3 className="text-base font-semibold text-slate-900">Para Birimi Dağılımı</h3>
        <p className="mb-3 mt-1 text-xs text-slate-500">
          Orijinal para birimine göre varlık ve nakit maruziyeti ({displayCurrency} karşılığı).
        </p>
        <AllocationList
          entries={byCurrency}
          displayCurrency={displayCurrency}
          testId="allocation-by-currency"
        />
      </div>
    </section>
  );
}
