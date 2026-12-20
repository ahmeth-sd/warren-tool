import type { ReactNode } from "react";
import type { DashboardSummary as DashboardSummaryData } from "../../api/dashboard";
import { formatDate, formatDateTime } from "./dashboardFormat";

interface DashboardSummaryProps {
  summary: DashboardSummaryData;
  onOpenInstrument: (instrumentId: number) => void;
}

function SummaryCard({
  title,
  children,
  tone = "default",
}: {
  title: string;
  children: ReactNode;
  tone?: "default" | "warning";
}) {
  return (
    <div
      className={`rounded-xl border p-4 shadow-sm ${
        tone === "warning" ? "border-amber-200 bg-amber-50" : "border-slate-200 bg-white"
      }`}
    >
      <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{title}</p>
      <div className="mt-2 text-sm text-slate-800">{children}</div>
    </div>
  );
}

export function DashboardSummary({ summary, onOpenInstrument }: DashboardSummaryProps) {
  const latest = summary.latest_ai_report;
  return (
    <section aria-label="Panel özeti" className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      <SummaryCard title="İzleme Listesi">
        <p className="text-2xl font-semibold text-slate-900">{summary.total_instruments}</p>
        <p className="mt-1 text-xs text-slate-500">takip edilen enstrüman</p>
        <dl className="mt-3 grid grid-cols-2 gap-x-3 gap-y-1 text-xs">
          <dt className="text-slate-500">Günlük olumlu</dt>
          <dd className="text-right font-medium text-emerald-700">{summary.daily_positive}</dd>
          <dt className="text-slate-500">Günlük nötr</dt>
          <dd className="text-right font-medium text-slate-700">{summary.daily_neutral}</dd>
          <dt className="text-slate-500">Günlük olumsuz</dt>
          <dd className="text-right font-medium text-rose-700">{summary.daily_negative}</dd>
          <dt className="text-slate-500">Günlük yetersiz</dt>
          <dd className="text-right font-medium text-amber-700">{summary.daily_insufficient}</dd>
          <dt className="text-slate-500">Haftalık olumlu</dt>
          <dd className="text-right font-medium text-emerald-700">{summary.weekly_positive}</dd>
          <dt className="text-slate-500">Haftalık nötr</dt>
          <dd className="text-right font-medium text-slate-700">{summary.weekly_neutral}</dd>
          <dt className="text-slate-500">Haftalık olumsuz</dt>
          <dd className="text-right font-medium text-rose-700">{summary.weekly_negative}</dd>
          <dt className="text-slate-500">Haftalık yetersiz</dt>
          <dd className="text-right font-medium text-amber-700">{summary.weekly_insufficient}</dd>
        </dl>
      </SummaryCard>

      <SummaryCard title="Son Senkronizasyon">
        <p className="text-base font-semibold text-slate-900">
          {formatDateTime(summary.last_successful_sync)}
        </p>
        <p className="mt-1 text-xs text-slate-500">
          Başarılı son veri güncellemesi (yerel saat dilimi gösterimi)
        </p>
      </SummaryCard>

      <SummaryCard
        title="Veri Kalitesi"
        tone={summary.stale_or_missing_count > 0 ? "warning" : "default"}
      >
        <p className="text-2xl font-semibold text-slate-900">{summary.stale_or_missing_count}</p>
        <p className="mt-1 text-xs text-slate-600">
          eski veya eksik verili enstrüman
        </p>
        <p className="mt-2 text-xs text-slate-600">
          Uyarı içeren enstrüman: <span className="font-medium">{summary.data_issues_count}</span>
        </p>
      </SummaryCard>

      <SummaryCard title="Son AI Raporu">
        {latest ? (
          <div className="space-y-1">
            <button
              type="button"
              className="text-left text-sm font-semibold text-slate-900 underline decoration-slate-300 underline-offset-2 hover:text-slate-700"
              onClick={() => onOpenInstrument(latest.instrument_id)}
            >
              {latest.symbol} · {latest.name}
            </button>
            <p className="text-xs text-slate-600">{latest.headline}</p>
            <p className="text-xs text-slate-500">
              Rapor tarihi: {formatDate(latest.created_at)} · Veri:{" "}
              {formatDate(latest.as_of_bar_date)}
            </p>
            <p className="text-xs text-slate-500">
              {latest.is_legacy ? "Eski şema (v1)" : `Şema v${latest.schema_version}`} ·{" "}
              {latest.timeframe}
            </p>
          </div>
        ) : (
          <div className="space-y-1">
            <p className="font-medium text-slate-800">Henüz AI raporu yok</p>
            <p className="text-xs text-slate-600">
              AI raporları yalnızca siz istediğinizde, detay sayfasından veya satırdaki düğmeyle
              manuel oluşturulur.
            </p>
          </div>
        )}
      </SummaryCard>
    </section>
  );
}
