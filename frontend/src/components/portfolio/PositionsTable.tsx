import type { PortfolioPosition } from "../../api/portfolio";
import {
  assetKindLabel,
  formatMoney,
  formatPortfolioDate,
  formatQuantity,
  formatSignedMoney,
  manualAssetTypeLabel,
  pnlToneClass,
  portfolioWarningLabel,
} from "./portfolioFormat";

interface PositionsTableProps {
  positions: PortfolioPosition[];
  displayCurrency: string;
}

function ValueWithDisplay({
  original,
  display,
  currency,
  displayCurrency,
  signed = false,
}: {
  original: number | null;
  display: number | null;
  currency: string;
  displayCurrency: string;
  signed?: boolean;
}) {
  if (original == null) {
    return <span className="text-slate-500">—</span>;
  }
  const formatter = signed ? formatSignedMoney : formatMoney;
  return (
    <div>
      <div className={`font-medium ${signed ? pnlToneClass(original) : "text-slate-800"}`}>
        {formatter(original, currency)}
      </div>
      <div className="text-xs text-slate-500">
        {display == null
          ? "Görüntüleme kuru yok"
          : formatter(display, displayCurrency)}
      </div>
    </div>
  );
}

function DisplayOnlySigned({
  value,
  currency,
}: {
  value: number | null;
  currency: string;
}) {
  if (value == null) {
    return <span className="text-slate-500">—</span>;
  }
  return (
    <span className={`font-medium ${pnlToneClass(value)}`}>
      {formatSignedMoney(value, currency)}
    </span>
  );
}

export function PositionsTable({ positions, displayCurrency }: PositionsTableProps) {
  return (
    <section aria-label="Pozisyonlar" className="rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="border-b border-slate-200 px-4 py-3">
        <h3 className="text-base font-semibold text-slate-900">Pozisyonlar</h3>
        <p className="mt-0.5 text-xs text-slate-500">
          Orijinal para birimi tutarları ve {displayCurrency} karşılıkları birlikte gösterilir.
          Gerçekleşmemiş K/Z fiyat ve kur etkisi olarak ayrıştırılır; eksik veriler tahmin edilmez.
        </p>
      </div>
      {positions.length === 0 ? (
        <p className="px-4 py-6 text-sm text-slate-500" data-testid="positions-empty">
          Açık pozisyon yok. Alış işlemi ekleyerek pozisyon oluşturabilirsiniz.
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-2 font-medium">Varlık</th>
                <th className="px-4 py-2 text-right font-medium">Miktar</th>
                <th className="px-4 py-2 text-right font-medium">Ort. Maliyet</th>
                <th className="px-4 py-2 text-right font-medium">Güncel Fiyat</th>
                <th className="px-4 py-2 text-right font-medium">Piyasa Değeri</th>
                <th className="px-4 py-2 text-right font-medium">Maliyet Tabanı</th>
                <th className="px-4 py-2 text-right font-medium">Gerçekleşmemiş K/Z</th>
                <th className="px-4 py-2 text-right font-medium">Fiyat Etkisi</th>
                <th className="px-4 py-2 text-right font-medium">Kur Etkisi</th>
                <th className="px-4 py-2 text-right font-medium">Gerçekleşmiş K/Z</th>
                <th className="px-4 py-2 text-right font-medium">Temettü</th>
                <th className="px-4 py-2 text-right font-medium">Ücret</th>
                <th className="px-4 py-2 font-medium">Uyarılar</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {positions.map((position) => {
                const detailLabel =
                  position.asset_kind === "manual_asset" && position.detail
                    ? manualAssetTypeLabel(position.detail)
                    : position.detail;
                const missingPrice = position.current_price == null;
                return (
                  <tr
                    key={`${position.asset_kind}-${position.instrument_id ?? position.manual_asset_id}`}
                    data-testid={`position-row-${position.symbol}`}
                  >
                    <td className="px-4 py-3">
                      <div className="font-semibold text-slate-900">{position.symbol}</div>
                      <div className="text-xs text-slate-600">{position.name}</div>
                      <div className="mt-1 text-xs text-slate-500">
                        {assetKindLabel(position.asset_kind)} · {position.currency}
                        {detailLabel ? ` · ${detailLabel}` : ""}
                      </div>
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="font-medium">{formatQuantity(position.quantity)}</div>
                      <div className="text-xs text-slate-500">
                        Alınan: {formatQuantity(position.total_bought_quantity)}
                      </div>
                    </td>
                    <td className="px-4 py-3 text-right font-medium">
                      {formatMoney(position.avg_cost, position.currency)}
                    </td>
                    <td className="px-4 py-3 text-right">
                      {missingPrice ? (
                        <span className="font-medium text-amber-700" data-testid="price-missing">
                          Fiyat yok
                        </span>
                      ) : (
                        <>
                          <div className="font-medium">
                            {formatMoney(position.current_price, position.currency)}
                          </div>
                          <div className="text-xs text-slate-500">
                            {formatPortfolioDate(position.price_date)}
                            {position.price_source ? ` · ${position.price_source}` : ""}
                          </div>
                        </>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right">
                      {position.market_value == null ? (
                        <span className="text-amber-700">Hesaplanamıyor</span>
                      ) : (
                        <ValueWithDisplay
                          original={position.market_value}
                          display={position.market_value_display}
                          currency={position.currency}
                          displayCurrency={displayCurrency}
                        />
                      )}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <ValueWithDisplay
                        original={position.cost_basis}
                        display={position.cost_basis_display}
                        currency={position.currency}
                        displayCurrency={displayCurrency}
                      />
                    </td>
                    <td className="px-4 py-3 text-right">
                      {position.unrealized_pnl == null ? (
                        <span className="text-amber-700">Fiyat eksik</span>
                      ) : (
                        <ValueWithDisplay
                          original={position.unrealized_pnl}
                          display={position.unrealized_pnl_display}
                          currency={position.currency}
                          displayCurrency={displayCurrency}
                          signed
                        />
                      )}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <DisplayOnlySigned
                        value={position.price_effect_display}
                        currency={displayCurrency}
                      />
                    </td>
                    <td className="px-4 py-3 text-right">
                      <DisplayOnlySigned
                        value={position.fx_effect_display}
                        currency={displayCurrency}
                      />
                    </td>
                    <td className="px-4 py-3 text-right">
                      <ValueWithDisplay
                        original={position.realized_pnl}
                        display={position.realized_pnl_display}
                        currency={position.currency}
                        displayCurrency={displayCurrency}
                        signed
                      />
                    </td>
                    <td className="px-4 py-3 text-right">
                      <ValueWithDisplay
                        original={position.dividends}
                        display={position.dividends_display}
                        currency={position.currency}
                        displayCurrency={displayCurrency}
                      />
                    </td>
                    <td className="px-4 py-3 text-right">
                      <ValueWithDisplay
                        original={position.fees}
                        display={position.fees_display}
                        currency={position.currency}
                        displayCurrency={displayCurrency}
                      />
                    </td>
                    <td className="px-4 py-3">
                      {position.warnings.length === 0 ? (
                        <span className="text-xs text-slate-500">—</span>
                      ) : (
                        <div className="flex flex-wrap gap-1">
                          {position.warnings.map((warning) => (
                            <span
                              key={warning}
                              className="inline-flex rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-800"
                            >
                              {portfolioWarningLabel(warning)}
                            </span>
                          ))}
                        </div>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
