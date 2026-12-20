import { useState, type FormEvent } from "react";
import {
  SUPPORTED_CURRENCIES,
  portfolioErrorMessage,
  useCreateManualAsset,
  useCreateManualAssetValuation,
  useDeleteManualAsset,
  useManualAssetValuations,
  useManualAssets,
  useUpdateManualAsset,
  type Currency,
  type ManualAssetRecord,
  type ManualAssetType,
} from "../../api/portfolio";
import { ChartStatus } from "../chart/ChartStatus";
import {
  CURRENCY_LABELS,
  formatMoney,
  formatPortfolioDate,
  formatRate,
  manualAssetTypeLabel,
  manualAssetTypeOptions,
} from "./portfolioFormat";

interface ManualAssetsPanelProps {
  selectedId: number | null;
  onSelect: (manualAssetId: number | null) => void;
}

interface AssetFormState {
  symbol: string;
  name: string;
  asset_type: ManualAssetType;
  currency: Currency;
  unit: string;
  note: string;
}

const EMPTY_ASSET_FORM: AssetFormState = {
  symbol: "",
  name: "",
  asset_type: "gold",
  currency: "TRY",
  unit: "gram",
  note: "",
};

function todayInput(): string {
  const now = new Date();
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

export function ManualAssetsPanel({ selectedId, onSelect }: ManualAssetsPanelProps) {
  const assetsQuery = useManualAssets();
  const createMutation = useCreateManualAsset();
  const updateMutation = useUpdateManualAsset();
  const deleteMutation = useDeleteManualAsset();
  const valuationMutation = useCreateManualAssetValuation();
  const valuationsQuery = useManualAssetValuations(selectedId);

  const [form, setForm] = useState<AssetFormState>(EMPTY_ASSET_FORM);
  const [formError, setFormError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editForm, setEditForm] = useState<AssetFormState | null>(null);
  const [editError, setEditError] = useState<string | null>(null);
  const [savingEdit, setSavingEdit] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [deletingId, setDeletingId] = useState<number | null>(null);

  const [valuationDate, setValuationDate] = useState(todayInput);
  const [valuationPrice, setValuationPrice] = useState("");
  const [valuationNote, setValuationNote] = useState("");
  const [valuationError, setValuationError] = useState<string | null>(null);
  const [valuationFeedback, setValuationFeedback] = useState<string | null>(null);
  const [savingValuation, setSavingValuation] = useState(false);

  const assets = assetsQuery.data ?? [];
  const selectedAsset = assets.find((asset) => asset.id === selectedId) ?? null;

  const selectAsset = (manualAssetId: number | null) => {
    setValuationDate(todayInput());
    setValuationPrice("");
    setValuationNote("");
    setValuationError(null);
    setValuationFeedback(null);
    onSelect(manualAssetId);
  };

  const handleCreate = async (event: FormEvent) => {
    event.preventDefault();
    setFormError(null);
    setFeedback(null);
    if (!form.symbol.trim() || !form.name.trim()) {
      setFormError("Sembol ve varlık adı zorunludur.");
      return;
    }
    try {
      const created = await createMutation.mutateAsync({
        symbol: form.symbol.trim(),
        name: form.name.trim(),
        asset_type: form.asset_type,
        currency: form.currency,
        unit: form.unit.trim() || "adet",
        note: form.note.trim() || null,
      });
      setForm(EMPTY_ASSET_FORM);
      setFeedback(`Manuel varlık eklendi: ${created.name}`);
      selectAsset(created.id);
    } catch (error) {
      setFormError(portfolioErrorMessage(error));
    }
  };

  const startEdit = (asset: ManualAssetRecord) => {
    setEditingId(asset.id);
    setEditError(null);
    setActionError(null);
    setEditForm({
      symbol: asset.symbol,
      name: asset.name,
      asset_type: (["gold", "ppf", "other"].includes(asset.asset_type)
        ? asset.asset_type
        : "other") as ManualAssetType,
      currency: (SUPPORTED_CURRENCIES as readonly string[]).includes(asset.currency)
        ? (asset.currency as Currency)
        : "TRY",
      unit: asset.unit,
      note: asset.note ?? "",
    });
  };

  const cancelEdit = () => {
    setEditingId(null);
    setEditForm(null);
    setEditError(null);
  };

  const handleUpdate = async (event: FormEvent) => {
    event.preventDefault();
    if (editingId == null || editForm == null) {
      return;
    }
    if (!editForm.symbol.trim() || !editForm.name.trim()) {
      setEditError("Sembol ve varlık adı zorunludur.");
      return;
    }
    setSavingEdit(true);
    setEditError(null);
    try {
      await updateMutation.mutateAsync({
        manualAssetId: editingId,
        payload: {
          symbol: editForm.symbol.trim(),
          name: editForm.name.trim(),
          asset_type: editForm.asset_type,
          currency: editForm.currency,
          unit: editForm.unit.trim() || "adet",
          note: editForm.note.trim() || null,
        },
      });
      setFeedback("Manuel varlık güncellendi.");
      cancelEdit();
    } catch (error) {
      setEditError(portfolioErrorMessage(error));
    } finally {
      setSavingEdit(false);
    }
  };

  const handleDelete = async (manualAssetId: number) => {
    setDeletingId(manualAssetId);
    setActionError(null);
    try {
      await deleteMutation.mutateAsync(manualAssetId);
      setConfirmDeleteId(null);
      setFeedback("Manuel varlık silindi.");
      if (selectedId === manualAssetId) {
        selectAsset(null);
      }
      if (editingId === manualAssetId) {
        cancelEdit();
      }
    } catch (error) {
      setActionError(portfolioErrorMessage(error));
    } finally {
      setDeletingId(null);
    }
  };

  const handleAddValuation = async (event: FormEvent) => {
    event.preventDefault();
    if (!selectedAsset) {
      return;
    }
    setValuationError(null);
    setValuationFeedback(null);
    const price = Number(valuationPrice);
    if (!valuationDate) {
      setValuationError("Değerleme tarihi zorunludur.");
      return;
    }
    if (!Number.isFinite(price) || price <= 0) {
      setValuationError("Birim değer sıfırdan büyük olmalıdır.");
      return;
    }
    setSavingValuation(true);
    try {
      await valuationMutation.mutateAsync({
        manualAssetId: selectedAsset.id,
        payload: {
          valuation_date: valuationDate,
          unit_price: price,
          note: valuationNote.trim() || null,
        },
      });
      setValuationPrice("");
      setValuationNote("");
      setValuationFeedback("Değerleme eklendi. Eski değerlemeler değiştirilmez.");
    } catch (error) {
      setValuationError(portfolioErrorMessage(error));
    } finally {
      setSavingValuation(false);
    }
  };

  return (
    <section
      aria-label="Manuel Varlıklar"
      className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
      data-testid="manual-assets-panel"
    >
      <h3 className="text-base font-semibold text-slate-900">Manuel Varlıklar</h3>
      <p className="mt-0.5 text-xs text-slate-500">
        Altın, PPF ve benzeri varlıklar piyasa verisi sağlayıcısına zorlanmaz. Değer geçmişi
        yalnızca ekleme yapılarak büyür; eski değerlemelerin üzerine yazılmaz.
      </p>

      <form
        onSubmit={handleCreate}
        className="mt-4 grid gap-3 rounded-lg bg-slate-50 p-3 sm:grid-cols-2 lg:grid-cols-6"
      >
        <div>
          <label htmlFor="manual-symbol" className="block text-xs font-medium text-slate-600">
            Sembol
          </label>
          <input
            id="manual-symbol"
            value={form.symbol}
            onChange={(event) => setForm({ ...form, symbol: event.target.value })}
            placeholder="Örn. ALTIN"
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="manual-name" className="block text-xs font-medium text-slate-600">
            Varlık Adı
          </label>
          <input
            id="manual-name"
            value={form.name}
            onChange={(event) => setForm({ ...form, name: event.target.value })}
            placeholder="Örn. Cumhuriyet Altını"
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="manual-type" className="block text-xs font-medium text-slate-600">
            Varlık Türü
          </label>
          <select
            id="manual-type"
            value={form.asset_type}
            onChange={(event) =>
              setForm({ ...form, asset_type: event.target.value as ManualAssetType })
            }
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          >
            {manualAssetTypeOptions().map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="manual-currency" className="block text-xs font-medium text-slate-600">
            Para Birimi
          </label>
          <select
            id="manual-currency"
            value={form.currency}
            onChange={(event) => setForm({ ...form, currency: event.target.value as Currency })}
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          >
            {SUPPORTED_CURRENCIES.map((currency) => (
              <option key={currency} value={currency}>
                {CURRENCY_LABELS[currency] ?? currency}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="manual-unit" className="block text-xs font-medium text-slate-600">
            Birim
          </label>
          <input
            id="manual-unit"
            value={form.unit}
            onChange={(event) => setForm({ ...form, unit: event.target.value })}
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="manual-note" className="block text-xs font-medium text-slate-600">
            Not
          </label>
          <input
            id="manual-note"
            value={form.note}
            onChange={(event) => setForm({ ...form, note: event.target.value })}
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          />
        </div>
        <div className="sm:col-span-2 lg:col-span-6">
          <button
            type="submit"
            disabled={createMutation.isPending}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
          >
            {createMutation.isPending ? "Ekleniyor..." : "Manuel Varlık Ekle"}
          </button>
        </div>
      </form>

      {formError ? (
        <p role="alert" className="mt-2 text-sm text-rose-700">
          {formError}
        </p>
      ) : null}
      {actionError ? (
        <p role="alert" className="mt-2 text-sm text-rose-700">
          {actionError}
        </p>
      ) : null}
      {feedback ? (
        <p role="status" className="mt-2 text-sm text-emerald-700">
          {feedback}
        </p>
      ) : null}

      {editingId != null && editForm != null ? (
        <form
          onSubmit={handleUpdate}
          className="mt-4 grid gap-3 rounded-lg border border-sky-200 bg-sky-50 p-3 sm:grid-cols-2 lg:grid-cols-6"
          data-testid="manual-asset-edit-form"
        >
          <h4 className="text-sm font-semibold text-slate-800 sm:col-span-2 lg:col-span-6">
            Manuel Varlığı Düzenle
          </h4>
          <div>
            <label htmlFor="edit-manual-symbol" className="block text-xs font-medium text-slate-600">
              Sembol
            </label>
            <input
              id="edit-manual-symbol"
              value={editForm.symbol}
              onChange={(event) => setEditForm({ ...editForm, symbol: event.target.value })}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            />
          </div>
          <div>
            <label htmlFor="edit-manual-name" className="block text-xs font-medium text-slate-600">
              Varlık Adı
            </label>
            <input
              id="edit-manual-name"
              value={editForm.name}
              onChange={(event) => setEditForm({ ...editForm, name: event.target.value })}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            />
          </div>
          <div>
            <label htmlFor="edit-manual-type" className="block text-xs font-medium text-slate-600">
              Varlık Türü
            </label>
            <select
              id="edit-manual-type"
              value={editForm.asset_type}
              onChange={(event) =>
                setEditForm({ ...editForm, asset_type: event.target.value as ManualAssetType })
              }
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            >
              {manualAssetTypeOptions().map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="edit-manual-currency" className="block text-xs font-medium text-slate-600">
              Para Birimi
            </label>
            <select
              id="edit-manual-currency"
              value={editForm.currency}
              onChange={(event) =>
                setEditForm({ ...editForm, currency: event.target.value as Currency })
              }
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            >
              {SUPPORTED_CURRENCIES.map((currency) => (
                <option key={currency} value={currency}>
                  {CURRENCY_LABELS[currency] ?? currency}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="edit-manual-unit" className="block text-xs font-medium text-slate-600">
              Birim
            </label>
            <input
              id="edit-manual-unit"
              value={editForm.unit}
              onChange={(event) => setEditForm({ ...editForm, unit: event.target.value })}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            />
          </div>
          <div>
            <label htmlFor="edit-manual-note" className="block text-xs font-medium text-slate-600">
              Not
            </label>
            <input
              id="edit-manual-note"
              value={editForm.note}
              onChange={(event) => setEditForm({ ...editForm, note: event.target.value })}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            />
          </div>
          {editError ? (
            <p role="alert" className="text-sm text-rose-700 sm:col-span-2 lg:col-span-6">
              {editError}
            </p>
          ) : null}
          <div className="flex gap-2 sm:col-span-2 lg:col-span-6">
            <button
              type="submit"
              disabled={savingEdit}
              className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
            >
              {savingEdit ? "Kaydediliyor..." : "Kaydet"}
            </button>
            <button
              type="button"
              onClick={cancelEdit}
              className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700"
            >
              Vazgeç
            </button>
          </div>
        </form>
      ) : null}

      {assetsQuery.isLoading ? (
        <div className="mt-4">
          <ChartStatus variant="loading" title="Manuel varlıklar yükleniyor..." />
        </div>
      ) : assetsQuery.isError ? (
        <div className="mt-4">
          <ChartStatus
            variant="error"
            title="Manuel varlıklar alınamadı"
            message={portfolioErrorMessage(assetsQuery.error)}
            onRetry={() => void assetsQuery.refetch()}
          />
        </div>
      ) : assets.length === 0 ? (
        <p className="mt-4 text-sm text-slate-500" data-testid="manual-assets-empty">
          Henüz manuel varlık yok.
        </p>
      ) : (
        <div className="mt-4 overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-3 py-2 font-medium">Varlık</th>
                <th className="px-3 py-2 font-medium">Tür</th>
                <th className="px-3 py-2 font-medium">Para Birimi</th>
                <th className="px-3 py-2 text-right font-medium">Son Değerleme</th>
                <th className="px-3 py-2 font-medium">Tarih</th>
                <th className="px-3 py-2 font-medium">İşlemler</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {assets.map((asset) => {
                const latest = asset.latest_valuation;
                const isSelected = asset.id === selectedId;
                return (
                  <tr
                    key={asset.id}
                    data-testid={`manual-asset-row-${asset.id}`}
                    className={isSelected ? "bg-sky-50" : undefined}
                  >
                    <td className="px-3 py-2.5">
                      <div className="font-semibold text-slate-900">{asset.symbol}</div>
                      <div className="text-xs text-slate-600">
                        {asset.name} · {asset.unit}
                      </div>
                      {asset.note ? (
                        <div className="text-xs text-slate-500">{asset.note}</div>
                      ) : null}
                    </td>
                    <td className="px-3 py-2.5 text-slate-700">
                      {manualAssetTypeLabel(asset.asset_type)}
                    </td>
                    <td className="px-3 py-2.5 font-medium text-slate-700">{asset.currency}</td>
                    <td className="px-3 py-2.5 text-right">
                      {latest ? (
                        <>
                          <div className="font-medium">
                            {formatMoney(latest.unit_price, asset.currency)}
                          </div>
                          <div className="text-xs text-slate-500">
                            1 {asset.unit} · {latest.source === "manual" ? "manuel" : latest.source}
                          </div>
                        </>
                      ) : (
                        <span className="text-amber-700" data-testid="manual-valuation-missing">
                          Değerleme yok
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-xs text-slate-600">
                      {latest ? formatPortfolioDate(latest.valuation_date) : "—"}
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          onClick={() => selectAsset(isSelected ? null : asset.id)}
                          className="rounded-md border border-sky-300 bg-sky-50 px-2 py-1 text-xs font-medium text-sky-800 hover:bg-sky-100"
                        >
                          {isSelected ? "Geçmişi Kapat" : "Değerleme Geçmişi"}
                        </button>
                        <button
                          type="button"
                          onClick={() => startEdit(asset)}
                          className="rounded-md border border-slate-300 px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                        >
                          Düzenle
                        </button>
                        {confirmDeleteId === asset.id ? (
                          <>
                            <button
                              type="button"
                              disabled={deletingId === asset.id}
                              onClick={() => void handleDelete(asset.id)}
                              className="rounded-md border border-rose-300 bg-rose-50 px-2 py-1 text-xs font-medium text-rose-700"
                            >
                              {deletingId === asset.id ? "Siliniyor..." : "Onayla"}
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
                            onClick={() => setConfirmDeleteId(asset.id)}
                            className="rounded-md border border-rose-300 px-2 py-1 text-xs font-medium text-rose-700 hover:bg-rose-50"
                          >
                            Sil
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {selectedAsset ? (
        <div
          className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-3"
          data-testid="manual-asset-valuations"
        >
          <h4 className="text-sm font-semibold text-slate-900">
            Değerleme Geçmişi — {selectedAsset.symbol} ({selectedAsset.currency} / {selectedAsset.unit})
          </h4>
          <form onSubmit={handleAddValuation} className="mt-3 grid gap-3 sm:grid-cols-4">
            <div>
              <label htmlFor="valuation-date" className="block text-xs font-medium text-slate-600">
                Değerleme Tarihi
              </label>
              <input
                id="valuation-date"
                type="date"
                value={valuationDate}
                onChange={(event) => setValuationDate(event.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
              />
            </div>
            <div>
              <label htmlFor="valuation-price" className="block text-xs font-medium text-slate-600">
                Birim Değer ({selectedAsset.currency})
              </label>
              <input
                id="valuation-price"
                type="number"
                step="any"
                min="0"
                value={valuationPrice}
                onChange={(event) => setValuationPrice(event.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
              />
            </div>
            <div>
              <label htmlFor="valuation-note" className="block text-xs font-medium text-slate-600">
                Not
              </label>
              <input
                id="valuation-note"
                value={valuationNote}
                onChange={(event) => setValuationNote(event.target.value)}
                className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
              />
            </div>
            <div className="flex items-end">
              <button
                type="submit"
                disabled={savingValuation}
                className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
              >
                {savingValuation ? "Ekleniyor..." : "Değerleme Ekle"}
              </button>
            </div>
            {valuationError ? (
              <p role="alert" className="text-sm text-rose-700 sm:col-span-4">
                {valuationError}
              </p>
            ) : null}
            {valuationFeedback ? (
              <p role="status" className="text-sm text-emerald-700 sm:col-span-4">
                {valuationFeedback}
              </p>
            ) : null}
          </form>

          <div className="mt-4">
            {valuationsQuery.isLoading ? (
              <ChartStatus variant="loading" title="Değerlemeler yükleniyor..." />
            ) : valuationsQuery.isError ? (
              <ChartStatus
                variant="error"
                title="Değerlemeler alınamadı"
                message={portfolioErrorMessage(valuationsQuery.error)}
                onRetry={() => void valuationsQuery.refetch()}
              />
            ) : (valuationsQuery.data ?? []).length === 0 ? (
              <p className="text-sm text-slate-500" data-testid="valuations-empty">
                Bu varlık için henüz değerleme yok.
              </p>
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-sm">
                  <thead className="bg-white text-left text-xs uppercase tracking-wide text-slate-500">
                    <tr>
                      <th className="px-3 py-2 font-medium">Tarih</th>
                      <th className="px-3 py-2 text-right font-medium">Birim Değer</th>
                      <th className="px-3 py-2 font-medium">Kaynak</th>
                      <th className="px-3 py-2 font-medium">Not</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {(valuationsQuery.data ?? []).map((valuation) => (
                      <tr key={valuation.id} data-testid={`valuation-row-${valuation.id}`}>
                        <td className="px-3 py-2 text-slate-700">
                          {formatPortfolioDate(valuation.valuation_date)}
                        </td>
                        <td className="px-3 py-2 text-right font-medium">
                          {formatMoney(valuation.unit_price, selectedAsset.currency)}
                        </td>
                        <td className="px-3 py-2 text-xs text-slate-600">
                          {valuation.source === "manual" ? "manuel" : valuation.source}
                        </td>
                        <td className="px-3 py-2 text-xs text-slate-500">
                          {valuation.note ?? "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      ) : null}

      <div className="mt-4 grid gap-2 text-xs text-slate-600 sm:grid-cols-3">
        <div>
          <span className="font-medium text-slate-700">Değerleme kuru değil:</span> Manuel
          varlıkların değeri birim değerlemedir.
        </div>
        <div>
          <span className="font-medium text-slate-700">Eski kayıtlar korunur:</span> Geçmiş
          değerlemeler salt okunur geçmiş olarak saklanır.
        </div>
        <div>
          <span className="font-medium text-slate-700">Kaynak:</span>{" "}
          {formatRate(selectedAsset?.latest_valuation?.unit_price ?? null)} birim değer, manuel
          kayıt.
        </div>
      </div>
    </section>
  );
}
