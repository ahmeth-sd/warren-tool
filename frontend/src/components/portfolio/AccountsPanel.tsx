import { useState, type FormEvent } from "react";
import {
  ACCOUNT_TYPES,
  SUPPORTED_CURRENCIES,
  portfolioErrorMessage,
  useCreateAccount,
  useDeleteAccount,
  useUpdateAccount,
  type AccountType,
  type Currency,
  type PortfolioAccountView,
} from "../../api/portfolio";
import { accountTypeLabel, CURRENCY_LABELS, formatMoney } from "./portfolioFormat";

interface AccountsPanelProps {
  accounts: PortfolioAccountView[];
  displayCurrency: string;
}

interface AccountFormState {
  name: string;
  currency: Currency;
  account_type: AccountType;
  broker: string;
  note: string;
}

const EMPTY_FORM: AccountFormState = {
  name: "",
  currency: "TRY",
  account_type: "broker",
  broker: "",
  note: "",
};

interface EditFormState extends AccountFormState {
  is_active: boolean;
}

export function AccountsPanel({ accounts, displayCurrency }: AccountsPanelProps) {
  const createMutation = useCreateAccount();
  const updateMutation = useUpdateAccount();
  const deleteMutation = useDeleteAccount();

  const [form, setForm] = useState<AccountFormState>(EMPTY_FORM);
  const [formError, setFormError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editForm, setEditForm] = useState<EditFormState | null>(null);
  const [editError, setEditError] = useState<string | null>(null);
  const [savingEdit, setSavingEdit] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [deletingId, setDeletingId] = useState<number | null>(null);

  const handleCreate = async (event: FormEvent) => {
    event.preventDefault();
    setFormError(null);
    setFeedback(null);
    if (!form.name.trim()) {
      setFormError("Hesap adı zorunludur.");
      return;
    }
    try {
      const created = await createMutation.mutateAsync({
        name: form.name.trim(),
        currency: form.currency,
        account_type: form.account_type,
        broker: form.broker.trim() || null,
        note: form.note.trim() || null,
      });
      setForm(EMPTY_FORM);
      setFeedback(`Hesap eklendi: ${created.name}`);
    } catch (error) {
      setFormError(portfolioErrorMessage(error));
    }
  };

  const startEdit = (account: PortfolioAccountView) => {
    setEditingId(account.account_id);
    setEditError(null);
    setActionError(null);
    setEditForm({
      name: account.name,
      currency: account.currency,
      account_type: (ACCOUNT_TYPES as readonly string[]).includes(account.account_type)
        ? (account.account_type as AccountType)
        : "other",
      broker: account.broker ?? "",
      note: account.note ?? "",
      is_active: account.is_active,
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
    if (!editForm.name.trim()) {
      setEditError("Hesap adı zorunludur.");
      return;
    }
    setSavingEdit(true);
    setEditError(null);
    try {
      const updated = await updateMutation.mutateAsync({
        accountId: editingId,
        payload: {
          name: editForm.name.trim(),
          currency: editForm.currency,
          account_type: editForm.account_type,
          broker: editForm.broker.trim() || null,
          note: editForm.note.trim() || null,
          is_active: editForm.is_active,
        },
      });
      setFeedback(`Hesap güncellendi: ${updated.name}`);
      cancelEdit();
    } catch (error) {
      setEditError(portfolioErrorMessage(error));
    } finally {
      setSavingEdit(false);
    }
  };

  const handleDelete = async (accountId: number) => {
    setDeletingId(accountId);
    setActionError(null);
    try {
      await deleteMutation.mutateAsync(accountId);
      setConfirmDeleteId(null);
      setFeedback("Hesap silindi.");
    } catch (error) {
      setActionError(portfolioErrorMessage(error));
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <section
      aria-label="Hesaplar"
      className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
      data-testid="accounts-panel"
    >
      <h3 className="text-base font-semibold text-slate-900">Hesaplar</h3>
      <p className="mt-0.5 text-xs text-slate-500">
        Her hesabın bir para birimi vardır; nakit bakiyesi işlem defterinden türetilir ve negatif
        olabilir.
      </p>

      <form onSubmit={handleCreate} className="mt-4 grid gap-3 rounded-lg bg-slate-50 p-3 sm:grid-cols-2 lg:grid-cols-5">
        <div>
          <label htmlFor="account-name" className="block text-xs font-medium text-slate-600">
            Hesap Adı
          </label>
          <input
            id="account-name"
            value={form.name}
            onChange={(event) => setForm({ ...form, name: event.target.value })}
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            placeholder="Örn. Aracı Kurum"
          />
        </div>
        <div>
          <label htmlFor="account-currency" className="block text-xs font-medium text-slate-600">
            Para Birimi
          </label>
          <select
            id="account-currency"
            value={form.currency}
            onChange={(event) =>
              setForm({ ...form, currency: event.target.value as Currency })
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
          <label htmlFor="account-type" className="block text-xs font-medium text-slate-600">
            Hesap Türü
          </label>
          <select
            id="account-type"
            value={form.account_type}
            onChange={(event) =>
              setForm({ ...form, account_type: event.target.value as AccountType })
            }
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          >
            {ACCOUNT_TYPES.map((type) => (
              <option key={type} value={type}>
                {accountTypeLabel(type)}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="account-broker" className="block text-xs font-medium text-slate-600">
            Kurum (opsiyonel)
          </label>
          <input
            id="account-broker"
            value={form.broker}
            onChange={(event) => setForm({ ...form, broker: event.target.value })}
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="account-note" className="block text-xs font-medium text-slate-600">
            Not (opsiyonel)
          </label>
          <input
            id="account-note"
            value={form.note}
            onChange={(event) => setForm({ ...form, note: event.target.value })}
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          />
        </div>
        <div className="sm:col-span-2 lg:col-span-5">
          <button
            type="submit"
            disabled={createMutation.isPending}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
          >
            {createMutation.isPending ? "Hesap ekleniyor..." : "Hesap Ekle"}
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
          className="mt-4 grid gap-3 rounded-lg border border-sky-200 bg-sky-50 p-3 sm:grid-cols-2 lg:grid-cols-5"
          data-testid="account-edit-form"
        >
          <h4 className="text-sm font-semibold text-slate-800 sm:col-span-2 lg:col-span-5">
            Hesabı Düzenle
          </h4>
          <div>
            <label htmlFor="edit-account-name" className="block text-xs font-medium text-slate-600">
              Hesap Adı
            </label>
            <input
              id="edit-account-name"
              value={editForm.name}
              onChange={(event) => setEditForm({ ...editForm, name: event.target.value })}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            />
          </div>
          <div>
            <label htmlFor="edit-account-currency" className="block text-xs font-medium text-slate-600">
              Para Birimi
            </label>
            <select
              id="edit-account-currency"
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
            <label htmlFor="edit-account-type" className="block text-xs font-medium text-slate-600">
              Hesap Türü
            </label>
            <select
              id="edit-account-type"
              value={editForm.account_type}
              onChange={(event) =>
                setEditForm({ ...editForm, account_type: event.target.value as AccountType })
              }
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            >
              {ACCOUNT_TYPES.map((type) => (
                <option key={type} value={type}>
                  {accountTypeLabel(type)}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="edit-account-broker" className="block text-xs font-medium text-slate-600">
              Kurum
            </label>
            <input
              id="edit-account-broker"
              value={editForm.broker}
              onChange={(event) => setEditForm({ ...editForm, broker: event.target.value })}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            />
          </div>
          <div>
            <label htmlFor="edit-account-note" className="block text-xs font-medium text-slate-600">
              Not
            </label>
            <input
              id="edit-account-note"
              value={editForm.note}
              onChange={(event) => setEditForm({ ...editForm, note: event.target.value })}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
            />
          </div>
          <label className="flex items-center gap-2 text-xs font-medium text-slate-700 sm:col-span-2 lg:col-span-5">
            <input
              type="checkbox"
              checked={editForm.is_active}
              onChange={(event) =>
                setEditForm({ ...editForm, is_active: event.target.checked })
              }
            />
            Hesap aktif
          </label>
          {editError ? (
            <p role="alert" className="text-sm text-rose-700 lg:col-span-5">
              {editError}
            </p>
          ) : null}
          <div className="flex gap-2 sm:col-span-2 lg:col-span-5">
            <button
              type="submit"
              disabled={savingEdit}
              className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
            >
              {savingEdit ? "Kaydediliyor..." : "Hesabı Kaydet"}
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

      {accounts.length === 0 ? (
        <p className="mt-4 text-sm text-slate-500" data-testid="accounts-empty">
          Henüz hesap yok. İlk hesabınızı oluşturun.
        </p>
      ) : (
        <div className="mt-4 overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-3 py-2 font-medium">Hesap</th>
                <th className="px-3 py-2 font-medium">Tür</th>
                <th className="px-3 py-2 font-medium">Para Birimi</th>
                <th className="px-3 py-2 text-right font-medium">Nakit Bakiye</th>
                <th className="px-3 py-2 text-right font-medium">Ödül Geliri</th>
                <th className="px-3 py-2 text-right font-medium">İşlem</th>
                <th className="px-3 py-2 font-medium">Durum</th>
                <th className="px-3 py-2 font-medium">İşlemler</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {accounts.map((account) => (
                <tr key={account.account_id} data-testid={`account-row-${account.account_id}`}>
                  <td className="px-3 py-2.5">
                    <div className="font-medium text-slate-900">{account.name}</div>
                    <div className="text-xs text-slate-500">
                      {account.broker ?? "—"}
                      {account.note ? ` · ${account.note}` : ""}
                    </div>
                  </td>
                  <td className="px-3 py-2.5 text-slate-600">
                    {accountTypeLabel(account.account_type)}
                  </td>
                  <td className="px-3 py-2.5 font-medium text-slate-700">{account.currency}</td>
                  <td className="px-3 py-2.5 text-right">
                    <div className="font-medium">
                      {formatMoney(account.cash_balance, account.currency)}
                    </div>
                    <div className="text-xs text-slate-500">
                      {account.cash_balance_display == null
                        ? "Görüntüleme kuru yok"
                        : formatMoney(account.cash_balance_display, displayCurrency)}
                    </div>
                  </td>
                  <td className="px-3 py-2.5 text-right">
                    <div className="font-medium">
                      {formatMoney(account.reward_income, account.currency)}
                    </div>
                    <div className="text-xs text-slate-500">
                      {account.reward_income_display == null
                        ? "Görüntüleme kuru yok"
                        : formatMoney(account.reward_income_display, displayCurrency)}
                    </div>
                  </td>
                  <td className="px-3 py-2.5 text-right text-slate-600">
                    {account.transaction_count}
                  </td>
                  <td className="px-3 py-2.5">
                    <span
                      className={`inline-flex rounded-full border px-2 py-0.5 text-xs font-medium ${
                        account.is_active
                          ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                          : "border-slate-200 bg-slate-100 text-slate-600"
                      }`}
                    >
                      {account.is_active ? "Aktif" : "Pasif"}
                    </span>
                  </td>
                  <td className="px-3 py-2.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => startEdit(account)}
                        className="rounded-md border border-slate-300 px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                      >
                        Düzenle
                      </button>
                      {confirmDeleteId === account.account_id ? (
                        <>
                          <button
                            type="button"
                            disabled={deletingId === account.account_id}
                            onClick={() => void handleDelete(account.account_id)}
                            className="rounded-md border border-rose-300 bg-rose-50 px-2 py-1 text-xs font-medium text-rose-700"
                          >
                            {deletingId === account.account_id ? "Siliniyor..." : "Onayla"}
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
                          onClick={() => setConfirmDeleteId(account.account_id)}
                          className="rounded-md border border-rose-300 px-2 py-1 text-xs font-medium text-rose-700 hover:bg-rose-50"
                        >
                          Sil
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
