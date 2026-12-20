import type {
  DashboardInstrument,
  DataStatus,
  TrendClassification,
} from "../../api/dashboard";
import {
  DATA_STATUS_LABELS,
  TREND_LABELS,
  formatDate,
  formatDateTime,
  formatMoney,
  formatNumber,
  warningLabel,
} from "./dashboardFormat";

export type SortKey =
  | "sort_order"
  | "symbol"
  | "last_close"
  | "daily_trend"
  | "weekly_trend"
  | "rsi"
  | "daily_data_status";

export type SortDirection = "asc" | "desc";

export interface RowFeedback {
  tone: "success" | "error";
  text: string;
}

interface WatchlistTableProps {
  instruments: DashboardInstrument[];
  totalCount: number;
  sortKey: SortKey;
  sortDirection: SortDirection;
  onSort: (key: SortKey) => void;
  canReorder: boolean;
  reordering: boolean;
  onMove: (instrumentId: number, direction: "up" | "down") => void;
  removingId: number | null;
  confirmRemoveId: number | null;
  onRequestRemove: (instrumentId: number | null) => void;
  onConfirmRemove: (instrumentId: number) => void;
  syncingIds: Set<number>;
  syncFeedback: Record<number, RowFeedback>;
  onSync: (instrumentId: number) => void;
  aiCreatingId: number | null;
  aiFeedback: Record<number, RowFeedback>;
  onCreateAIReport: (instrumentId: number) => void;
  onOpenInstrument: (instrumentId: number) => void;
}

const TREND_STYLES: Record<TrendClassification, string> = {
  positive: "border-emerald-200 bg-emerald-50 text-emerald-800",
  neutral: "border-slate-200 bg-slate-100 text-slate-700",
  negative: "border-rose-200 bg-rose-50 text-rose-800",
  insufficient_data: "border-amber-200 bg-amber-50 text-amber-800",
};

const STATUS_STYLES: Record<DataStatus, string> = {
  current: "border-emerald-200 bg-emerald-50 text-emerald-800",
  partial: "border-amber-200 bg-amber-50 text-amber-800",
  stale: "border-orange-200 bg-orange-50 text-orange-800",
  missing: "border-slate-200 bg-slate-100 text-slate-600",
  error: "border-rose-200 bg-rose-50 text-rose-800",
};

function TrendBadge({ trend }: { trend: TrendClassification }) {
  return (
    <span
      className={`inline-flex rounded-full border px-2 py-0.5 text-xs font-medium ${TREND_STYLES[trend]}`}
    >
      {TREND_LABELS[trend]}
    </span>
  );
}

function StatusBadge({ status }: { status: DataStatus }) {
  return (
    <span
      className={`inline-flex rounded-full border px-2 py-0.5 text-xs font-medium ${STATUS_STYLES[status]}`}
    >
      {DATA_STATUS_LABELS[status]}
    </span>
  );
}

function SortHeader({
  label,
  sortKey,
  activeKey,
  direction,
  onSort,
}: {
  label: string;
  sortKey: SortKey;
  activeKey: SortKey;
  direction: SortDirection;
  onSort: (key: SortKey) => void;
}) {
  const active = activeKey === sortKey;
  return (
    <button
      type="button"
      className="inline-flex items-center gap-1 whitespace-nowrap font-semibold text-slate-700 hover:text-slate-900"
      onClick={() => onSort(sortKey)}
    >
      {label}
      <span aria-hidden="true" className="text-xs">
        {active ? (direction === "asc" ? "↑" : "↓") : "↕"}
      </span>
    </button>
  );
}

function describeSmaRelation(item: DashboardInstrument): string {
  const indicators = item.daily_snapshot?.indicators;
  if (
    !indicators ||
    item.last_close == null ||
    indicators.sma_50 == null ||
    indicators.sma_200 == null
  ) {
    return "—";
  }
  const closeVs50 = item.last_close >= indicators.sma_50 ? "≥" : "<";
  const fiftyVs200 = indicators.sma_50 >= indicators.sma_200 ? "≥" : "<";
  return `Fiyat ${closeVs50} SMA50 (${formatNumber(indicators.sma_50)}) · SMA50 ${fiftyVs200} SMA200 (${formatNumber(indicators.sma_200)})`;
}

function nearestLevels(item: DashboardInstrument): { support: string; resistance: string } {
  const levels = item.daily_snapshot?.support_resistance;
  const supportZone = levels?.supports[0];
  const resistanceZone = levels?.resistances[0];
  return {
    support:
      supportZone != null ? formatMoney(supportZone.level, item.currency) : "—",
    resistance:
      resistanceZone != null ? formatMoney(resistanceZone.level, item.currency) : "—",
  };
}

export function WatchlistTable({
  instruments,
  totalCount,
  sortKey,
  sortDirection,
  onSort,
  canReorder,
  reordering,
  onMove,
  removingId,
  confirmRemoveId,
  onRequestRemove,
  onConfirmRemove,
  syncingIds,
  syncFeedback,
  onSync,
  aiCreatingId,
  aiFeedback,
  onCreateAIReport,
  onOpenInstrument,
}: WatchlistTableProps) {
  const anySyncing = syncingIds.size > 0;
  const sortableHeader = (
    label: string,
    key: SortKey,
    ariaSort: "ascending" | "descending" | "none",
  ) => (
    <th
      scope="col"
      aria-sort={ariaSort}
      className="whitespace-nowrap px-3 py-2 text-left text-xs font-semibold text-slate-600"
    >
      <SortHeader
        label={label}
        sortKey={key}
        activeKey={sortKey}
        direction={sortDirection}
        onSort={onSort}
      />
    </th>
  );
  const sortState = (key: SortKey): "ascending" | "descending" | "none" => {
    if (sortKey !== key) {
      return "none";
    }
    return sortDirection === "asc" ? "ascending" : "descending";
  };

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[1180px] border-collapse text-left text-sm">
        <caption className="sr-only">
          İzleme listesi: fiyat, trend, göstergeler, destek-direnç, veri durumu ve AI raporu
        </caption>
        <thead className="border-b border-slate-200 bg-slate-50">
          <tr>
            {sortableHeader("Sembol", "symbol", sortState("symbol"))}
            {sortableHeader("Son Kapanış", "last_close", sortState("last_close"))}
            {sortableHeader("Günlük Trend", "daily_trend", sortState("daily_trend"))}
            {sortableHeader("Haftalık Trend", "weekly_trend", sortState("weekly_trend"))}
            {sortableHeader("RSI14", "rsi", sortState("rsi"))}
            <th
              scope="col"
              className="whitespace-nowrap px-3 py-2 text-xs font-semibold text-slate-600"
            >
              SMA 50 / SMA 200
            </th>
            <th
              scope="col"
              className="whitespace-nowrap px-3 py-2 text-xs font-semibold text-slate-600"
            >
              En Yakın Destek / Direnç
            </th>
            {sortableHeader("Veri Durumu", "daily_data_status", sortState("daily_data_status"))}
            <th
              scope="col"
              className="whitespace-nowrap px-3 py-2 text-xs font-semibold text-slate-600"
            >
              Veri Kaynağı / Sync
            </th>
            <th
              scope="col"
              className="whitespace-nowrap px-3 py-2 text-xs font-semibold text-slate-600"
            >
              AI Raporu
            </th>
            <th
              scope="col"
              className="whitespace-nowrap px-3 py-2 text-xs font-semibold text-slate-600"
            >
              İşlemler
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {instruments.length === 0 ? (
            <tr>
              <td colSpan={11} className="px-3 py-6 text-center text-sm text-slate-600">
                {totalCount === 0
                  ? "İzleme listesi boş."
                  : "Filtre veya arama kriterlerine uygun enstrüman yok."}
              </td>
            </tr>
          ) : (
            instruments.map((item, index) => {
              const rsi = item.daily_snapshot?.indicators.rsi_14 ?? null;
              const levels = nearestLevels(item);
              const syncState = syncFeedback[item.instrument_id];
              const aiState = aiFeedback[item.instrument_id];
              const isSyncing = syncingIds.has(item.instrument_id);
              const isRemoving = removingId === item.instrument_id;
              const isConfirmingRemove = confirmRemoveId === item.instrument_id;
              const isCreatingAI = aiCreatingId === item.instrument_id;
              const isFirst = index === 0;
              const isLast = index === instruments.length - 1;
              const report = item.latest_ai_report;

              return (
                <tr
                  key={item.instrument_id}
                  data-testid={`watchlist-row-${item.symbol}`}
                  className="align-top hover:bg-slate-50"
                >
                  <td className="px-3 py-3">
                    <a
                      href={`/instrument/${item.instrument_id}`}
                      className="font-semibold text-slate-900 underline decoration-slate-300 underline-offset-2 hover:text-slate-700"
                      onClick={(event) => {
                        event.preventDefault();
                        onOpenInstrument(item.instrument_id);
                      }}
                    >
                      {item.symbol}
                    </a>
                    <p className="mt-0.5 text-xs text-slate-600">{item.name}</p>
                    <p className="text-xs text-slate-500">
                      {item.exchange} · {item.currency}
                    </p>
                    {!item.is_active ? (
                      <p className="text-xs text-amber-700">Pasif enstrüman</p>
                    ) : null}
                  </td>
                  <td className="whitespace-nowrap px-3 py-3">
                    <p className="font-medium text-slate-900">
                      {formatMoney(item.last_close, item.currency)}
                    </p>
                    <p className="text-xs text-slate-500">
                      Son tamamlanan bar: {formatDate(item.last_close_date)}
                    </p>
                  </td>
                  <td className="px-3 py-3">
                    <TrendBadge trend={item.daily_trend} />
                  </td>
                  <td className="px-3 py-3">
                    <TrendBadge trend={item.weekly_trend} />
                  </td>
                  <td className="whitespace-nowrap px-3 py-3">
                    <span className="font-medium text-slate-900">
                      {formatNumber(rsi, 1)}
                    </span>
                  </td>
                  <td className="px-3 py-3 text-xs text-slate-700">
                    {describeSmaRelation(item)}
                  </td>
                  <td className="whitespace-nowrap px-3 py-3 text-xs">
                    <p className="text-emerald-700">Destek: {levels.support}</p>
                    <p className="text-rose-700">Direnç: {levels.resistance}</p>
                  </td>
                  <td className="px-3 py-3">
                    <div className="flex flex-col gap-1 text-xs">
                      <div className="flex items-center gap-1">
                        <span className="w-14 text-slate-500">Günlük:</span>
                        <StatusBadge status={item.daily_data_status} />
                      </div>
                      <div className="flex items-center gap-1">
                        <span className="w-14 text-slate-500">Haftalık:</span>
                        <StatusBadge status={item.weekly_data_status} />
                      </div>
                      {item.daily_data_age_days != null ? (
                        <span className="text-slate-500">
                          Günlük yaş: {item.daily_data_age_days} gün
                        </span>
                      ) : null}
                      {item.warnings.length > 0 ? (
                        <ul className="mt-1 space-y-0.5 text-[11px] text-amber-800">
                          {item.warnings.map((warning) => (
                            <li key={warning}>• {warningLabel(warning)}</li>
                          ))}
                        </ul>
                      ) : null}
                    </div>
                  </td>
                  <td className="px-3 py-3 text-xs text-slate-700">
                    <p>Kaynak: {item.data_source ?? "—"}</p>
                    <p>Son güncelleme: {formatDateTime(item.last_sync_at)}</p>
                    {item.last_sync_status === "failed" ? (
                      <p className="text-rose-700">Son sync başarısız</p>
                    ) : null}
                  </td>
                  <td className="px-3 py-3 text-xs">
                    {report ? (
                      <div className="space-y-1">
                        <p className="font-medium text-slate-900">
                          {formatDate(report.created_at)}
                        </p>
                        <p className="text-slate-600" title={report.headline}>
                          {report.headline}
                        </p>
                        <p className="text-slate-500">
                          {report.is_legacy ? "Eski şema (v1)" : `Şema v${report.schema_version}`}
                        </p>
                        <a
                          href={`/instrument/${item.instrument_id}`}
                          className="inline-block text-slate-700 underline decoration-slate-300 underline-offset-2 hover:text-slate-900"
                          onClick={(event) => {
                            event.preventDefault();
                            onOpenInstrument(item.instrument_id);
                          }}
                        >
                          Raporu gör
                        </a>
                      </div>
                    ) : (
                      <p className="text-slate-500">Henüz rapor yok</p>
                    )}
                    <button
                      type="button"
                      disabled={aiCreatingId != null}
                      aria-label={`${item.symbol} için manuel AI raporu oluştur`}
                      title="Manuel AI raporu üretir; sayfa açılışında otomatik çağrılmaz."
                      className="mt-2 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-60"
                      onClick={() => {
                        onCreateAIReport(item.instrument_id);
                      }}
                    >
                      {isCreatingAI ? "Rapor üretiliyor..." : "AI raporu üret"}
                    </button>
                    {aiState ? (
                      <p
                        role={aiState.tone === "error" ? "alert" : "status"}
                        className={`mt-1 ${
                          aiState.tone === "error" ? "text-rose-700" : "text-emerald-700"
                        }`}
                      >
                        {aiState.text}
                      </p>
                    ) : null}
                  </td>
                  <td className="px-3 py-3">
                    <div className="flex flex-col gap-1.5">
                      <button
                        type="button"
                        disabled={anySyncing}
                        className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-60"
                        onClick={() => {
                          onSync(item.instrument_id);
                        }}
                      >
                        {isSyncing ? "Senkronize ediliyor..." : "Senkronize et"}
                      </button>
                      <div className="flex gap-1">
                        <button
                          type="button"
                          disabled={!canReorder || isFirst || reordering}
                          aria-label={`${item.symbol} enstrümanını yukarı taşı`}
                          title={
                            canReorder
                              ? "İzleme listesinde yukarı taşı"
                              : "Sıralamayı değiştirmek için arama/filtre/sıralamayı sıfırlayın"
                          }
                          className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs text-slate-700 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-40"
                          onClick={() => {
                            onMove(item.instrument_id, "up");
                          }}
                        >
                          Yukarı
                        </button>
                        <button
                          type="button"
                          disabled={!canReorder || isLast || reordering}
                          aria-label={`${item.symbol} enstrümanını aşağı taşı`}
                          title={
                            canReorder
                              ? "İzleme listesinde aşağı taşı"
                              : "Sıralamayı değiştirmek için arama/filtre/sıralamayı sıfırlayın"
                          }
                          className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs text-slate-700 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-40"
                          onClick={() => {
                            onMove(item.instrument_id, "down");
                          }}
                        >
                          Aşağı
                        </button>
                      </div>
                      {isConfirmingRemove ? (
                        <div className="rounded-md border border-rose-200 bg-rose-50 p-1.5">
                          <p className="text-[11px] text-rose-800">
                            Enstrümanı listeden kaldırmak istiyor musunuz? Verileri silinmez.
                          </p>
                          <div className="mt-1 flex gap-1">
                            <button
                              type="button"
                              disabled={isRemoving}
                              className="rounded bg-rose-700 px-2 py-1 text-xs font-medium text-white hover:bg-rose-800 disabled:opacity-60"
                              onClick={() => {
                                onConfirmRemove(item.instrument_id);
                              }}
                            >
                              {isRemoving ? "Kaldırılıyor..." : "Evet, kaldır"}
                            </button>
                            <button
                              type="button"
                              disabled={isRemoving}
                              className="rounded border border-slate-300 bg-white px-2 py-1 text-xs text-slate-700 hover:bg-slate-100 disabled:opacity-60"
                              onClick={() => {
                                onRequestRemove(null);
                              }}
                            >
                              Vazgeç
                            </button>
                          </div>
                        </div>
                      ) : (
                        <button
                          type="button"
                          disabled={removingId != null}
                          className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-rose-700 hover:bg-rose-50 disabled:cursor-not-allowed disabled:opacity-60"
                          onClick={() => {
                            onRequestRemove(item.instrument_id);
                          }}
                        >
                          Kaldır
                        </button>
                      )}
                      {syncState ? (
                        <p
                          role={syncState.tone === "error" ? "alert" : "status"}
                          className={`text-[11px] ${
                            syncState.tone === "error" ? "text-rose-700" : "text-emerald-700"
                          }`}
                        >
                          {syncState.text}
                        </p>
                      ) : null}
                    </div>
                  </td>
                </tr>
              );
            })
          )}
        </tbody>
      </table>
    </div>
  );
}
