import { useEffect, useState } from "react";
import {
  dashboardErrorMessage,
  useAddToWatchlist,
  useWatchlistSearch,
} from "../../api/dashboard";

export function AddInstrumentPanel() {
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [addingId, setAddingId] = useState<number | null>(null);
  const [message, setMessage] = useState<{ tone: "success" | "error"; text: string } | null>(
    null,
  );

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedQuery(query.trim());
    }, 250);
    return () => window.clearTimeout(timer);
  }, [query]);

  const searchQuery = useWatchlistSearch(debouncedQuery);
  const addMutation = useAddToWatchlist();

  const handleAdd = async (instrumentId: number, symbol: string) => {
    setAddingId(instrumentId);
    setMessage(null);
    try {
      await addMutation.mutateAsync(instrumentId);
      setMessage({ tone: "success", text: `${symbol} izleme listesine eklendi.` });
    } catch (error) {
      setMessage({ tone: "error", text: dashboardErrorMessage(error) });
    } finally {
      setAddingId(null);
    }
  };

  return (
    <section
      aria-label="İzleme listesine enstrüman ekle"
      className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5"
    >
      <div className="flex flex-col gap-1">
        <label
          htmlFor="watchlist-search-input"
          className="text-sm font-semibold text-slate-800"
        >
          İzleme Listesine Enstrüman Ekle
        </label>
        <p className="text-xs text-slate-500">
          Sembol veya şirket/fon adıyla arayın. Arama, mevcut enstrümanları silmez.
        </p>
        <input
          id="watchlist-search-input"
          type="search"
          value={query}
          placeholder="Örn. AAPL, Vanguard, MSFT"
          className="mt-2 w-full max-w-md rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 shadow-sm focus:border-slate-500 focus:outline-none focus:ring-2 focus:ring-slate-300"
          onChange={(event) => {
            setQuery(event.target.value);
          }}
        />
      </div>

      {message ? (
        <p
          role={message.tone === "error" ? "alert" : "status"}
          className={`mt-3 rounded-md border px-3 py-2 text-xs ${
            message.tone === "error"
              ? "border-rose-200 bg-rose-50 text-rose-800"
              : "border-emerald-200 bg-emerald-50 text-emerald-800"
          }`}
        >
          {message.text}
        </p>
      ) : null}

      {debouncedQuery.length > 0 ? (
        <div className="mt-3">
          {searchQuery.isLoading ? (
            <p role="status" className="text-xs text-slate-600">
              Enstrümanlar aranıyor...
            </p>
          ) : null}
          {searchQuery.isError ? (
            <p role="alert" className="text-xs text-rose-700">
              {dashboardErrorMessage(searchQuery.error)}
            </p>
          ) : null}
          {searchQuery.isSuccess && (searchQuery.data ?? []).length === 0 ? (
            <p className="text-xs text-slate-600">Eşleşen enstrüman bulunamadı.</p>
          ) : null}
          {searchQuery.isSuccess && (searchQuery.data ?? []).length > 0 ? (
            <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200">
              {(searchQuery.data ?? []).map((instrument) => {
                const isAdding = addingId === instrument.id;
                return (
                  <li
                    key={instrument.id}
                    className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm"
                  >
                    <div>
                      <p className="font-medium text-slate-900">
                        {instrument.symbol}
                        <span className="ml-2 text-xs font-normal text-slate-500">
                          {instrument.exchange} · {instrument.currency}
                        </span>
                      </p>
                      <p className="text-xs text-slate-600">{instrument.name}</p>
                    </div>
                    <button
                      type="button"
                      disabled={instrument.is_in_watchlist || addingId != null}
                      aria-label={`${instrument.symbol} izleme listesine ekle`}
                      className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-400"
                      onClick={() => {
                        void handleAdd(instrument.id, instrument.symbol);
                      }}
                    >
                      {instrument.is_in_watchlist
                        ? "Listede"
                        : isAdding
                          ? "Ekleniyor..."
                          : "Ekle"}
                    </button>
                  </li>
                );
              })}
            </ul>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
