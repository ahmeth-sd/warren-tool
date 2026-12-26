import { useState, type FormEvent } from "react";
import {
  SUPPORTED_CURRENCIES,
  portfolioErrorMessage,
  useCreateFxRate,
  useFxRates,
  useRefreshFxRates,
  type Currency,
  type FxRefreshItem,
} from "../../api/portfolio";
import { ChartStatus } from "../chart/ChartStatus";
import { CURRENCY_LABELS, formatPortfolioDate, formatRate } from "./portfolioFormat";

function todayInput(): string {
  const now = new Date();
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

function sourceLabel(source: string): string {
  if (source === "manual") {
    return "Manuel";
  }
  if (source === "provider") {
    return "Piyasa verisi";
  }
  return source;
}

export function FxRatesPanel() {
  const ratesQuery = useFxRates();
  const createMutation = useCreateFxRate();
  const refreshMutation = useRefreshFxRates();

  const [baseCurrency, setBaseCurrency] = useState<Currency>("USD");
  const [quoteCurrency, setQuoteCurrency] = useState<Currency>("TRY");
  const [rate, setRate] = useState("");
  const [asOfDate, setAsOfDate] = useState(todayInput);
  const [formError, setFormError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const [refreshFeedback, setRefreshFeedback] = useState<string | null>(null);
  const [refreshResults, setRefreshResults] = useState<FxRefreshItem[]>([]);
  const [saving, setSaving] = useState(false);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setFormError(null);
    setFeedback(null);
    if (baseCurrency === quoteCurrency) {
      setFormError("Kaynak ve hedef para birimi aynı olamaz.");
      return;
    }
    const parsed = Number(rate);
    if (!Number.isFinite(parsed) || parsed <= 0) {
      setFormError("Kur sıfırdan büyük olmalıdır.");
      return;
    }
    setSaving(true);
    try {
      const response = await createMutation.mutateAsync({
        base_currency: baseCurrency,
        quote_currency: quoteCurrency,
        rate: parsed,
        as_of_date: asOfDate || null,
      });
      setFeedback(
        response.created
          ? `Kur eklendi: 1 ${response.rate.base_currency} = ${formatRate(response.rate.rate)} ${response.rate.quote_currency} (${formatPortfolioDate(response.rate.as_of_date)})`
          : `Kur güncellendi: 1 ${response.rate.base_currency} = ${formatRate(response.rate.rate)} ${response.rate.quote_currency} (${formatPortfolioDate(response.rate.as_of_date)})`,
      );
      setRate("");
    } catch (error) {
      setFormError(portfolioErrorMessage(error));
    } finally {
      setSaving(false);
    }
  };

  const handleRefresh = async () => {
    setRefreshError(null);
    setRefreshFeedback(null);
    setRefreshResults([]);
    try {
      const response = await refreshMutation.mutateAsync();
      setRefreshResults(response.results);
      const successCount = response.results.filter((item) => item.success).length;
      setRefreshFeedback(
        successCount > 0
          ? `${successCount}/${response.results.length} döviz kuru piyasa verisinden güncellendi.`
          : "Hiçbir döviz kuru güncellenemedi.",
      );
    } catch (error) {
      setRefreshError(portfolioErrorMessage(error));
    }
  };

  const rates = ratesQuery.data ?? [];

  return (
    <section
      aria-label="Döviz Kurları"
      className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
      data-testid="fx-rates-panel"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-base font-semibold text-slate-900">Döviz Kurları</h3>
          <p className="mt-0.5 text-xs text-slate-500">
            Güncel değerleme ve geçmiş işlem tarihi dönüşümleri için kullanılan kurlar. Piyasa
            verisinden güncelleme günlük kur geçmişini de çeker; eksik kur tahmin edilmez, işlem
            geçmişindeki işlem anı kurları değişmez.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void handleRefresh()}
          disabled={refreshMutation.isPending}
          className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          {refreshMutation.isPending ? "Güncelleniyor..." : "Piyasa Verisinden Güncelle"}
        </button>
      </div>

      {refreshError ? (
        <p role="alert" className="mt-2 text-sm text-rose-700">
          {refreshError}
        </p>
      ) : null}
      {refreshFeedback ? (
        <p role="status" className="mt-2 text-sm text-slate-700">
          {refreshFeedback}
        </p>
      ) : null}
      {refreshResults.length > 0 ? (
        <ul className="mt-2 space-y-1 text-xs" data-testid="fx-refresh-results">
          {refreshResults.map((item) => (
            <li
              key={`${item.base_currency}-${item.quote_currency}`}
              className={item.success ? "text-emerald-700" : "text-amber-700"}
            >
              {item.provider_symbol}:{" "}
              {item.success
                ? `1 ${item.base_currency} = ${formatRate(item.rate)} ${item.quote_currency} (${formatPortfolioDate(item.as_of_date)})`
                : `${item.base_currency}/${item.quote_currency} güncellenemedi — ${item.error ?? "veri yok"}`}
            </li>
          ))}
        </ul>
      ) : null}

      <form
        onSubmit={handleSubmit}
        className="mt-4 grid gap-3 rounded-lg bg-slate-50 p-3 sm:grid-cols-2 lg:grid-cols-5"
      >
        <div>
          <label htmlFor="fx-base" className="block text-xs font-medium text-slate-600">
            Kaynak Para Birimi
          </label>
          <select
            id="fx-base"
            value={baseCurrency}
            onChange={(event) => setBaseCurrency(event.target.value as Currency)}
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
          <label htmlFor="fx-quote" className="block text-xs font-medium text-slate-600">
            Hedef Para Birimi
          </label>
          <select
            id="fx-quote"
            value={quoteCurrency}
            onChange={(event) => setQuoteCurrency(event.target.value as Currency)}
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
          <label htmlFor="fx-rate" className="block text-xs font-medium text-slate-600">
            Kur (1 {baseCurrency} = ? {quoteCurrency})
          </label>
          <input
            id="fx-rate"
            type="number"
            step="any"
            min="0"
            value={rate}
            onChange={(event) => setRate(event.target.value)}
            placeholder="Örn. 32.50"
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="fx-date" className="block text-xs font-medium text-slate-600">
            Tarih
          </label>
          <input
            id="fx-date"
            type="date"
            value={asOfDate}
            onChange={(event) => setAsOfDate(event.target.value)}
            className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm"
          />
        </div>
        <div className="flex items-end">
          <button
            type="submit"
            disabled={saving}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
          >
            {saving ? "Kaydediliyor..." : "Kur Kaydet"}
          </button>
        </div>
      </form>

      {formError ? (
        <p role="alert" className="mt-2 text-sm text-rose-700">
          {formError}
        </p>
      ) : null}
      {feedback ? (
        <p role="status" className="mt-2 text-sm text-emerald-700">
          {feedback}
        </p>
      ) : null}

      {ratesQuery.isLoading ? (
        <div className="mt-4">
          <ChartStatus variant="loading" title="Döviz kurları yükleniyor..." />
        </div>
      ) : ratesQuery.isError ? (
        <div className="mt-4">
          <ChartStatus
            variant="error"
            title="Döviz kurları alınamadı"
            message={portfolioErrorMessage(ratesQuery.error)}
            onRetry={() => void ratesQuery.refetch()}
          />
        </div>
      ) : rates.length === 0 ? (
        <p className="mt-4 text-sm text-amber-700" data-testid="fx-rates-empty">
          Henüz döviz kuru yok. Farklı para birimli hesaplar için güncel kur girin veya piyasa
          verisinden güncelleyin.
        </p>
      ) : (
        <div className="mt-4 overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-3 py-2 font-medium">Parite</th>
                <th className="px-3 py-2 text-right font-medium">Kur</th>
                <th className="px-3 py-2 font-medium">Tarih</th>
                <th className="px-3 py-2 font-medium">Kaynak</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {rates.map((item) => (
                <tr key={`${item.base_currency}-${item.quote_currency}`}>
                  <td className="px-3 py-2 font-medium text-slate-800">
                    {item.base_currency}/{item.quote_currency}
                  </td>
                  <td className="px-3 py-2 text-right">
                    1 {item.base_currency} = {formatRate(item.rate)} {item.quote_currency}
                  </td>
                  <td className="px-3 py-2 text-xs text-slate-600">
                    {formatPortfolioDate(item.as_of_date)}
                  </td>
                  <td className="px-3 py-2 text-xs text-slate-600">
                    {sourceLabel(item.source)}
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
