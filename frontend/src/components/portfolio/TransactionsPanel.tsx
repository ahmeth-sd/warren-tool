import { useState, type FormEvent } from "react";
import type { InstrumentSummary } from "../../api/instruments";
import {
  SUPPORTED_CURRENCIES,
  portfolioErrorMessage,
  useCreateTransaction,
  useDeleteTransaction,
  useTransactions,
  useUpdateTransaction,
  type Currency,
  type ManualAssetRecord,
  type PortfolioAccountView,
  type TransactionPayload,
  type TransactionRecord,
  type TransactionType,
} from "../../api/portfolio";
import { ChartStatus } from "../chart/ChartStatus";
import {
  ASSET_REQUIRED_TRANSACTION_TYPES,
  CASH_ONLY_TRANSACTION_TYPES,
  FEE_ALLOWED_TRANSACTION_TYPES,
  TRANSACTION_TYPE_LABELS,
  TRANSACTION_TYPE_OPTIONS,
  formatMoney,
  formatPortfolioDateTime,
  formatQuantity,
  formatRate,
  transactionReadOnlyReason,
} from "./portfolioFormat";

interface TransactionsPanelProps {
  accounts: PortfolioAccountView[];
  manualAssets: ManualAssetRecord[];
  instruments: InstrumentSummary[];
}

type AssetKindChoice = "instrument" | "manual_asset" | "none";

interface TransactionFormState {
  account_id: string;
  transaction_type: TransactionType;
  executed_at: string;
  quantity: string;
  unit_price: string;
  fee: string;
  fx_rate: string;
  asset_kind: AssetKindChoice;
  instrument_id: string;
  manual_asset_id: string;
  transfer_account_id: string;
  note: string;
  allow_duplicate: boolean;
}

function pad(value: number): string {
  return String(value).padStart(2, "0");
}

function localDateTimeInput(date = new Date()): string {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}`;
}

function toDateTimeInput(iso: string): string {
  const match = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})/.exec(iso);
  return match?.[1] ?? localDateTimeInput();
}

function fromDateTimeInput(value: string): string {
  return value.length === 16 ? `${value}:00` : value;
}

function makeEmptyForm(): TransactionFormState {
  return {
    account_id: "",
    transaction_type: "BUY",
    executed_at: localDateTimeInput(),
    quantity: "",
    unit_price: "",
    fee: "0",
    fx_rate: "",
    asset_kind: "instrument",
    instrument_id: "",
    manual_asset_id: "",
    transfer_account_id: "",
    note: "",
    allow_duplicate: false,
  };
}

function recordAssetLabel(transaction: TransactionRecord): string {
  if (transaction.transaction_type === "TRANSFER") {
    return `→ ${transaction.transfer_account_name ?? "Hedef hesap"}`;
  }
  if (transaction.symbol) {
    return `${transaction.symbol}${transaction.asset_name ? ` · ${transaction.asset_name}` : ""}`;
  }
  if (transaction.transaction_type === "DIVIDEND") {
    return "Nakit temettü";
  }
  return "—";
}

export function TransactionsPanel({
  accounts,
  manualAssets,
  instruments,
}: TransactionsPanelProps) {
  const transactionsQuery = useTransactions();
  const createMutation = useCreateTransaction();
  const updateMutation = useUpdateTransaction();
  const deleteMutation = useDeleteTransaction();

  const [form, setForm] = useState<TransactionFormState>(makeEmptyForm);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [deletingId, setDeletingId] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);

  const isCashOnly = CASH_ONLY_TRANSACTION_TYPES.has(form.transaction_type);
  const isTransfer = form.transaction_type === "TRANSFER";
  const isDividend = form.transaction_type === "DIVIDEND";
  const assetRequired = ASSET_REQUIRED_TRANSACTION_TYPES.has(form.transaction_type);
  const showAssetPicker = !isCashOnly && !isTransfer;
  const effectiveAssetKind: AssetKindChoice = assetRequired
    ? form.asset_kind === "manual_asset"
      ? "manual_asset"
      : "instrument"
    : form.asset_kind;

  const selectedAccountId =
    form.account_id && accounts.some((account) => String(account.account_id) === form.account_id)
      ? form.account_id
      : accounts[0]
        ? String(accounts[0].account_id)
        : "";
  const selectedAccount = accounts.find(
    (account) => String(account.account_id) === selectedAccountId,
  );

  const selectedInstrumentId =
    form.instrument_id &&
    instruments.some((instrument) => String(instrument.id) === form.instrument_id)
      ? form.instrument_id
      : instruments[0]
        ? String(instruments[0].id)
        : "";
  const selectedInstrument = instruments.find(
    (instrument) => String(instrument.id) === selectedInstrumentId,
  );

  const selectedManualAssetId =
    form.manual_asset_id &&
    manualAssets.some((asset) => String(asset.id) === form.manual_asset_id)
      ? form.manual_asset_id
      : manualAssets[0]
        ? String(manualAssets[0].id)
        : "";
  const selectedManualAsset = manualAssets.find(
    (asset) => String(asset.id) === selectedManualAssetId,
  );

  const selectedTransferAccountId =
    form.transfer_account_id &&
    accounts.some((account) => String(account.account_id) === form.transfer_account_id)
      ? form.transfer_account_id
      : "";
  const selectedTransferAccount = accounts.find(
    (account) => String(account.account_id) === selectedTransferAccountId,
  );

  const rawAssetCurrency =
    showAssetPicker && effectiveAssetKind === "instrument"
      ? selectedInstrument?.currency
      : showAssetPicker && effectiveAssetKind === "manual_asset"
        ? selectedManualAsset?.currency
        : undefined;
  const assetCurrency: Currency | undefined =
    rawAssetCurrency && (SUPPORTED_CURRENCIES as readonly string[]).includes(rawAssetCurrency)
      ? (rawAssetCurrency as Currency)
      : undefined;

  const transactionCurrency: Currency =
    isCashOnly || isTransfer || !assetCurrency
      ? (selectedAccount?.currency ?? "TRY")
      : assetCurrency;
  const targetCurrency: Currency | undefined = isTransfer
    ? selectedTransferAccount?.currency
    : transactionCurrency;
  const isCrossCurrency = Boolean(
    selectedAccount && targetCurrency && targetCurrency !== selectedAccount.currency,
  );
  const priceFixed = isCashOnly || isTransfer || isDividend;
  const feeFixed = !FEE_ALLOWED_TRANSACTION_TYPES.has(form.transaction_type);
  const fxRateRequired = isCrossCurrency;
  const availableTransactionTypeOptions =
    editingId == null
      ? TRANSACTION_TYPE_OPTIONS
      : TRANSACTION_TYPE_OPTIONS.filter((option) => option.value !== "TRANSFER");

  const resetForm = () => {
    setForm(makeEmptyForm());
    setEditingId(null);
    setFormError(null);
  };

  const startEdit = (transaction: TransactionRecord) => {
    setEditingId(transaction.id);
    setFormError(null);
    setFeedback(null);
    setForm({
      account_id: String(transaction.account_id),
      transaction_type: transaction.transaction_type,
      executed_at: toDateTimeInput(transaction.executed_at),
      quantity: String(transaction.quantity),
      unit_price: String(transaction.unit_price),
      fee: String(transaction.fee),
      fx_rate: transaction.fx_rate === 1 ? "" : String(transaction.fx_rate),
      asset_kind: transaction.instrument_id
        ? "instrument"
        : transaction.manual_asset_id
          ? "manual_asset"
          : "none",
      instrument_id: transaction.instrument_id ? String(transaction.instrument_id) : "",
      manual_asset_id: transaction.manual_asset_id ? String(transaction.manual_asset_id) : "",
      transfer_account_id: transaction.transfer_account_id
        ? String(transaction.transfer_account_id)
        : "",
      note: transaction.note ?? "",
      allow_duplicate: false,
    });
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setFormError(null);
    setFeedback(null);

    if (!selectedAccount) {
      setFormError("İşlem için bir hesap seçin.");
      return;
    }
    if (isTransfer) {
      if (!selectedTransferAccount) {
        setFormError("Transfer için hedef hesap seçin.");
        return;
      }
      if (selectedTransferAccount.account_id === selectedAccount.account_id) {
        setFormError("Transfer kaynak ve hedef hesap aynı olamaz.");
        return;
      }
    }
    if (showAssetPicker && assetRequired) {
      if (effectiveAssetKind === "instrument" && !selectedInstrument) {
        setFormError("Alış/satış için bir enstrüman seçin.");
        return;
      }
      if (effectiveAssetKind === "manual_asset" && !selectedManualAsset) {
        setFormError("Alış/satış için bir manuel varlık seçin.");
        return;
      }
    }
    if (showAssetPicker && effectiveAssetKind === "instrument" && !selectedInstrument && !isDividend) {
      setFormError("Bir enstrüman seçin.");
      return;
    }
    if (
      showAssetPicker &&
      effectiveAssetKind === "manual_asset" &&
      !selectedManualAsset &&
      !isDividend
    ) {
      setFormError("Bir manuel varlık seçin.");
      return;
    }

    const quantity = Number(form.quantity);
    if (!Number.isFinite(quantity) || quantity <= 0) {
      setFormError("Miktar sıfırdan büyük olmalıdır.");
      return;
    }
    const unitPrice = priceFixed ? 1 : Number(form.unit_price);
    if (!Number.isFinite(unitPrice) || unitPrice <= 0) {
      setFormError("Birim fiyat sıfırdan büyük olmalıdır.");
      return;
    }
    const fee = feeFixed ? 0 : Number(form.fee || "0");
    if (!Number.isFinite(fee) || fee < 0) {
      setFormError("Ücret/komisyon negatif olamaz.");
      return;
    }
    if (!form.executed_at) {
      setFormError("İşlem tarihi zorunludur.");
      return;
    }

    let fxRate: number | null = null;
    if (isCrossCurrency) {
      const parsed = Number(form.fx_rate);
      if (!form.fx_rate.trim() || !Number.isFinite(parsed) || parsed <= 0) {
        setFormError(
          isTransfer
            ? `Farklı para birimli transfer için kur zorunludur (1 ${selectedAccount.currency} = ? ${selectedTransferAccount?.currency}).`
            : `Farklı para birimli işlem için işlem anındaki kur zorunludur (1 ${transactionCurrency} = ? ${selectedAccount.currency}).`,
        );
        return;
      }
      fxRate = parsed;
    }

    const payload: TransactionPayload = {
      account_id: selectedAccount.account_id,
      transaction_type: form.transaction_type,
      executed_at: fromDateTimeInput(form.executed_at),
      quantity,
      unit_price: unitPrice,
      fee,
      currency: transactionCurrency,
      fx_rate: fxRate,
      instrument_id:
        showAssetPicker && effectiveAssetKind === "instrument" && selectedInstrument
          ? selectedInstrument.id
          : null,
      manual_asset_id:
        showAssetPicker && effectiveAssetKind === "manual_asset" && selectedManualAsset
          ? selectedManualAsset.id
          : null,
      transfer_account_id:
        isTransfer && selectedTransferAccount ? selectedTransferAccount.account_id : null,
      note: form.note.trim() || null,
    };

    setSaving(true);
    try {
      if (editingId == null) {
        await createMutation.mutateAsync({
          payload,
          allowDuplicate: form.allow_duplicate,
        });
        setFeedback("İşlem eklendi.");
      } else {
        await updateMutation.mutateAsync({
          transactionId: editingId,
          payload,
          allowDuplicate: form.allow_duplicate,
        });
        setFeedback("İşlem güncellendi ve portföy yeniden hesaplandı.");
      }
      resetForm();
    } catch (error) {
      setFormError(portfolioErrorMessage(error));
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (transactionId: number) => {
    setDeletingId(transactionId);
    setActionError(null);
    try {
      await deleteMutation.mutateAsync(transactionId);
      setConfirmDeleteId(null);
      setFeedback("İşlem silindi ve portföy yeniden hesaplandı.");
      if (editingId === transactionId) {
        resetForm();
      }
    } catch (error) {
      setActionError(portfolioErrorMessage(error));
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <section
      aria-label="İşlem Defteri"
      className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
      data-testid="transactions-panel"
    >
      <h3 className="text-base font-semibold text-slate-900">
        {editingId == null ? "İşlem Ekle" : "İşlemi Düzenle"}
      </h3>
      <p className="mt-0.5 text-xs text-slate-500">
        Tüm pozisyonlar, nakit ve K/Z bu işlem defteri kronolojik olarak yeniden oynatılarak
        hesaplanır. Geçmiş işlemlerin kurları sonradan değiştirilmez.
      </p>

      {accounts.length === 0 ? (
        <p className="mt-3 text-sm text-amber-700">
          İşlem ekleyebilmek için önce yukarıdaki formdan bir hesap oluşturun.
        </p>
      ) : null}

      <form onSubmit={handleSubmit} className="mt-4 grid gap-3 rounded-lg bg-slate-50 p-3 sm:grid-cols-2 lg:grid-cols-4">
        <div>
          <label htmlFor="tx-account" className="block text-xs font-medium text-slate-600">
            Hesap
          </label>
          <select
            id="tx-account"
            value={selectedAccountId}
            onChange={(event) => setForm({ ...form, account_id: event.target.value })}
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          >
            {accounts.length === 0 ? <option value="">Hesap yok</option> : null}
            {accounts.map((account) => (
              <option key={account.account_id} value={account.account_id}>
                {account.name} ({account.currency})
              </option>
            ))}
          </select>
        </div>

        <div>
          <label htmlFor="tx-type" className="block text-xs font-medium text-slate-600">
            İşlem Türü
          </label>
          <select
            id="tx-type"
            value={form.transaction_type}
            onChange={(event) => {
              const nextType = event.target.value as TransactionType;
              setForm({
                ...form,
                transaction_type: nextType,
                asset_kind:
                  ASSET_REQUIRED_TRANSACTION_TYPES.has(nextType) && form.asset_kind === "none"
                    ? "instrument"
                    : form.asset_kind,
              });
            }}
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          >
            {availableTransactionTypeOptions.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label htmlFor="tx-executed" className="block text-xs font-medium text-slate-600">
            İşlem Tarihi / Saati
          </label>
          <input
            id="tx-executed"
            type="datetime-local"
            value={form.executed_at}
            onChange={(event) => setForm({ ...form, executed_at: event.target.value })}
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          />
        </div>

        <div>
          <label htmlFor="tx-quantity" className="block text-xs font-medium text-slate-600">
            {isDividend ? "Temettü Tutarı" : "Miktar"}
          </label>
          <input
            id="tx-quantity"
            type="number"
            step="any"
            min="0"
            value={form.quantity}
            onChange={(event) => setForm({ ...form, quantity: event.target.value })}
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          />
          {isDividend ? (
            <p className="mt-1 text-[11px] text-slate-500">
              Brüt temettü tutarı; birim fiyat 1 kabul edilir.
            </p>
          ) : null}
        </div>

        <div>
          <label htmlFor="tx-price" className="block text-xs font-medium text-slate-600">
            Birim Fiyat
          </label>
          <input
            id="tx-price"
            type="number"
            step="any"
            min="0"
            value={priceFixed ? "1" : form.unit_price}
            disabled={priceFixed}
            onChange={(event) => setForm({ ...form, unit_price: event.target.value })}
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm disabled:bg-slate-100"
          />
        </div>

        <div>
          <label htmlFor="tx-fee" className="block text-xs font-medium text-slate-600">
            Ücret / Komisyon
          </label>
          <input
            id="tx-fee"
            type="number"
            step="any"
            min="0"
            value={feeFixed ? "0" : form.fee}
            disabled={feeFixed}
            onChange={(event) => setForm({ ...form, fee: event.target.value })}
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm disabled:bg-slate-100"
          />
        </div>

        {showAssetPicker ? (
          <div>
            <label htmlFor="tx-asset-kind" className="block text-xs font-medium text-slate-600">
              Varlık Kaynağı
            </label>
            <select
              id="tx-asset-kind"
              value={effectiveAssetKind}
              onChange={(event) =>
                setForm({ ...form, asset_kind: event.target.value as AssetKindChoice })
              }
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            >
              {!assetRequired ? <option value="none">Varlık yok (nakit)</option> : null}
              <option value="instrument">Enstrüman</option>
              <option value="manual_asset">Manuel Varlık</option>
            </select>
          </div>
        ) : null}

        {showAssetPicker && effectiveAssetKind === "instrument" ? (
          <div>
            <label htmlFor="tx-instrument" className="block text-xs font-medium text-slate-600">
              Enstrüman
            </label>
            <select
              id="tx-instrument"
              value={selectedInstrumentId}
              onChange={(event) => setForm({ ...form, instrument_id: event.target.value })}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            >
              {instruments.length === 0 ? <option value="">Enstrüman yok</option> : null}
              {instruments.map((instrument) => (
                <option key={instrument.id} value={instrument.id}>
                  {instrument.symbol} · {instrument.name} ({instrument.currency})
                </option>
              ))}
            </select>
          </div>
        ) : null}

        {showAssetPicker && effectiveAssetKind === "manual_asset" ? (
          <div>
            <label htmlFor="tx-manual-asset" className="block text-xs font-medium text-slate-600">
              Manuel Varlık
            </label>
            <select
              id="tx-manual-asset"
              value={selectedManualAssetId}
              onChange={(event) => setForm({ ...form, manual_asset_id: event.target.value })}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            >
              {manualAssets.length === 0 ? <option value="">Manuel varlık yok</option> : null}
              {manualAssets.map((asset) => (
                <option key={asset.id} value={asset.id}>
                  {asset.symbol} · {asset.name} ({asset.currency})
                </option>
              ))}
            </select>
          </div>
        ) : null}

        {isTransfer ? (
          <div>
            <label htmlFor="tx-transfer-account" className="block text-xs font-medium text-slate-600">
              Hedef Hesap
            </label>
            <select
              id="tx-transfer-account"
              value={selectedTransferAccountId}
              onChange={(event) =>
                setForm({ ...form, transfer_account_id: event.target.value })
              }
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            >
              <option value="">Hedef hesap seçin</option>
              {accounts
                .filter((account) => String(account.account_id) !== selectedAccountId)
                .map((account) => (
                  <option key={account.account_id} value={account.account_id}>
                    {account.name} ({account.currency})
                  </option>
                ))}
            </select>
          </div>
        ) : null}

        <div>
          <span className="block text-xs font-medium text-slate-600">İşlem Para Birimi</span>
          <div className="mt-1 rounded-md border border-slate-200 bg-slate-100 px-2.5 py-1.5 text-sm text-slate-700">
            {transactionCurrency}
          </div>
          <p className="mt-1 text-[11px] text-slate-500">
            {isTransfer
              ? "Kaynak hesabın para birimi."
              : showAssetPicker && assetCurrency
                ? "Seçilen varlığın para birimi."
                : "Hesabın para birimi."}
          </p>
        </div>

        {fxRateRequired ? (
          <div>
            <label htmlFor="tx-fx" className="block text-xs font-medium text-slate-600">
              İşlem Anı Döviz Kuru (1 {transactionCurrency} = ? {selectedAccount?.currency})
            </label>
            <input
              id="tx-fx"
              type="number"
              step="any"
              min="0"
              value={form.fx_rate}
              onChange={(event) => setForm({ ...form, fx_rate: event.target.value })}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
              placeholder="Örn. 32.50"
            />
            <p className="mt-1 text-[11px] text-slate-500">
              {isTransfer
                ? `1 ${selectedAccount?.currency} = kaç ${targetCurrency}?`
                : `1 ${transactionCurrency} = kaç ${selectedAccount?.currency}?`}{" "}
              Kur tahmin edilmez; işlem anındaki değeri girin.
            </p>
          </div>
        ) : null}

        <div className="sm:col-span-2">
          <label htmlFor="tx-note" className="block text-xs font-medium text-slate-600">
            Not (opsiyonel)
          </label>
          <input
            id="tx-note"
            value={form.note}
            onChange={(event) => setForm({ ...form, note: event.target.value })}
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          />
        </div>

        <label className="flex items-center gap-2 text-xs font-medium text-slate-700 sm:col-span-2 lg:col-span-4">
          <input
            type="checkbox"
            checked={form.allow_duplicate}
            onChange={(event) =>
              setForm({ ...form, allow_duplicate: event.target.checked })
            }
          />
          Mükerrer kayda izin ver (aynı işlem bilinçli olarak iki kez giriliyorsa)
        </label>

        {formError ? (
          <p role="alert" className="text-sm text-rose-700 sm:col-span-2 lg:col-span-4">
            {formError}
          </p>
        ) : null}
        {feedback ? (
          <p role="status" className="text-sm text-emerald-700 sm:col-span-2 lg:col-span-4">
            {feedback}
          </p>
        ) : null}

        <div className="flex flex-wrap gap-2 sm:col-span-2 lg:col-span-4">
          <button
            type="submit"
            disabled={saving || accounts.length === 0}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
          >
            {saving
              ? "Kaydediliyor..."
              : editingId == null
                ? "İşlem Ekle"
                : "İşlemi Güncelle"}
          </button>
          {editingId != null ? (
            <button
              type="button"
              onClick={resetForm}
              className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700"
            >
              Düzenlemeyi İptal Et
            </button>
          ) : null}
        </div>
      </form>

      <div className="mt-6">
        <h4 className="text-sm font-semibold text-slate-900">İşlem Geçmişi</h4>
        {transactionsQuery.isLoading ? (
          <div className="mt-3">
            <ChartStatus variant="loading" title="İşlemler yükleniyor..." />
          </div>
        ) : transactionsQuery.isError ? (
          <div className="mt-3">
            <ChartStatus
              variant="error"
              title="İşlem geçmişi alınamadı"
              message={portfolioErrorMessage(transactionsQuery.error)}
              onRetry={() => void transactionsQuery.refetch()}
            />
          </div>
        ) : (
          <>
            {actionError ? (
              <p role="alert" className="mt-2 text-sm text-rose-700">
                {actionError}
              </p>
            ) : null}
            {(transactionsQuery.data ?? []).length === 0 ? (
              <p className="mt-3 text-sm text-slate-500" data-testid="transactions-empty">
                Henüz işlem kaydı yok.
              </p>
            ) : (
              <div className="mt-3 overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-sm">
                  <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
                    <tr>
                      <th className="px-3 py-2 font-medium">Tarih</th>
                      <th className="px-3 py-2 font-medium">Tür</th>
                      <th className="px-3 py-2 font-medium">Hesap</th>
                      <th className="px-3 py-2 font-medium">Varlık / Hedef</th>
                      <th className="px-3 py-2 text-right font-medium">Miktar</th>
                      <th className="px-3 py-2 text-right font-medium">Birim Fiyat</th>
                      <th className="px-3 py-2 text-right font-medium">Ücret</th>
                      <th className="px-3 py-2 font-medium">Para Birimi</th>
                      <th className="px-3 py-2 text-right font-medium">Kur</th>
                      <th className="px-3 py-2 font-medium">Not</th>
                      <th className="px-3 py-2 font-medium">İşlemler</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {(transactionsQuery.data ?? []).map((transaction) => {
                      const readOnlyReason = transactionReadOnlyReason(transaction);
                      return (
                      <tr
                        key={transaction.id}
                        data-testid={`transaction-row-${transaction.id}`}
                      >
                        <td className="px-3 py-2.5 text-xs text-slate-600">
                          {formatPortfolioDateTime(transaction.executed_at)}
                        </td>
                        <td className="px-3 py-2.5">
                          <span className="inline-flex rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-700">
                            {TRANSACTION_TYPE_LABELS[transaction.transaction_type] ??
                              transaction.transaction_type}
                          </span>
                        </td>
                        <td className="px-3 py-2.5 text-slate-700">{transaction.account_name}</td>
                        <td className="px-3 py-2.5 text-slate-700">
                          {recordAssetLabel(transaction)}
                        </td>
                        <td className="px-3 py-2.5 text-right font-medium">
                          {formatQuantity(transaction.quantity)}
                        </td>
                        <td className="px-3 py-2.5 text-right">
                          {formatMoney(transaction.unit_price, transaction.currency)}
                        </td>
                        <td className="px-3 py-2.5 text-right">
                          {formatMoney(transaction.fee, transaction.currency)}
                        </td>
                        <td className="px-3 py-2.5 font-medium text-slate-700">
                          {transaction.currency}
                        </td>
                        <td className="px-3 py-2.5 text-right">
                          {formatRate(transaction.fx_rate)}
                        </td>
                        <td className="px-3 py-2.5 text-xs text-slate-500">
                          {transaction.note ?? "—"}
                        </td>
                        <td className="px-3 py-2.5">
                          {readOnlyReason ? (
                            <div
                              data-testid={`transaction-readonly-${transaction.id}`}
                              title={readOnlyReason}
                              className="max-w-[240px]"
                            >
                              <span className="inline-flex rounded-full border border-slate-300 bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
                                Salt okunur
                              </span>
                              <span className="mt-1 block text-xs text-slate-500">
                                {readOnlyReason}
                              </span>
                            </div>
                          ) : (
                            <div className="flex flex-wrap items-center gap-2">
                              <button
                                type="button"
                                onClick={() => startEdit(transaction)}
                                className="rounded-md border border-slate-300 px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                              >
                                Düzenle
                              </button>
                              {confirmDeleteId === transaction.id ? (
                                <>
                                  <button
                                    type="button"
                                    disabled={deletingId === transaction.id}
                                    onClick={() => void handleDelete(transaction.id)}
                                    className="rounded-md border border-rose-300 bg-rose-50 px-2 py-1 text-xs font-medium text-rose-700"
                                  >
                                    {deletingId === transaction.id ? "Siliniyor..." : "Onayla"}
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => setConfirmDeleteId(null)}
                                    className="rounded-md border border-slate-300 px-2 py-1 text-xs font-medium text-slate-600"
                                  >
                                    Vazgeç
                                  </button>
                                </>
                              ) : (
                                <button
                                  type="button"
                                  onClick={() => setConfirmDeleteId(transaction.id)}
                                  className="rounded-md border border-rose-300 px-2 py-1 text-xs font-medium text-rose-700 hover:bg-rose-50"
                                >
                                  Sil
                                </button>
                              )}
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
          </>
        )}
      </div>

      <p className="mt-4 text-xs text-slate-500">
        Desteklenen para birimleri: {SUPPORTED_CURRENCIES.join(", ")}. Aynı işlem bilgileriyle
        mükerrer kayıt engellenir; bilinçli tekrar için onay kutusunu kullanın.
      </p>
    </section>
  );
}
