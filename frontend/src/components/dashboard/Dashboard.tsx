import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { aiReportErrorMessage, useCreateAIReport } from "../../api/aiReports";
import {
  DASHBOARD_QUERY_KEY,
  dashboardErrorMessage,
  syncInstrumentOnDemand,
  syncWatchlistOnDemand,
  useDashboard,
  useInvalidateDashboardAfterSync,
  useRemoveFromWatchlist,
  useReorderWatchlist,
  type DashboardInstrument,
  type DataStatus,
  type TrendClassification,
} from "../../api/dashboard";
import { ChartStatus } from "../chart/ChartStatus";
import { AddInstrumentPanel } from "./AddInstrumentPanel";
import { DashboardSummary } from "./DashboardSummary";
import { formatDateTime } from "./dashboardFormat";
import {
  WatchlistTable,
  type RowFeedback,
  type SortDirection,
  type SortKey,
} from "./WatchlistTable";

interface DashboardProps {
  onOpenInstrument: (instrumentId: number) => void;
}

type TrendFilter = "all" | TrendClassification;
type StatusFilter = "all" | "issues" | DataStatus;

const TREND_FILTER_OPTIONS: { value: TrendFilter; label: string }[] = [
  { value: "all", label: "Tüm trendler" },
  { value: "positive", label: "Olumlu" },
  { value: "neutral", label: "Nötr" },
  { value: "negative", label: "Olumsuz" },
  { value: "insufficient_data", label: "Yetersiz veri" },
];

const STATUS_FILTER_OPTIONS: { value: StatusFilter; label: string }[] = [
  { value: "all", label: "Tüm veri durumları" },
  { value: "issues", label: "Dikkat gerekenler" },
  { value: "current", label: "Güncel" },
  { value: "partial", label: "Kısmi veri" },
  { value: "stale", label: "Eski veri" },
  { value: "missing", label: "Veri yok" },
  { value: "error", label: "Veri hatası" },
];

const TREND_RANK: Record<TrendClassification, number> = {
  positive: 0,
  neutral: 1,
  negative: 2,
  insufficient_data: 3,
};

const STATUS_RANK: Record<DataStatus, number> = {
  current: 0,
  partial: 1,
  stale: 2,
  missing: 3,
  error: 4,
};

function compareNullable(
  a: number | string | null | undefined,
  b: number | string | null | undefined,
  direction: SortDirection,
): number {
  const aMissing = a == null;
  const bMissing = b == null;
  if (aMissing && bMissing) {
    return 0;
  }
  // Missing values always sort last, regardless of direction.
  if (aMissing) {
    return 1;
  }
  if (bMissing) {
    return -1;
  }
  const comparison =
    typeof a === "number" && typeof b === "number"
      ? a - b
      : String(a).localeCompare(String(b), "tr-TR", { sensitivity: "base" });
  return direction === "asc" ? comparison : -comparison;
}

function sortInstruments(
  instruments: DashboardInstrument[],
  sortKey: SortKey,
  direction: SortDirection,
): DashboardInstrument[] {
  // Preserve the server's watchlist order when using the default sort.
  if (sortKey === "sort_order") {
    const ordered = [...instruments].sort((a, b) => a.sort_order - b.sort_order);
    return direction === "asc" ? ordered : ordered.reverse();
  }
  return [...instruments].sort((a, b) => {
    switch (sortKey) {
      case "symbol":
        return compareNullable(a.symbol, b.symbol, direction);
      case "last_close":
        return compareNullable(a.last_close, b.last_close, direction);
      case "daily_trend":
        return compareNullable(
          TREND_RANK[a.daily_trend],
          TREND_RANK[b.daily_trend],
          direction,
        );
      case "weekly_trend":
        return compareNullable(
          TREND_RANK[a.weekly_trend],
          TREND_RANK[b.weekly_trend],
          direction,
        );
      case "rsi":
        return compareNullable(
          a.daily_snapshot?.indicators.rsi_14 ?? null,
          b.daily_snapshot?.indicators.rsi_14 ?? null,
          direction,
        );
      case "daily_data_status":
        return compareNullable(
          STATUS_RANK[a.daily_data_status],
          STATUS_RANK[b.daily_data_status],
          direction,
        );
      default:
        return 0;
    }
  });
}

function matchesTrend(item: DashboardInstrument, trend: TrendFilter): boolean {
  return trend === "all" || item.daily_trend === trend;
}

function matchesStatus(item: DashboardInstrument, status: StatusFilter): boolean {
  if (status === "all") {
    return true;
  }
  if (status === "issues") {
    return (
      item.warnings.length > 0 ||
      item.daily_data_status !== "current" ||
      item.weekly_data_status !== "current"
    );
  }
  return item.daily_data_status === status || item.weekly_data_status === status;
}

function matchesSearch(item: DashboardInstrument, query: string): boolean {
  if (!query) {
    return true;
  }
  const haystack = [item.symbol, item.name, item.exchange, item.currency]
    .join(" ")
    .toLocaleLowerCase("tr-TR");
  return haystack.includes(query);
}

export function Dashboard({ onOpenInstrument }: DashboardProps) {
  const queryClient = useQueryClient();
  const dashboardQuery = useDashboard();
  const removeMutation = useRemoveFromWatchlist();
  const reorderMutation = useReorderWatchlist();
  const createReportMutation = useCreateAIReport();
  const invalidateAfterSync = useInvalidateDashboardAfterSync();

  const [searchText, setSearchText] = useState("");
  const [trendFilter, setTrendFilter] = useState<TrendFilter>("all");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [sortKey, setSortKey] = useState<SortKey>("sort_order");
  const [sortDirection, setSortDirection] = useState<SortDirection>("asc");

  const [confirmRemoveId, setConfirmRemoveId] = useState<number | null>(null);
  const [removingId, setRemovingId] = useState<number | null>(null);
  const [reordering, setReordering] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const [syncingIds, setSyncingIds] = useState<Set<number>>(new Set());
  const [syncFeedback, setSyncFeedback] = useState<Record<number, RowFeedback>>({});
  const [bulkSyncing, setBulkSyncing] = useState(false);
  const [bulkFeedback, setBulkFeedback] = useState<RowFeedback | null>(null);

  const [aiCreatingId, setAiCreatingId] = useState<number | null>(null);
  const [aiFeedback, setAiFeedback] = useState<Record<number, RowFeedback>>({});

  const data = dashboardQuery.data;
  const allInstruments = useMemo(() => data?.instruments ?? [], [data]);
  const normalizedSearch = searchText.trim().toLocaleLowerCase("tr-TR");

  const visibleInstruments = useMemo(() => {
    const filtered = allInstruments.filter(
      (item) =>
        matchesSearch(item, normalizedSearch) &&
        matchesTrend(item, trendFilter) &&
        matchesStatus(item, statusFilter),
    );
    return sortInstruments(filtered, sortKey, sortDirection);
  }, [allInstruments, normalizedSearch, trendFilter, statusFilter, sortKey, sortDirection]);

  const hasActiveFilters =
    normalizedSearch.length > 0 || trendFilter !== "all" || statusFilter !== "all";
  const canReorder =
    sortKey === "sort_order" && sortDirection === "asc" && !hasActiveFilters;
  const anySyncing = syncingIds.size > 0;

  const handleSort = (key: SortKey) => {
    if (key === sortKey) {
      setSortDirection((previous) => (previous === "asc" ? "desc" : "asc"));
      return;
    }
    setSortKey(key);
    setSortDirection("asc");
  };

  const clearFilters = () => {
    setSearchText("");
    setTrendFilter("all");
    setStatusFilter("all");
  };

  const handleRequestRemove = (instrumentId: number | null) => {
    setConfirmRemoveId(instrumentId);
    setActionError(null);
  };

  const handleConfirmRemove = async (instrumentId: number) => {
    setRemovingId(instrumentId);
    setActionError(null);
    try {
      await removeMutation.mutateAsync(instrumentId);
      setConfirmRemoveId(null);
    } catch (error) {
      setActionError(dashboardErrorMessage(error));
    } finally {
      setRemovingId(null);
    }
  };

  const handleMove = async (instrumentId: number, direction: "up" | "down") => {
    if (!canReorder || reordering) {
      return;
    }
    const ordered = sortInstruments(allInstruments, "sort_order", "asc");
    const index = ordered.findIndex((item) => item.instrument_id === instrumentId);
    if (index < 0) {
      return;
    }
    const targetIndex = direction === "up" ? index - 1 : index + 1;
    if (targetIndex < 0 || targetIndex >= ordered.length) {
      return;
    }
    const reordered = [...ordered];
    const [moved] = reordered.splice(index, 1);
    if (!moved) {
      return;
    }
    reordered.splice(targetIndex, 0, moved);
    setReordering(true);
    setActionError(null);
    try {
      await reorderMutation.mutateAsync(
        reordered.map((item, order) => ({
          instrument_id: item.instrument_id,
          sort_order: order,
        })),
      );
    } catch (error) {
      setActionError(dashboardErrorMessage(error));
    } finally {
      setReordering(false);
    }
  };

  const handleSyncInstrument = async (instrumentId: number) => {
    if (bulkSyncing || syncingIds.has(instrumentId)) {
      return;
    }
    setSyncingIds((previous) => new Set(previous).add(instrumentId));
    setSyncFeedback((previous) => {
      const next = { ...previous };
      delete next[instrumentId];
      return next;
    });
    try {
      const summary = await syncInstrumentOnDemand(instrumentId);
      if (summary.success) {
        setSyncFeedback((previous) => ({
          ...previous,
          [instrumentId]: {
            tone: "success",
            text: `${summary.timeframes.join(", ")} güncellendi.`,
          },
        }));
      } else {
        setSyncFeedback((previous) => ({
          ...previous,
          [instrumentId]: {
            tone: "error",
            text: summary.error ?? "Senkronizasyon başarısız.",
          },
        }));
      }
    } catch (error) {
      setSyncFeedback((previous) => ({
        ...previous,
        [instrumentId]: { tone: "error", text: syncErrorMessageFallback(error) },
      }));
    } finally {
      void invalidateAfterSync();
      setSyncingIds((previous) => {
        const next = new Set(previous);
        next.delete(instrumentId);
        return next;
      });
    }
  };

  const handleSyncAll = async () => {
    const ids = allInstruments.map((item) => item.instrument_id);
    if (ids.length === 0 || bulkSyncing || anySyncing) {
      return;
    }
    setBulkSyncing(true);
    setBulkFeedback(null);
    setSyncingIds(new Set(ids));
    setSyncFeedback({});
    try {
      const summaries = await syncWatchlistOnDemand(ids);
      let successCount = 0;
      let failureCount = 0;
      const nextFeedback: Record<number, RowFeedback> = {};
      for (const id of ids) {
        const summary = summaries[id];
        if (summary?.success) {
          successCount += 1;
          nextFeedback[id] = {
            tone: "success",
            text: `${summary.timeframes.join(", ")} güncellendi.`,
          };
        } else {
          failureCount += 1;
          nextFeedback[id] = {
            tone: "error",
            text: summary?.error ?? "Senkronizasyon başarısız.",
          };
        }
      }
      setSyncFeedback(nextFeedback);
      setBulkFeedback(
        failureCount === 0
          ? {
              tone: "success",
              text: `İzleme listesi senkronize edildi: ${successCount} başarılı.`,
            }
          : {
              tone: "error",
              text: `Senkronizasyon tamamlandı: ${successCount} başarılı, ${failureCount} hatalı. Ayrıntılar satırlarda.`,
            },
      );
    } catch (error) {
      setBulkFeedback({
        tone: "error",
        text: dashboardErrorMessage(error),
      });
    } finally {
      void invalidateAfterSync();
      setSyncingIds(new Set());
      setBulkSyncing(false);
    }
  };

  const handleCreateAIReport = async (instrumentId: number) => {
    if (aiCreatingId != null) {
      return;
    }
    setAiCreatingId(instrumentId);
    setAiFeedback((previous) => {
      const next = { ...previous };
      delete next[instrumentId];
      return next;
    });
    try {
      const result = await createReportMutation.mutateAsync({ instrumentId });
      setAiFeedback((previous) => ({
        ...previous,
        [instrumentId]: {
          tone: "success",
          text: result.response.reused
            ? "Mevcut AI raporu yeniden kullanıldı."
            : "AI raporu oluşturuldu.",
        },
      }));
      await queryClient.invalidateQueries({ queryKey: DASHBOARD_QUERY_KEY });
    } catch (error) {
      setAiFeedback((previous) => ({
        ...previous,
        [instrumentId]: { tone: "error", text: aiReportErrorMessage(error) },
      }));
    } finally {
      setAiCreatingId(null);
    }
  };

  const summary = data?.summary;

  return (
    <section className="space-y-6" aria-label="Yatırımcı paneli">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">Yatırımcı Paneli</h2>
          <p className="mt-1 max-w-2xl text-sm text-slate-600">
            Uzun vadeli teknik görünüm ve veri durumunu tek ekranda izleyin. Panel açılışı
            sağlayıcıya veya AI servisine otomatik istek göndermez; veriler yalnızca siz
            senkronize ettiğinizde güncellenir.
          </p>
          {data ? (
            <p className="mt-1 text-xs text-slate-500">
              Panel verisi: {formatDateTime(data.generated_at)}
              {dashboardQuery.isFetching ? " · Yenileniyor..." : ""}
            </p>
          ) : null}
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={!data || allInstruments.length === 0 || bulkSyncing || anySyncing}
            className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 shadow-sm hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-50"
            onClick={() => {
              void handleSyncAll();
            }}
          >
            {bulkSyncing ? "Tümü senkronize ediliyor..." : "Tümünü Senkronize Et (1d + 1wk)"}
          </button>
          <button
            type="button"
            disabled={dashboardQuery.isFetching}
            className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 shadow-sm hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-50"
            onClick={() => {
              void dashboardQuery.refetch();
            }}
          >
            Yenile
          </button>
        </div>
      </div>

      {bulkFeedback ? (
        <p
          role={bulkFeedback.tone === "error" ? "alert" : "status"}
          className={`rounded-lg border px-4 py-3 text-sm ${
            bulkFeedback.tone === "error"
              ? "border-rose-200 bg-rose-50 text-rose-800"
              : "border-emerald-200 bg-emerald-50 text-emerald-800"
          }`}
        >
          {bulkFeedback.text}
        </p>
      ) : null}

      {actionError ? (
        <p
          role="alert"
          className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
        >
          {actionError}
        </p>
      ) : null}

      {dashboardQuery.isLoading ? (
        <ChartStatus
          variant="loading"
          title="Panel yükleniyor..."
          message="İzleme listesi ve saklı teknik veriler backend'den alınıyor."
        />
      ) : null}

      {dashboardQuery.isError ? (
        <ChartStatus
          variant="error"
          title="Panel verileri alınamadı"
          message={dashboardErrorMessage(dashboardQuery.error)}
          onRetry={() => {
            void dashboardQuery.refetch();
          }}
        />
      ) : null}

      {!dashboardQuery.isLoading && !dashboardQuery.isError && summary ? (
        <>
          <DashboardSummary summary={summary} onOpenInstrument={onOpenInstrument} />

          <AddInstrumentPanel />

          {allInstruments.length === 0 ? (
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
              <ChartStatus
                variant="empty"
                title="İzleme listeniz boş"
                message="Başlamak için yukarıdaki arama alanından sembol veya şirket adıyla enstrüman bulup izleme listenize ekleyin."
              />
            </div>
          ) : (
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
              <div className="flex flex-wrap items-end gap-3">
                <div className="flex min-w-56 flex-1 flex-col gap-1">
                  <label
                    htmlFor="dashboard-search"
                    className="text-xs font-medium text-slate-600"
                  >
                    Listede ara
                  </label>
                  <input
                    id="dashboard-search"
                    type="search"
                    value={searchText}
                    placeholder="Sembol, ad, borsa veya para birimi"
                    className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 shadow-sm focus:border-slate-500 focus:outline-none focus:ring-2 focus:ring-slate-300"
                    onChange={(event) => {
                      setSearchText(event.target.value);
                    }}
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label
                    htmlFor="dashboard-trend-filter"
                    className="text-xs font-medium text-slate-600"
                  >
                    Günlük trend
                  </label>
                  <select
                    id="dashboard-trend-filter"
                    value={trendFilter}
                    className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 shadow-sm focus:border-slate-500 focus:outline-none focus:ring-2 focus:ring-slate-300"
                    onChange={(event) => {
                      setTrendFilter(event.target.value as TrendFilter);
                    }}
                  >
                    {TREND_FILTER_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="flex flex-col gap-1">
                  <label
                    htmlFor="dashboard-status-filter"
                    className="text-xs font-medium text-slate-600"
                  >
                    Veri durumu
                  </label>
                  <select
                    id="dashboard-status-filter"
                    value={statusFilter}
                    className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 shadow-sm focus:border-slate-500 focus:outline-none focus:ring-2 focus:ring-slate-300"
                    onChange={(event) => {
                      setStatusFilter(event.target.value as StatusFilter);
                    }}
                  >
                    {STATUS_FILTER_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </div>
                {hasActiveFilters ? (
                  <button
                    type="button"
                    className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                    onClick={clearFilters}
                  >
                    Filtreleri Temizle
                  </button>
                ) : null}
              </div>
              <p className="mt-2 text-xs text-slate-500">
                {visibleInstruments.length} / {allInstruments.length} enstrüman gösteriliyor.
                {hasActiveFilters
                  ? " Sıralamayı değiştirmek için filtreleri temizleyin."
                  : " Sıralamayı değiştirmek için sütun başlıklarına tıklayın."}
              </p>
              <div className="mt-3">
                <WatchlistTable
                  instruments={visibleInstruments}
                  totalCount={allInstruments.length}
                  sortKey={sortKey}
                  sortDirection={sortDirection}
                  onSort={handleSort}
                  canReorder={canReorder}
                  reordering={reordering}
                  onMove={(instrumentId, direction) => {
                    void handleMove(instrumentId, direction);
                  }}
                  removingId={removingId}
                  confirmRemoveId={confirmRemoveId}
                  onRequestRemove={handleRequestRemove}
                  onConfirmRemove={(instrumentId) => {
                    void handleConfirmRemove(instrumentId);
                  }}
                  syncingIds={syncingIds}
                  syncFeedback={syncFeedback}
                  onSync={(instrumentId) => {
                    void handleSyncInstrument(instrumentId);
                  }}
                  aiCreatingId={aiCreatingId}
                  aiFeedback={aiFeedback}
                  onCreateAIReport={(instrumentId) => {
                    void handleCreateAIReport(instrumentId);
                  }}
                  onOpenInstrument={onOpenInstrument}
                />
              </div>
            </div>
          )}
        </>
      ) : null}
    </section>
  );
}

function syncErrorMessageFallback(error: unknown): string {
  return dashboardErrorMessage(error);
}
