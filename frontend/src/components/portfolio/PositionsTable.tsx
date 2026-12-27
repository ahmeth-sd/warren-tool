import type { PortfolioPosition } from "../../api/portfolio";
import {
  assetKindLabel,
  formatMoney,
  formatPercent,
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
        {display == null ? "Raporlama kuru yok" : formatter(display, displayCurrency)}
      </div>
    </div>
  );
}

function ReportingSigned({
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
    <section
      aria-label="Pozisyonlar"
      className="rounded-xl border border-slate-200 bg-white shadow-sm"
    >
      <div className="border-b border-slate-200 px-4 py-3">
        <h3 className="text-base font-semibold text-slate-900">Pozisyonlar</h3>
        <p className="mt-0.5 text-xs text-slate-500">
          Piyasa değeri, maliyet ve gerçekleşmemiş K/Z {displayCurrency} raporlama para biriminde
          gösterilir. Varlık para birimi tutarları, fiyat etkisi ve kur etkisi satır detayındadır;
          eksik veriler tahmin edilmez.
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
                <th className="px-4 py-2 text-right font-medium">Doğrulanmış Miktar</th>
                <th className="px-4 py-2 text-right font-medium">Ort. Maliyet</th>
                <th className="px-4 py-2 text-right font-medium">Güncel Fiyat</th>
                <th className="px-4 py-2 text-right font-medium">Piyasa Değeri</th>
                <th className="px-4 py-2 text-right font-medium">Maliyet Tabanı</th>
                <th className="px-4 py-2 text-right font-medium">Gerçekleşmemiş K/Z</th>
                <th className="px-4 py-2 text-right font-medium">
                  Gerçekleşmemiş Pozisyon Getirisi
                </th>
                <th className="px-4 py-2 text-right font-medium">Gerçekleşmiş K/Z</th>
                <th className="px-4 py-2 text-right font-medium">Temettü</th>
                <th className="px-4 py-2 text-right font-medium">Ödül Geliri</th>
                <th className="px-4 py-2 text-right font-medium">Ücret</th>
                <th className="px-4 py-2 font-medium">Detay</th>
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
                      {position.quantity_status === "partial" ? (
                        <div className="text-xs font-medium text-indigo-700">
                          Kısmi kaynak — nihai değil
                        </div>
                      ) : null}
                      <div className="text-xs text-slate-500">
                        Alınan: {formatQuantity(position.total_bought_quantity)}
                      </div>
                      {position.pending_source_row_count > 0 ? (
                        <div className="mt-1 text-xs text-indigo-700">
                          Pending:{" "}
                          {position.pending_quantity == null
                            ? "—"
                            : `${position.pending_quantity > 0 ? "+" : ""}${formatQuantity(
                                position.pending_quantity,
                              )}`}
                          {" "}({position.pending_source_row_count} satır)
                        </div>
                      ) : null}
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
                            Fiyat tarihi: {formatPortfolioDate(position.price_date)}
                            {position.price_source ? ` · ${position.price_source}` : ""}
                          </div>
                        </>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right">
                      {position.market_value_reporting == null ? (
                        <span className="text-amber-700">Hesaplanamıyor</span>
                      ) : (
                        <span className="font-medium text-slate-800">
                          {formatMoney(position.market_value_reporting, displayCurrency)}
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right">
                      {position.cost_basis_reporting == null ? (
                        <span className="text-slate-500">—</span>
                      ) : (
                        <span className="font-medium text-slate-800">
                          {formatMoney(position.cost_basis_reporting, displayCurrency)}
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right">
                      {position.unrealized_pnl_reporting == null ? (
                        <span className="text-amber-700">
                          {missingPrice ? "Fiyat eksik" : "Hesaplanamıyor"}
                        </span>
                      ) : (
                        <span
                          className={`font-medium ${pnlToneClass(position.unrealized_pnl_reporting)}`}
                        >
                          {formatSignedMoney(position.unrealized_pnl_reporting, displayCurrency)}
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right font-medium">
                      {formatPercent(position.return_pct_reporting)}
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
                        original={position.reward_income}
                        display={position.reward_income_display}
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
                      <details className="min-w-44 text-xs">
                        <summary className="cursor-pointer font-medium text-slate-700">
                          Detay
                        </summary>
                        <div className="mt-2 space-y-2 rounded-md border border-slate-200 bg-slate-50 p-2">
                          <div className="flex justify-between gap-3">
                            <span className="text-slate-500">Fiyat etkisi</span>
                            <ReportingSigned
                              value={position.price_effect_reporting}
                              currency={displayCurrency}
                            />
                          </div>
                          <div className="flex justify-between gap-3">
                            <span className="text-slate-500">Kur etkisi</span>
                            <ReportingSigned
                              value={position.fx_effect_reporting}
                              currency={displayCurrency}
                            />
                          </div>
                          <dl className="space-y-1 border-t border-slate-200 pt-2">
                            <div className="flex justify-between gap-3">
                              <dt className="text-slate-500">
                                Varlık maliyeti ({position.currency})
                              </dt>
                              <dd className="font-medium text-slate-800">
                                {formatMoney(position.cost_basis, position.currency)}
                              </dd>
                            </div>
                            <div className="flex justify-between gap-3">
                              <dt className="text-slate-500">
                                Varlık piyasa değeri ({position.currency})
                              </dt>
                              <dd className="font-medium text-slate-800">
                                {position.market_value == null
                                  ? "—"
                                  : formatMoney(position.market_value, position.currency)}
                              </dd>
                            </div>
                            <div className="flex justify-between gap-3">
                              <dt className="text-slate-500">Varlık K/Z ({position.currency})</dt>
                              <dd
                                className={`font-medium ${
                                  position.unrealized_pnl == null
                                    ? "text-slate-500"
                                    : pnlToneClass(position.unrealized_pnl)
                                }`}
                              >
                                {position.unrealized_pnl == null
                                  ? "—"
                                  : formatSignedMoney(position.unrealized_pnl, position.currency)}
                              </dd>
                            </div>
                          </dl>
                          <p className="text-slate-500">
                            Fiyat etkisi fiyat değişiminin, kur etkisi işlem anındaki kur ile güncel
                            kur farkının raporlama para birimindeki katkısıdır.
                          </p>
                        </div>
                      </details>
                    </td>
                    <td className="px-4 py-3">
                      {position.warnings.length === 0 ? (
                        <span className="text-xs text-slate-500">—</span>
                      ) : (
                        <div className="flex flex-wrap gap-1">
                          {position.warnings.map((warning) => {
                            const detail = (position.warning_details ?? []).find(
                              (item) => item.code === warning,
                            );
                            const pairLabel =
                              detail?.base_currency && detail?.quote_currency
                                ? ` ${detail.base_currency}/${detail.quote_currency}`
                                : "";
                            const dateLabel = detail?.required_date
                              ? ` (${formatPortfolioDate(detail.required_date)})`
                              : "";
                            const staleSuffix =
                              warning === "stale_fx" && detail?.observed_date
                                ? ` · kur tarihi ${formatPortfolioDate(detail.observed_date)}`
                                : "";
                            return (
                              <span
                                key={warning}
                                title={`${portfolioWarningLabel(warning)}${pairLabel}${dateLabel}${staleSuffix}`}
                                className="inline-flex rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-800"
                              >
                                {portfolioWarningLabel(warning)}
                                {warning === "missing_historical_fx" || warning === "missing_current_fx"
                                  ? `${pairLabel}${dateLabel}`
                                  : ""}
                              </span>
                            );
                          })}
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
