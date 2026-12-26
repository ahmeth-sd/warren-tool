import { useMemo, useState } from "react";
import type { ImportPreview } from "../../api/portfolio";
import { formatPortfolioDateTime } from "./portfolioFormat";

const ROW_PAGE_SIZE = 50;

interface BinanceImportPreviewProps {
  preview: ImportPreview;
}

export function BinanceImportPreview({ preview }: BinanceImportPreviewProps) {
  const data = preview.binance;
  const [page, setPage] = useState(0);
  const rows = preview.rows;
  const pageCount = Math.max(1, Math.ceil(rows.length / ROW_PAGE_SIZE));
  const safePage = Math.min(page, pageCount - 1);
  const pageRows = useMemo(
    () => rows.slice(safePage * ROW_PAGE_SIZE, (safePage + 1) * ROW_PAGE_SIZE),
    [rows, safePage],
  );
  if (!data) {
    return null;
  }

  const summary = data.summary;
  return (
    <div className="mt-5 space-y-5" data-testid="binance-import-preview">
      <div className="flex flex-wrap gap-2 text-xs">
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Broker: {preview.broker}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Biçim: Binance Transaction History
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Toplam satır: {summary.total_rows ?? 0}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Sınıflandırıldı: {summary.classified ?? 0}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          İşlem türü: {summary.operation_count ?? 0} · Coin: {summary.coin_count ?? 0}
        </span>
        <span className="rounded-full bg-amber-100 px-3 py-1 font-medium text-amber-800">
          Kullanıcı kararı: {summary.needs_user_decision ?? 0}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          İç hareket (ledger dışı): {summary.internal_no_ledger ?? 0}
        </span>
        {(summary.error ?? 0) > 0 ? (
          <span className="rounded-full bg-red-100 px-3 py-1 font-medium text-red-800">
            Hata: {summary.error}
          </span>
        ) : null}
        {(summary.unsupported ?? 0) > 0 ? (
          <span className="rounded-full bg-amber-100 px-3 py-1 font-medium text-amber-800">
            Desteklenmeyen: {summary.unsupported}
          </span>
        ) : null}
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Güçlü ref satırı: {summary.strong_ref_rows ?? 0}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Duplicate adayı: {summary.duplicate_candidate_rows ?? 0}
        </span>
      </div>

      <div className="rounded-lg border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-900">
        <p className="font-medium">Salt okunur önizleme — Aşama 1</p>
        <p className="mt-1 text-xs">
          Binance commit/ledger aktarımı bu aşamada kapalıdır; hiçbir işlem kaydedilmez.
          Kaynak saat dilimi: <span className="font-medium">{data.source_timezone_hint}</span>.
          {data.timezone_applied ? " UTC dönüşümü uygulandı." : " Duvar saati korunuyor; UTC dönüşümü açık kullanıcı onayı gerektirir."}
        </p>
      </div>

      {preview.file_warnings.length > 0 ? (
        <ul className="list-disc space-y-1 pl-5 text-sm text-amber-800">
          {preview.file_warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      ) : null}
      {preview.reconciliation_warnings.length > 0 ? (
        <ul
          className="list-disc space-y-1 pl-5 text-sm text-amber-800"
          data-testid="binance-reconciliation"
        >
          {preview.reconciliation_warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      ) : null}

      <div>
        <h4 className="text-sm font-semibold text-slate-800">Sınıflandırma Dağılımı</h4>
        <div className="mt-2 flex flex-wrap gap-2 text-xs">
          {Object.entries(data.classification_counts).map(([key, count]) => (
            <span key={key} className="rounded-full bg-slate-100 px-3 py-1 text-slate-700">
              {key}: {count}
            </span>
          ))}
        </div>
      </div>

      {data.decision_items.length > 0 ? (
        <div>
          <h4 className="text-sm font-semibold text-slate-800">
            Kullanıcı Kararı Gerektiren Olaylar ({data.decision_items.length})
          </h4>
          <div className="mt-2 max-h-64 overflow-auto rounded-lg border border-amber-200">
            <table className="min-w-full text-left text-xs">
              <thead className="sticky top-0 bg-amber-50">
                <tr>
                  <th className="px-2 py-1.5">Karar</th>
                  <th className="px-2 py-1.5">Tür</th>
                  <th className="px-2 py-1.5">Satırlar</th>
                  <th className="px-2 py-1.5">Coin</th>
                  <th className="px-2 py-1.5">Tarih</th>
                  <th className="px-2 py-1.5">Açıklama</th>
                </tr>
              </thead>
              <tbody>
                {data.decision_items.map((item, index) => (
                  <tr
                    key={`${item.decision_code}-${item.source_rows.join("-")}-${index}`}
                    className="border-t border-amber-100 align-top"
                  >
                    <td className="px-2 py-1.5 font-medium">{item.decision_code}</td>
                    <td className="px-2 py-1.5">{item.kind}</td>
                    <td className="px-2 py-1.5">{item.source_rows.join(", ")}</td>
                    <td className="px-2 py-1.5">{item.coins.join(", ") || "—"}</td>
                    <td className="whitespace-nowrap px-2 py-1.5">
                      {formatPortfolioDateTime(item.executed_at)}
                    </td>
                    <td className="px-2 py-1.5">{item.message}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      <div>
        <h4 className="text-sm font-semibold text-slate-800">
          Sınıflandırma ve Olay Gruplama ({data.operation_counts.length} operation)
        </h4>
        <div className="mt-2 max-h-64 overflow-auto rounded-lg border border-slate-200">
          <table className="min-w-full text-left text-xs">
            <thead className="sticky top-0 bg-slate-50">
              <tr>
                <th className="px-2 py-1.5">Operation</th>
                <th className="px-2 py-1.5">Satır</th>
                <th className="px-2 py-1.5">Sınıf</th>
                <th className="px-2 py-1.5">Durumlar</th>
                <th className="px-2 py-1.5">Karar</th>
                <th className="px-2 py-1.5">Coin</th>
              </tr>
            </thead>
            <tbody>
              {data.operation_counts.map((item) => (
                <tr key={item.operation} className="border-t border-slate-100 align-top">
                  <td className="px-2 py-1.5 font-medium">{item.operation}</td>
                  <td className="px-2 py-1.5">{item.count}</td>
                  <td className="px-2 py-1.5">{item.classification.join(", ")}</td>
                  <td className="px-2 py-1.5">
                    {Object.entries(item.status_counts)
                      .map(([status, count]) => `${status}: ${count}`)
                      .join(" · ")}
                  </td>
                  <td className="px-2 py-1.5">{item.decision_required_count}</td>
                  <td className="px-2 py-1.5">{item.coin_count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {data.pairing_notes.length > 0 ? (
        <div>
          <h4 className="text-sm font-semibold text-slate-800">
            Eşleştirme Notları ve Belirsizlikler ({data.pairing_notes.length})
          </h4>
          <div className="mt-2 max-h-48 overflow-auto rounded-lg border border-slate-200">
            <table className="min-w-full text-left text-xs">
              <thead className="sticky top-0 bg-slate-50">
                <tr>
                  <th className="px-2 py-1.5">Tür</th>
                  <th className="px-2 py-1.5">Yöntem</th>
                  <th className="px-2 py-1.5">Belirsiz</th>
                  <th className="px-2 py-1.5">Satırlar</th>
                  <th className="px-2 py-1.5">Not</th>
                </tr>
              </thead>
              <tbody>
                {data.pairing_notes.map((note, index) => (
                  <tr
                    key={`${note.event_group_id}-${index}`}
                    className="border-t border-slate-100 align-top"
                  >
                    <td className="px-2 py-1.5">{note.kind}</td>
                    <td className="px-2 py-1.5">{note.method}</td>
                    <td className="px-2 py-1.5">{note.ambiguous ? "Evet" : "Hayır"}</td>
                    <td className="px-2 py-1.5">{note.source_rows.join(", ")}</td>
                    <td className="px-2 py-1.5">{note.note}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      <div>
        <h4 className="text-sm font-semibold text-slate-800">
          Coin Bazında Net Değişim ve Açılış Bakiyesi İhtiyacı ({data.coin_reconciliation.length})
        </h4>
        <div className="mt-2 max-h-80 overflow-auto rounded-lg border border-slate-200">
          <table className="min-w-full text-left text-xs">
            <thead className="sticky top-0 bg-slate-50">
              <tr>
                <th className="px-2 py-1.5">Coin</th>
                <th className="px-2 py-1.5">Satır</th>
                <th className="px-2 py-1.5">Ham net</th>
                <th className="px-2 py-1.5">Ledger net</th>
                <th className="px-2 py-1.5">Açılış gerekli</th>
                <th className="px-2 py-1.5">Min. açılış</th>
                <th className="px-2 py-1.5">Not</th>
              </tr>
            </thead>
            <tbody>
              {data.coin_reconciliation.map((item) => (
                <tr key={item.coin} className="border-t border-slate-100 align-top">
                  <td className="px-2 py-1.5 font-medium">{item.coin}</td>
                  <td className="px-2 py-1.5">{item.row_count}</td>
                  <td className="px-2 py-1.5" title={`${item.raw_net_direction}: ${item.raw_net_quantity}`}>
                    {item.raw_net_quantity}
                  </td>
                  <td className="px-2 py-1.5" title={`${item.ledger_net_direction}: ${item.ledger_net_quantity}`}>
                    {item.ledger_net_quantity}
                  </td>
                  <td className="px-2 py-1.5">
                    {item.opening_balance_required ? (
                      <span className="font-medium text-amber-800">Evet</span>
                    ) : (
                      "Hayır"
                    )}
                  </td>
                  <td className="px-2 py-1.5">{item.minimum_opening_quantity}</td>
                  <td className="px-2 py-1.5">{item.note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h4 className="text-sm font-semibold text-slate-800">
            Kaynak Satırlar ({rows.length}) — sayfa {safePage + 1}/{pageCount}
          </h4>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => setPage((value) => Math.max(0, value - 1))}
              disabled={safePage === 0}
              className="rounded border border-slate-300 bg-white px-2 py-1 text-xs disabled:opacity-40"
            >
              Önceki
            </button>
            <button
              type="button"
              onClick={() => setPage((value) => Math.min(pageCount - 1, value + 1))}
              disabled={safePage >= pageCount - 1}
              className="rounded border border-slate-300 bg-white px-2 py-1 text-xs disabled:opacity-40"
            >
              Sonraki
            </button>
          </div>
        </div>
        <div className="mt-2 max-h-96 overflow-auto rounded-lg border border-slate-200">
          <table className="min-w-full text-left text-xs">
            <thead className="sticky top-0 bg-slate-50">
              <tr>
                <th className="px-2 py-1.5">#</th>
                <th className="px-2 py-1.5">Tarih</th>
                <th className="px-2 py-1.5">Hesap</th>
                <th className="px-2 py-1.5">Operation</th>
                <th className="px-2 py-1.5">Coin</th>
                <th className="px-2 py-1.5">Değişim</th>
                <th className="px-2 py-1.5">Sınıf</th>
                <th className="px-2 py-1.5">Durum</th>
                <th className="px-2 py-1.5">Karar</th>
              </tr>
            </thead>
            <tbody>
              {pageRows.map((row) => (
                <tr key={row.index} className="border-t border-slate-100 align-top">
                  <td className="px-2 py-1.5">{row.source_row_number ?? row.index}</td>
                  <td className="whitespace-nowrap px-2 py-1.5">
                    {formatPortfolioDateTime(row.executed_at)}
                  </td>
                  <td className="px-2 py-1.5">{row.account ?? "—"}</td>
                  <td className="px-2 py-1.5">{row.operation ?? row.section}</td>
                  <td className="px-2 py-1.5 font-medium">{row.coin ?? row.symbol ?? "—"}</td>
                  <td className="px-2 py-1.5">{row.change ?? "—"}</td>
                  <td className="px-2 py-1.5">{row.classification ?? row.transaction_type ?? "—"}</td>
                  <td className="px-2 py-1.5">
                    <span
                      className={
                        row.status === "classified"
                          ? "font-medium text-emerald-700"
                          : row.status === "internal_no_ledger"
                            ? "font-medium text-slate-600"
                            : row.status === "error"
                              ? "font-medium text-red-700"
                              : "font-medium text-amber-700"
                      }
                    >
                      {row.status}
                    </span>
                  </td>
                  <td className="px-2 py-1.5">
                    {(row.decision_codes ?? []).join(", ") || "—"}
                    {row.errors.length > 0 ? (
                      <span className="block text-red-700">{row.errors.join(" ")}</span>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <details className="text-xs text-slate-600">
        <summary className="cursor-pointer font-medium">Duplicate politikası</summary>
        <ul className="mt-1 list-disc space-y-1 pl-5">
          {data.duplicate_policy.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </details>
    </div>
  );
}
