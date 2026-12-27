import { useMemo, useState } from "react";
import type { InstrumentSummary } from "../../api/instruments";
import {
  TRANSACTION_TYPES,
  portfolioErrorMessage,
  useCommitBrokerImport,
  usePreviewBrokerImport,
  type BinanceEventDecision,
  type BinanceValuationInput,
  type ImportPreview,
  type ImportRow,
  type ImportRowDecision,
  type PortfolioAccountView,
} from "../../api/portfolio";
import { BinanceImportPreview } from "./BinanceImportPreview";
import {
  formatMoney,
  formatPortfolioDateTime,
  formatQuantity,
  formatRate,
} from "./portfolioFormat";

interface ImportPanelProps {
  accounts: PortfolioAccountView[];
  instruments: InstrumentSummary[];
}

interface RowDraft {
  include: boolean;
  quantity: string;
  unit_price: string;
  fee: string;
  fx_rate: string;
  instrument_id: string;
  transaction_type: string;
}

function draftFromRow(row: ImportRow): RowDraft {
  return {
    include: row.status === "ready" && !row.duplicate_possible,
    quantity: row.quantity != null ? String(row.quantity) : "",
    unit_price: row.unit_price != null ? String(row.unit_price) : "",
    fee: String(row.fee ?? 0),
    fx_rate: row.fx_rate_file != null ? String(row.fx_rate_file) : "",
    instrument_id: row.instrument_id != null ? String(row.instrument_id) : "",
    transaction_type: row.transaction_type ?? "",
  };
}

function parseOptional(value: string): number | undefined {
  const trimmed = value.trim().replace(",", ".");
  if (!trimmed) return undefined;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : undefined;
}

const STATUS_LABELS: Record<string, string> = {
  ready: "Hazır",
  error: "Hata",
  unsupported: "Desteklenmiyor",
};

export function ImportPanel({ accounts, instruments }: ImportPanelProps) {
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [drafts, setDrafts] = useState<Record<number, RowDraft>>({});
  const [accountByCurrency, setAccountByCurrency] = useState<Record<string, string>>({});
  const [confirming, setConfirming] = useState(false);
  const [resultMessage, setResultMessage] = useState<string | null>(null);

  const previewMutation = usePreviewBrokerImport();
  const commitMutation = useCommitBrokerImport();

  const includedCount = useMemo(
    () => Object.values(drafts).filter((draft) => draft.include).length,
    [drafts],
  );

  const handleFile = (selected: File | null) => {
    setFile(selected);
    setPreview(null);
    setDrafts({});
    setConfirming(false);
    setResultMessage(null);
  };

  const analyze = async () => {
    if (!file) return;
    setResultMessage(null);
    const data = await previewMutation.mutateAsync(file);
    setPreview(data);
    const nextDrafts: Record<number, RowDraft> = {};
    for (const row of data.rows) {
      nextDrafts[row.index] = draftFromRow(row);
    }
    setDrafts(nextDrafts);
    const defaults: Record<string, string> = {};
    for (const currency of data.currencies) {
      const match = accounts.find((account) => account.currency === currency);
      if (match) defaults[currency] = String(match.account_id);
    }
    setAccountByCurrency(defaults);
    setConfirming(false);
  };

  const updateDraft = (index: number, patch: Partial<RowDraft>) => {
    setDrafts((prev) => {
      const current: RowDraft = prev[index] ?? {
        include: false,
        quantity: "",
        unit_price: "",
        fee: "0",
        fx_rate: "",
        instrument_id: "",
        transaction_type: "",
      };
      return { ...prev, [index]: { ...current, ...patch } };
    });
  };

  const commit = async () => {
    if (!file || !preview) return;
    const rows: ImportRowDecision[] = preview.rows.map((row) => {
      const draft = drafts[row.index];
      const decision: ImportRowDecision = {
        index: row.index,
        include: draft?.include ?? false,
      };
      const quantity = parseOptional(draft?.quantity ?? "");
      const unitPrice = parseOptional(draft?.unit_price ?? "");
      const fee = parseOptional(draft?.fee ?? "");
      const fxRate = parseOptional(draft?.fx_rate ?? "");
      if (quantity !== undefined) decision.quantity = quantity;
      if (unitPrice !== undefined) decision.unit_price = unitPrice;
      if (fee !== undefined) decision.fee = fee;
      if (fxRate !== undefined) decision.fx_rate = fxRate;
      if (draft?.instrument_id) decision.instrument_id = Number(draft.instrument_id);
      if (draft?.transaction_type) decision.transaction_type = draft.transaction_type;
      return decision;
    });
    const accountMap: Record<string, number> = {};
    for (const [currency, accountId] of Object.entries(accountByCurrency)) {
      if (accountId) accountMap[currency] = Number(accountId);
    }
    const allowDuplicateIndexes = preview.rows
      .filter((row) => row.duplicate_possible && drafts[row.index]?.include)
      .map((row) => row.index);
    const result = await commitMutation.mutateAsync({
      file,
      payload: {
        file_hash: preview.file_hash,
        account_by_currency: accountMap,
        rows,
        allow_duplicate_indexes: allowDuplicateIndexes,
      },
    });
    setResultMessage(
      `Aktarım tamamlandı: ${result.created_count} işlem oluşturuldu. ` +
        `Güncel portföy özeti yenilendi; pozisyonlar ve nakit bakiyeleri aşağıda.`,
    );
    setConfirming(false);
  };

  const commitBinance = async (payload: {
    event_decisions: BinanceEventDecision[];
    valuations: BinanceValuationInput[];
  }) => {
    if (!file || !preview || !preview.binance) return;
    const accountMap: Record<string, number> = {};
    for (const [currency, accountId] of Object.entries(accountByCurrency)) {
      if (accountId) accountMap[currency] = Number(accountId);
    }
    const result = await commitMutation.mutateAsync({
      file,
      payload: {
        file_hash: preview.file_hash,
        plan_hash: preview.binance.plan_hash ?? preview.plan_hash ?? undefined,
        account_by_currency: accountMap,
        rows: [],
        allow_duplicate_indexes: [],
        event_decisions: payload.event_decisions,
        valuations: payload.valuations,
      },
    });
    setResultMessage(
      `Binance aktarımı tamamlandı: ${result.created_count} işlem oluşturuldu, ` +
        `${result.audit_row_count ?? 0} kaynak satır audit edildi ` +
        `(${result.already_imported_count ?? 0} zaten içe aktarılmış, ` +
        `${result.pending_count ?? 0} pending audit).`,
    );
  };

  const summary = preview?.summary;

  return (
    <section
      className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
      data-testid="broker-import-panel"
    >
      <h3 className="text-base font-semibold text-slate-900">İşlem Geçmişini İçe Aktar</h3>
      <p className="mt-1 text-sm text-slate-600">
        Interactive Brokers (IBKR) Activity Statement / Flex Query veya Binance Transaction
        History CSV dosyanızı yükleyin. Kaynak formatı otomatik tanınır. Dosya yalnızca bu
        bilgisayardaki backend'de incelenir, kalıcı olarak saklanmaz. IBKR aktarımları açık onay
        gerektirir. Binance aktarımında kullanıcıya işlem bazında soru sorulmaz; doğrulanmış
        işlemler aktarılır, belirsiz veya eksik değerli kayıtlar pending audit&apos;te korunur.
      </p>

      <div className="mt-4 flex flex-wrap items-center gap-3">
        <input
          type="file"
          accept=".csv,text/csv"
          aria-label="CSV dosyası seç"
          data-testid="import-file-input"
          onChange={(event) => handleFile(event.target.files?.[0] ?? null)}
          className="text-sm text-slate-700"
        />
        <button
          type="button"
          onClick={() => void analyze()}
          disabled={!file || previewMutation.isPending}
          className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:cursor-not-allowed disabled:opacity-40"
        >
          {previewMutation.isPending ? "Dosya analiz ediliyor..." : "Analiz Et"}
        </button>
        {file ? (
          <span className="text-xs text-slate-500">
            {file.name} ({Math.max(1, Math.round(file.size / 1024))} kB)
          </span>
        ) : null}
      </div>

      {previewMutation.isError ? (
        <p role="alert" className="mt-3 text-sm text-red-700">
          Dosya analiz edilemedi: {portfolioErrorMessage(previewMutation.error)}
        </p>
      ) : null}

      {preview && summary ? (
        preview.binance ? (
          <BinanceImportPreview
            key={preview.file_hash}
            preview={preview}
            accounts={accounts}
            accountByCurrency={accountByCurrency}
            onAccountChange={(currency, value) =>
              setAccountByCurrency((prev) => ({ ...prev, [currency]: value }))
            }
            onCommit={commitBinance}
            isCommitting={commitMutation.isPending}
            commitError={
              commitMutation.isError ? portfolioErrorMessage(commitMutation.error) : null
            }
          />
        ) : (
        <div className="mt-5 space-y-4" data-testid="import-preview">
          <div className="flex flex-wrap gap-2 text-xs">
            <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
              Broker: {preview.broker}
            </span>
            <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
              Biçim: {preview.format_type === "flex" ? "Flex Query" : "Activity Statement"}
            </span>
            <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
              Toplam satır: {summary.total ?? 0}
            </span>
            <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
              Alış: {summary.buy ?? 0} · Satış: {summary.sell ?? 0}
            </span>
            <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
              Para yatırma: {summary.deposit ?? 0} · Çekme: {summary.withdrawal ?? 0}
            </span>
            <span className="rounded-full bg-slate-100 px-3 py-1 font-medium text-slate-700">
              Temettü/gelir: {summary.dividend ?? 0} · Ücret: {summary.fee ?? 0}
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
            {(summary.duplicate_possible ?? 0) > 0 ? (
              <span className="rounded-full bg-amber-100 px-3 py-1 font-medium text-amber-800">
                Mükerrer şüphesi: {summary.duplicate_possible}
              </span>
            ) : null}
          </div>

          {preview.file_warnings.length > 0 ? (
            <ul className="list-disc space-y-1 pl-5 text-sm text-amber-800">
              {preview.file_warnings.map((warning) => (
                <li key={warning}>{warning}</li>
              ))}
            </ul>
          ) : null}
          {preview.reconciliation_warnings.length > 0 ? (
            <ul className="list-disc space-y-1 pl-5 text-sm text-amber-800" data-testid="import-reconciliation">
              {preview.reconciliation_warnings.map((warning) => (
                <li key={warning}>{warning}</li>
              ))}
            </ul>
          ) : null}

          <div>
            <h4 className="text-sm font-semibold text-slate-800">Hedef Hesaplar</h4>
            <p className="mt-1 text-xs text-slate-500">
              Her para birimi için işlemlerin yazılacağı hesabı seçin. Farklı para birimli
              alış/satışlarda işlem anı kuru satırda düzenlenebilir; kur tahmin edilmez.
            </p>
            <div className="mt-2 flex flex-wrap gap-3">
              {preview.currencies.map((currency) => (
                <label key={currency} className="text-xs font-medium text-slate-600">
                  {currency} hesabı
                  <select
                    aria-label={`${currency} hedef hesabı`}
                    value={accountByCurrency[currency] ?? ""}
                    onChange={(event) =>
                      setAccountByCurrency((prev) => ({
                        ...prev,
                        [currency]: event.target.value,
                      }))
                    }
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

          <div className="max-h-96 overflow-auto rounded-lg border border-slate-200">
            <table className="min-w-full text-left text-xs">
              <thead className="sticky top-0 bg-slate-50">
                <tr>
                  <th className="px-2 py-2">Al</th>
                  <th className="px-2 py-2">Tarih</th>
                  <th className="px-2 py-2">Tür</th>
                  <th className="px-2 py-2">Sembol / Enstrüman</th>
                  <th className="px-2 py-2">Miktar</th>
                  <th className="px-2 py-2">Fiyat</th>
                  <th className="px-2 py-2">Komisyon</th>
                  <th className="px-2 py-2">Kur (PB)</th>
                  <th className="px-2 py-2">Durum</th>
                </tr>
              </thead>
              <tbody>
                {preview.rows.map((row) => {
                  const draft = drafts[row.index];
                  if (!draft) return null;
                  return (
                    <tr key={row.index} className="border-t border-slate-100 align-top">
                      <td className="px-2 py-1.5">
                        <input
                          type="checkbox"
                          aria-label={`Satır ${row.index} dahil et`}
                          checked={draft.include}
                          disabled={row.status !== "ready"}
                          onChange={(event) =>
                            updateDraft(row.index, { include: event.target.checked })
                          }
                        />
                      </td>
                      <td className="whitespace-nowrap px-2 py-1.5">
                        {formatPortfolioDateTime(row.executed_at)}
                        <span className="block text-slate-400">{row.section}</span>
                      </td>
                      <td className="px-2 py-1.5">
                        <select
                          aria-label={`Satır ${row.index} işlem türü`}
                          value={draft.transaction_type}
                          disabled={row.status !== "ready"}
                          onChange={(event) =>
                            updateDraft(row.index, { transaction_type: event.target.value })
                          }
                          className="rounded border border-slate-200 bg-white px-1 py-1"
                        >
                          <option value="">—</option>
                          {TRANSACTION_TYPES.map((type) => (
                            <option key={type} value={type}>
                              {type}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td className="px-2 py-1.5">
                        <span className="font-medium">{row.symbol ?? "—"}</span>
                        {row.transaction_type === "TRANSFER" &&
                        row.transfer_source_currency &&
                        row.transfer_dest_currency ? (
                          <span className="block text-slate-500">
                            {row.transfer_source_currency} → {row.transfer_dest_currency}
                          </span>
                        ) : null}
                        {row.description ? (
                          <span className="block max-w-[180px] truncate text-slate-400">
                            {row.description}
                          </span>
                        ) : null}
                        {row.transaction_type === "BUY" ||
                        row.transaction_type === "SELL" ||
                        row.status === "ready" ? (
                          <select
                            aria-label={`Satır ${row.index} enstrümanı`}
                            value={draft.instrument_id}
                            onChange={(event) =>
                              updateDraft(row.index, { instrument_id: event.target.value })
                            }
                            className="mt-1 block max-w-[180px] rounded border border-slate-200 bg-white px-1 py-1"
                          >
                            <option value="">Enstrüman seç</option>
                            {instruments.map((instrument) => (
                              <option key={instrument.id} value={instrument.id}>
                                {instrument.symbol} · {instrument.exchange} ({instrument.currency})
                              </option>
                            ))}
                          </select>
                        ) : null}
                      </td>
                      <td className="px-2 py-1.5">
                        <input
                          type="text"
                          inputMode="decimal"
                          aria-label={`Satır ${row.index} miktar`}
                          value={draft.quantity}
                          disabled={row.status !== "ready"}
                          onChange={(event) =>
                            updateDraft(row.index, { quantity: event.target.value })
                          }
                          className="w-20 rounded border border-slate-200 px-1 py-1"
                        />
                        {row.currency ? <span className="block text-slate-400">{row.currency}</span> : null}
                      </td>
                      <td className="px-2 py-1.5">
                        <input
                          type="text"
                          inputMode="decimal"
                          aria-label={`Satır ${row.index} fiyat`}
                          value={draft.unit_price}
                          disabled={row.status !== "ready"}
                          onChange={(event) =>
                            updateDraft(row.index, { unit_price: event.target.value })
                          }
                          className="w-20 rounded border border-slate-200 px-1 py-1"
                        />
                      </td>
                      <td className="px-2 py-1.5">
                        <input
                          type="text"
                          inputMode="decimal"
                          aria-label={`Satır ${row.index} komisyon`}
                          value={draft.fee}
                          disabled={row.status !== "ready"}
                          onChange={(event) => updateDraft(row.index, { fee: event.target.value })}
                          className="w-16 rounded border border-slate-200 px-1 py-1"
                        />
                      </td>
                      <td className="px-2 py-1.5">
                        <input
                          type="text"
                          inputMode="decimal"
                          aria-label={`Satır ${row.index} işlem kuru`}
                          value={draft.fx_rate}
                          onChange={(event) => updateDraft(row.index, { fx_rate: event.target.value })}
                          className="w-16 rounded border border-slate-200 px-1 py-1"
                        />
                        {row.fx_rate_file != null ? (
                          <span className="block text-slate-400">
                            Dosya: {formatRate(row.fx_rate_file)}
                          </span>
                        ) : null}
                      </td>
                      <td className="max-w-[220px] px-2 py-1.5">
                        <span
                          className={
                            row.status === "ready"
                              ? "font-medium text-emerald-700"
                              : row.status === "error"
                                ? "font-medium text-red-700"
                                : "font-medium text-amber-700"
                          }
                        >
                          {STATUS_LABELS[row.status] ?? row.status}
                        </span>
                        {row.duplicate_possible ? (
                          <span className="block text-amber-700">
                            Mükerrer olabilir; dahil ederseniz açık onayınızla eklenir.
                          </span>
                        ) : null}
                        {[...row.warnings, ...row.errors].map((message) => (
                          <span key={message} className="block text-slate-500">
                            {message}
                          </span>
                        ))}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {Object.keys(preview.cash_ending_by_currency).length > 0 ? (
            <div>
              <h4 className="text-sm font-semibold text-slate-800">
                Cash Report Son Nakit (mutabakat)
              </h4>
              <ul className="mt-1 space-y-1 text-sm text-slate-600">
                {Object.entries(preview.cash_ending_by_currency).map(([currency, amount]) => (
                  <li key={currency}>
                    {currency}: IBKR {formatMoney(amount, currency)} · tahmini defter{" "}
                    {formatMoney(preview.estimated_cash_by_currency[currency] ?? 0, currency)}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {preview.estimated_positions.length > 0 ? (
            <div>
              <h4 className="text-sm font-semibold text-slate-800">Tahmini Son Pozisyonlar</h4>
              <ul className="mt-1 space-y-1 text-sm text-slate-600">
                {preview.estimated_positions.map((position) => (
                  <li key={position.symbol}>
                    {position.symbol}: {formatQuantity(position.quantity)} adet · ort. maliyet{" "}
                    {formatRate(position.avg_cost)}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {commitMutation.isError ? (
            <p role="alert" className="text-sm text-red-700">
              Aktarım yapılamadı (hiçbir işlem yazılmadı):{" "}
              {portfolioErrorMessage(commitMutation.error)}
            </p>
          ) : null}

          {!confirming ? (
            <button
              type="button"
              onClick={() => setConfirming(true)}
              disabled={includedCount === 0 || commitMutation.isPending}
              className="rounded-md bg-emerald-700 px-4 py-2 text-sm font-medium text-white disabled:cursor-not-allowed disabled:opacity-40"
            >
              Seçili {includedCount} İşlemi Aktar...
            </button>
          ) : (
            <div className="flex flex-wrap items-center gap-3 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3">
              <p className="text-sm text-amber-900">
                {includedCount} işlem, seçili hesaplara yazılacak. Bu işlem geri alınamaz
                (tek tek düzenleme/silme işlem defterinden yapılır). Onaylıyor musunuz?
              </p>
              <button
                type="button"
                onClick={() => void commit()}
                disabled={commitMutation.isPending}
                className="rounded-md bg-emerald-700 px-4 py-2 text-sm font-medium text-white disabled:opacity-40"
              >
                {commitMutation.isPending ? "Aktarılıyor..." : "Evet, Aktar"}
              </button>
              <button
                type="button"
                onClick={() => setConfirming(false)}
                className="rounded-md border border-slate-300 bg-white px-4 py-2 text-sm"
              >
                Vazgeç
              </button>
            </div>
          )}
        </div>
        )
      ) : null}

      {commitMutation.data ? (
        <div className="mt-5 space-y-3" data-testid="import-result">
          <p className="text-sm font-medium text-emerald-800">{resultMessage}</p>
          <p className="text-sm text-slate-600">
            {Object.entries(commitMutation.data.by_type).map(([type, count]) =>
              count > 0 ? `${type}: ${count}` : null,
            ).filter(Boolean).join(" · ")}
          </p>
          {commitMutation.data.overview.positions.length > 0 ? (
            <div>
              <h4 className="text-sm font-semibold text-slate-800">Aktarım Sonrası Pozisyonlar</h4>
              <ul className="mt-1 space-y-1 text-sm text-slate-600">
                {commitMutation.data.overview.positions.map((position) => (
                  <li key={`${position.symbol}-${position.currency}`}>
                    {position.symbol}: {formatQuantity(position.quantity)} · ort. maliyet{" "}
                    {formatMoney(position.avg_cost, position.currency)}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          <div>
            <h4 className="text-sm font-semibold text-slate-800">Aktarım Sonrası Nakit</h4>
            <ul className="mt-1 space-y-1 text-sm text-slate-600">
              {commitMutation.data.overview.accounts.map((account) => (
                <li key={account.account_id}>
                  {account.name}: {formatMoney(account.cash_balance, account.currency)}
                </li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}
    </section>
  );
}
