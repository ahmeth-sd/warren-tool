import { useMemo, useState } from "react";
import type {
  BinanceEventDecision,
  BinanceValuationInput,
  ImportPreview,
  PortfolioAccountView,
} from "../../api/portfolio";
import { formatPortfolioDateTime } from "./portfolioFormat";

const ROW_PAGE_SIZE = 50;

interface BinanceImportPreviewProps {
  preview: ImportPreview;
  accounts: PortfolioAccountView[];
  accountByCurrency: Record<string, string>;
  onAccountChange: (currency: string, value: string) => void;
  onCommit: (payload: {
    event_decisions: BinanceEventDecision[];
    valuations: BinanceValuationInput[];
  }) => Promise<void> | void;
  isCommitting: boolean;
  commitError: string | null;
}

function formatCounts(counts: Record<string, number> | undefined): string {
  return Object.entries(counts ?? {})
    .map(([key, count]) => `${key}: ${count}`)
    .join(" · ");
}

export function BinanceImportPreview({
  preview,
  accounts,
  accountByCurrency,
  onAccountChange,
  onCommit,
  isCommitting,
  commitError,
}: BinanceImportPreviewProps) {
  const data = preview.binance;
  const [page, setPage] = useState(0);
  const [confirming, setConfirming] = useState(false);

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
  const pendingItems = data.pending_items ?? [];
  const autoPending = data.auto_pending_summary ?? {};
  const openingBalances = data.opening_balances ?? [];
  const accountSelected = Boolean(accountByCurrency[data.account_currency ?? "USD"]);
  const sameFileImported = Boolean(data.overlap?.same_file_imported);
  const hasErrors = (summary.error ?? 0) > 0 || (summary.unsupported ?? 0) > 0;
  const canAttemptCommit =
    data.commit_enabled && accountSelected && !isCommitting && !sameFileImported && !hasErrors;
  const blockedReasons = data.commit_blocked_reasons ?? [];

  const submit = () => {
    void Promise.resolve(
      onCommit({
        event_decisions: [],
        valuations: [],
      }),
    ).finally(() => setConfirming(false));
  };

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
          Değerleme bekleyen: {summary.needs_valuation ?? summary.reward_valuation_required ?? 0}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Small Asset: {summary.small_asset_exchange_events ?? 0}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Ödül olayı: {summary.reward_events ?? 0}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          İç hareket (ledger dışı): {summary.internal_no_ledger ?? 0}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Already imported source-row: {summary.already_imported_source_rows ?? 0}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Already imported transaction:{" "}
          {data.overlap?.already_imported_transactions ??
            summary.already_imported_transactions ??
            0}
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Toplam pending: {summary.total_pending_source_rows} satır ·{" "}
          {summary.total_pending_events} olay
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Yeni pending: {summary.new_pending_source_rows} satır ·{" "}
          {summary.new_pending_event_count} olay
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Kısmi çakışma yeni pending: {summary.partial_new_pending_source_rows} satır
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Önceden pending: {summary.already_pending_source_rows} satır ·{" "}
          {summary.already_pending_event_count} olay
        </span>
        <span className="rounded-full bg-indigo-100 px-3 py-1 font-medium text-indigo-800">
          DI/DS pending audit: {summary.di_ds_pending_rows} satır
        </span>
        <span className="rounded-full bg-indigo-50 px-3 py-1 font-medium text-indigo-700">
          DI/DS aday çevrim: {summary.di_ds_candidate_events} olay
        </span>
        <span className="rounded-full bg-amber-100 px-3 py-1 font-medium text-amber-800">
          DI/DS belirsiz: {summary.di_ds_unresolved_events} olay
        </span>
        <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
          Otomatik pending (yeni): {autoPending.pending_events ?? 0} olay ·{" "}
          {autoPending.pending_rows ?? 0} satır
        </span>
        <span className="rounded-full bg-emerald-50 px-3 py-1 font-medium text-emerald-700">
          Aktarılacak: {autoPending.planned_import_events ?? 0} olay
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
        <p className="font-medium">
          Otomatik karar politikası — güvenli kısmi import, pending audit korunur
        </p>
        <p className="mt-1 text-xs">
          Aynı plan/plan_hash yeniden doğrulanır; doğrulanmış işlemler, gerekli kripto
          enstrümanları, otomatik açılış bakiyeleri, batch, kaynak satır audit ve pending aday
          eşleşme kayıtları tek transaction içinde yazılır. Belirsiz/eksik değerli kayıtlar
          kullanıcıya sorulmadan pending audit&apos;te tutulur; fiyat, sıfır maliyet veya yapay
          dengeleme üretilmez. Kaynak saat dilimi:{" "}
          <span className="font-medium">{data.source_timezone_hint}</span>. Kaynak duvar saati
          korunur; UTC dönüşümü uygulanmaz.
        </p>
        <p className="mt-1 break-all text-xs" data-testid="binance-plan-hash">
          Plan hash: <span className="font-mono">{data.plan_hash ?? preview.plan_hash ?? "—"}</span>
        </p>
        {sameFileImported ? (
          <p className="mt-1 text-xs font-medium text-red-700">
            Bu dosya hash&apos;i daha önce içe aktarıldı; tekrar aktarım engellendi.
          </p>
        ) : null}
        {(summary.small_asset_exchange_events ?? 0) > 0 ? (
          <p className="mt-1 text-xs">
            Small Asset Exchange: {(summary.small_asset_unknown_value ?? 0)} bilinmeyen değerli;
            bilinmeyen değerde K/Z NULL ve BNB maliyeti bilinmeyen kalır.
          </p>
        ) : null}
        {blockedReasons.length > 0 ? (
          <ul
            className="mt-2 list-disc space-y-0.5 pl-5 text-xs text-amber-900"
            data-testid="binance-blocked-reasons"
          >
            {blockedReasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        ) : null}
      </div>

      <div>
        <h4 className="text-sm font-semibold text-slate-800">Hedef Hesap</h4>
        <p className="mt-1 text-xs text-slate-500">
          Binance kripto işlemleri USD para birimlidir; kripto enstrümanları gerekli coinler için
          aynı transaction içinde oluşturulur/yeniden kullanılır.
        </p>
        <div className="mt-2 flex flex-wrap gap-3">
          {preview.currencies.map((currency) => (
            <label key={currency} className="text-xs font-medium text-slate-600">
              {currency} hesabı
              <select
                aria-label={`${currency} hedef hesabı`}
                value={accountByCurrency[currency] ?? ""}
                onChange={(event) => onAccountChange(currency, event.target.value)}
                className="mt-1 block rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm"
              >
                <option value="">Seçilmedi</option>
                {accounts.map((account) => (
                  <option key={account.account_id} value={account.account_id}>
                    {account.name} ({account.currency})
                  </option>
                ))}
              </select>
            </label>
          ))}
        </div>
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

      {openingBalances.length > 0 ? (
        <div data-testid="binance-opening-balances">
          <h4 className="text-sm font-semibold text-slate-800">
            Açılış Bakiyeleri ({openingBalances.length})
          </h4>
          <p className="mt-1 text-xs text-slate-500">
            Sentetik açılış bakiyesi üretilmez. Açılış yalnız doğrulanmış miktar ve kaynakla
            oluşturulur; doğrulanmamış açılışlar pending audit&apos;te kalır ve maliyet tabanı
            NULL kabul edilir.
          </p>
          <div className="mt-2 max-h-48 overflow-auto rounded-lg border border-slate-200">
            <table className="min-w-full text-left text-xs">
              <thead className="sticky top-0 bg-slate-50">
                <tr>
                  <th className="px-2 py-1.5">Coin</th>
                  <th className="px-2 py-1.5">Miktar</th>
                  <th className="px-2 py-1.5">Durum</th>
                  <th className="px-2 py-1.5">Neden</th>
                  <th className="px-2 py-1.5">Tarih</th>
                </tr>
              </thead>
              <tbody>
                {openingBalances.map((opening) => (
                  <tr key={opening.coin} className="border-t border-slate-100 align-top">
                    <td className="px-2 py-1.5 font-medium">{opening.coin}</td>
                    <td className="px-2 py-1.5">{opening.quantity ?? "—"}</td>
                    <td className="px-2 py-1.5">{opening.status}</td>
                    <td className="px-2 py-1.5">{opening.reason}</td>
                    <td className="whitespace-nowrap px-2 py-1.5">
                      {opening.executed_at ? formatPortfolioDateTime(opening.executed_at) : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {(autoPending.pending_events ?? 0) > 0 ? (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-950">
          <h4 className="text-sm font-semibold text-amber-950">Otomatik Pending Özeti</h4>
          <p className="mt-1">
            Pending olay: {autoPending.pending_events ?? 0} · satır:{" "}
            {autoPending.pending_rows ?? 0} · planlanan import olayı:{" "}
            {autoPending.planned_import_events ?? 0}
          </p>
          <p className="mt-1">Durumlar: {formatCounts(autoPending.by_status)}</p>
          <p className="mt-1">Nedenler: {formatCounts(autoPending.by_reason)}</p>
          <p className="mt-1">Türler: {formatCounts(autoPending.by_kind)}</p>
          <p className="mt-1">
            Planlanan import türleri: {formatCounts(autoPending.planned_import_by_kind)}
          </p>
        </div>
      ) : null}

      {pendingItems.length > 0 ? (
        <div data-testid="binance-pending-audit">
          <h4 className="text-sm font-semibold text-slate-800">
            Pending Audit — DI / Dual Savings ({pendingItems.length})
          </h4>
          <p className="mt-1 text-xs text-slate-500">
            Bu satırlar ledger&apos;a yazılmaz; principal transferi, yield geliri veya opening
            balance üretilmez. Aday eşleşme ve belirsiz gruplar kaynak satırlarıyla birlikte
            denetim için saklanır.
          </p>
          <div className="mt-2 max-h-72 overflow-auto rounded-lg border border-indigo-200">
            <table className="min-w-full text-left text-xs">
              <thead className="sticky top-0 bg-indigo-50">
                <tr>
                  <th className="px-2 py-1.5">Durum</th>
                  <th className="px-2 py-1.5">Overlap</th>
                  <th className="px-2 py-1.5">Tür</th>
                  <th className="px-2 py-1.5">Coin</th>
                  <th className="px-2 py-1.5">Satırlar</th>
                  <th className="px-2 py-1.5">Hesap (ham)</th>
                  <th className="px-2 py-1.5">Anapara</th>
                  <th className="px-2 py-1.5">Settlement</th>
                  <th className="px-2 py-1.5">Yield</th>
                  <th className="px-2 py-1.5">CSV signed net</th>
                  <th className="px-2 py-1.5">Not</th>
                </tr>
              </thead>
              <tbody>
                {pendingItems.map((item) => (
                  <tr key={item.event_group_id} className="border-t border-indigo-100 align-top">
                    <td className="px-2 py-1.5 font-medium">{item.pending_status}</td>
                    <td className="px-2 py-1.5">
                      {item.overlap_status ?? "new"}
                      {item.overlap_matched_rows && item.overlap_matched_rows.length > 0
                        ? ` (${item.overlap_matched_rows.join(", ")})`
                        : ""}
                    </td>
                    <td className="px-2 py-1.5">{item.pending_kind ?? item.kind}</td>
                    <td className="px-2 py-1.5 font-medium">{item.coin ?? "—"}</td>
                    <td className="px-2 py-1.5">{item.source_rows.join(", ")}</td>
                    <td className="px-2 py-1.5">{item.account ?? "—"}</td>
                    <td className="px-2 py-1.5">{item.principal_quantity ?? "—"}</td>
                    <td className="px-2 py-1.5">{item.settlement_quantity ?? "—"}</td>
                    <td className="px-2 py-1.5">{item.yield_quantity ?? "—"}</td>
                    <td className="px-2 py-1.5">{item.raw_signed_net ?? "—"}</td>
                    <td className="max-w-[260px] px-2 py-1.5 text-slate-600">{item.note}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {data.reward_summary ? (
        <div>
          <h4 className="text-sm font-semibold text-slate-800">Ödül Geliri Özeti</h4>
          <p className="mt-1 text-xs text-slate-500">
            Eksik değerli ödüller kaybolmaz; miktarları kaynak satırlarıyla pending audit&apos;te
            korunur. Fiyat veya otomatik sıfır maliyet uydurulmaz.
          </p>
          <div className="mt-2 flex flex-wrap gap-2 text-xs">
            <span className="rounded-full bg-slate-100 px-3 py-1 text-slate-700">
              Toplam ödül olayı: {data.reward_summary.total_events ?? 0}
            </span>
            <span className="rounded-full bg-slate-100 px-3 py-1 text-slate-700">
              Doğrulanmış fiyat: {data.reward_summary.verified_price_events ?? 0}
            </span>
            <span className="rounded-full bg-amber-100 px-3 py-1 text-amber-800">
              Değerleme bekleyen: {data.reward_summary.valuation_required ?? 0}
            </span>
            {Object.entries(data.reward_summary.by_category ?? {}).map(([category, count]) => (
              <span key={category} className="rounded-full bg-slate-100 px-3 py-1 text-slate-700">
                {category}: {count}
              </span>
            ))}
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
                  <td
                    className="px-2 py-1.5"
                    title={`${item.raw_net_direction}: ${item.raw_net_quantity}`}
                  >
                    {item.raw_net_quantity}
                  </td>
                  <td
                    className="px-2 py-1.5"
                    title={`${item.ledger_net_direction}: ${item.ledger_net_quantity}`}
                  >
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

      {commitError ? (
        <p role="alert" className="text-sm text-red-700">
          Aktarım yapılamadı (hiçbir işlem yazılmadı): {commitError}
        </p>
      ) : null}

      {data.commit_enabled ? (
        !confirming ? (
          <button
            type="button"
            onClick={() => setConfirming(true)}
            disabled={!canAttemptCommit}
            className="rounded-md bg-emerald-700 px-4 py-2 text-sm font-medium text-white disabled:cursor-not-allowed disabled:opacity-40"
          >
            Binance Aktarımını Onayla...
          </button>
        ) : (
          <div className="flex flex-wrap items-center gap-3 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3">
            <p className="text-sm text-amber-900">
              Plan doğrulanacak; doğrulanmış işlemler, otomatik açılış bakiyeleri, kripto
              enstrümanları, batch, kaynak satır audit ve pending audit kayıtları tek transaction
              içinde yazılacak. Onaylıyor musunuz?
            </p>
            <button
              type="button"
              onClick={submit}
              disabled={isCommitting}
              className="rounded-md bg-emerald-700 px-4 py-2 text-sm font-medium text-white disabled:opacity-40"
            >
              {isCommitting ? "Aktarılıyor..." : "Evet, Aktar"}
            </button>
            <button
              type="button"
              onClick={() => setConfirming(false)}
              className="rounded-md border border-slate-300 bg-white px-4 py-2 text-sm"
            >
              Vazgeç
            </button>
          </div>
        )
      ) : null}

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
                  <td className="px-2 py-1.5">
                    {row.classification ?? row.transaction_type ?? "—"}
                    {row.reward_category ? (
                      <span className="block text-slate-400">{row.reward_category}</span>
                    ) : null}
                  </td>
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
                    {row.overlap_status === "exact" ? (
                      <span className="block text-amber-700">already_imported</span>
                    ) : null}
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
