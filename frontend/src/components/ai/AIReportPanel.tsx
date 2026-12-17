import { useState } from "react";
import type { ChartTimeframe } from "../../api/chart";
import {
  aiReportErrorMessage,
  isAIReportContentV2,
  useAIReportDetail,
  useAIReportList,
  useCreateAIReport,
  type AIReportContentV2,
  type AIReportDetail,
  type EvidenceItem,
  type HorizonAssessment,
  type LegacyAIReportContent,
  type PriceReferenceV2,
  type ReportOutlook,
  type ReportTimeframe,
  type ScenarioReliability,
  type ScenarioV2,
  type SupportResistanceLevel,
} from "../../api/aiReports";
import { ChartStatus } from "../chart/ChartStatus";

export const AI_REPORT_DISCLAIMER =
  "Yatırım riski uyarısı: Bu rapor yalnızca doğrulanmış geçmiş verilerden üretilmiş " +
  "bilgilendirici bir teknik analiz yorumudur. Yatırım tavsiyesi, alım-satım emri veya " +
  "getiri garantisi değildir. Geçmiş performans geleceği garanti etmez; kararlarınızdan " +
  "yalnızca siz sorumlusunuz.";

const TREND_LABELS: Record<string, string> = {
  up: "Yukarı",
  down: "Aşağı",
  sideways: "Yatay",
  unclear: "Belirsiz",
  strengthening: "Güçleniyor",
  weakening: "Zayıflıyor",
  mixed: "Karışık",
  low: "Düşük",
  normal: "Normal",
  elevated: "Yüksek",
};

const OUTLOOK_LABELS: Record<ReportOutlook, string> = {
  positive: "Pozitif",
  neutral: "Nötr",
  negative: "Negatif",
  insufficient_data: "Veri yetersiz",
};

const OUTLOOK_STYLES: Record<ReportOutlook, string> = {
  positive: "border-emerald-200 bg-emerald-50 text-emerald-900",
  neutral: "border-slate-200 bg-slate-100 text-slate-800",
  negative: "border-rose-200 bg-rose-50 text-rose-900",
  insufficient_data: "border-amber-300 bg-amber-50 text-amber-900",
};

const TIMEFRAME_LABELS: Record<ReportTimeframe, string> = {
  "1d": "Günlük (1d)",
  "1wk": "Haftalık (1wk)",
};

const RELIABILITY_LABELS: Record<ScenarioReliability, string> = {
  low: "Düşük güvenilirlik",
  medium: "Orta güvenilirlik",
  high: "Yüksek güvenilirlik",
};

const INDICATOR_LABELS: Record<string, string> = {
  sma_20: "SMA 20",
  sma_50: "SMA 50",
  sma_200: "SMA 200",
  ema_12: "EMA 12",
  ema_26: "EMA 26",
  rsi_14: "RSI 14",
  macd_line: "MACD çizgisi",
  macd_signal: "MACD sinyal çizgisi",
  macd_histogram: "MACD histogramı",
  bollinger_basis: "Bollinger orta bandı",
  bollinger_upper: "Bollinger üst bandı",
  bollinger_lower: "Bollinger alt bandı",
  atr_14: "ATR 14",
};

const KIND_LABELS: Record<string, string> = {
  support: "Destek",
  resistance: "Direnç",
  last_close: "Son kapanış",
  indicator: "Gösterge",
};

const WARNING_LABELS: Record<string, string> = {
  stale_daily_data: "Günlük veri gecikmiş görünüyor.",
  stale_weekly_data: "Haftalık veri gecikmiş görünüyor.",
  incomplete_bars_excluded: "Tamamlanmamış barlar analizden dışlandı.",
  weekly_data_unavailable: "Haftalık (1wk) veri mevcut değil.",
  insufficient_weekly_history_for_long_term:
    "Uzun vadeli değerlendirme için yeterli haftalık geçmiş bulunmuyor.",
};

function warningLabel(warning: string): string {
  if (WARNING_LABELS[warning]) {
    return WARNING_LABELS[warning];
  }
  const [prefix, code] = warning.split(":");
  if (code && WARNING_LABELS[code]) {
    return `${prefix}: ${WARNING_LABELS[code]}`;
  }
  return warning;
}

function formatIsoDate(iso: string | null | undefined): string {
  if (!iso) {
    return "—";
  }
  const [year, month, day] = iso.split("-");
  if (!year || !month || !day) {
    return iso;
  }
  return `${day}.${month}.${year}`;
}

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) {
    return "—";
  }
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return new Intl.DateTimeFormat("tr-TR", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(parsed);
}

function formatLevel(value: number): string {
  return new Intl.NumberFormat("tr-TR", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(value);
}

function formatSignedPct(value: number): string {
  const formatted = new Intl.NumberFormat("tr-TR", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(value);
  return `%${value > 0 ? "+" : ""}${formatted}`;
}

function sufficiencyLabel(value: string | null): string {
  if (!value) {
    return "—";
  }
  const labels: Record<string, string> = {
    sufficient: "Yeterli",
    partial: "Kısmi",
    insufficient: "Yetersiz",
  };
  return labels[value] ?? value;
}

interface AIReportPanelProps {
  instrumentId: number | null;
  instrumentLabel: string;
  timeframe: ChartTimeframe;
}

export function AIReportPanel({ instrumentId, instrumentLabel, timeframe }: AIReportPanelProps) {
  const [force, setForce] = useState(false);
  const [selectedReportId, setSelectedReportId] = useState<number | null>(null);
  const [listLimit, setListLimit] = useState(20);

  const isDaily = timeframe === "1d";
  const listQuery = useAIReportList(isDaily ? instrumentId : null, "1d", listLimit);
  const detailQuery = useAIReportDetail(selectedReportId);
  const createMutation = useCreateAIReport();

  const generated = createMutation.data?.response;
  const generatedReused = generated?.reused ?? false;
  const generatedReport =
    generated && (selectedReportId == null || selectedReportId === generated.report.id)
      ? generated.report
      : undefined;
  const shownReport: AIReportDetail | undefined =
    detailQuery.isError ? undefined : (detailQuery.data ?? generatedReport);
  const isGenerating = createMutation.isPending;

  const handleGenerate = () => {
    if (instrumentId == null || isGenerating) {
      return;
    }
    createMutation.mutate(
      { instrumentId, force },
      {
        onSuccess: (result) => {
          setSelectedReportId(result.response.report.id);
        },
      },
    );
  };

  if (!isDaily) {
    return (
      <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5" aria-label="AI analiz raporu">
        <h2 className="text-base font-semibold text-slate-900">AI Teknik Analiz Raporu</h2>
        <p className="mt-2 text-sm leading-relaxed text-slate-600">
          AI raporları <strong>günlük (1d)</strong> çapasında günlük ve haftalık veriler birlikte
          değerlendirilerek üretilir.
          {timeframe === "1wk"
            ? " Haftalık (1wk) grafik görünümünde ayrı rapor üretilmez;"
            : ` Seçili zaman dilimi (${timeframe}) için raporlama desteklenmiyor;`}{" "}
          günlük görünüme geçerek rapor üretebilirsiniz.
        </p>
      </section>
    );
  }

  const listItems = listQuery.data?.items ?? [];
  const listTotal = listQuery.data?.total ?? 0;

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5" aria-label="AI analiz raporu">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-slate-900">AI Teknik Analiz Raporu</h2>
          <p className="mt-1 text-sm text-slate-600">
            {instrumentLabel} · Günlük (1d) + Haftalık (1wk) · Doğrulanmış verilerle manuel üretim
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <label className="inline-flex items-center gap-2 text-sm text-slate-700">
            <input
              type="checkbox"
              checked={force}
              disabled={isGenerating}
              onChange={(event) => setForce(event.target.checked)}
              className="h-4 w-4 rounded border-slate-300"
            />
            Zorla yeniden üret
          </label>
          <button
            type="button"
            disabled={instrumentId == null || isGenerating}
            onClick={handleGenerate}
            className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isGenerating ? "Rapor üretiliyor..." : "AI Raporu Üret"}
          </button>
        </div>
      </div>

      {isGenerating ? (
        <div className="mt-4">
          <ChartStatus
            variant="loading"
            title="AI raporu üretiliyor..."
            message="Doğrulanmış günlük ve haftalık snapshot'lar yapay zekâ ile yorumlanıyor; bu işlem biraz zaman alabilir."
          />
        </div>
      ) : null}

      {createMutation.isError ? (
        <div className="mt-4">
          <ChartStatus
            variant="error"
            title="Rapor üretilemedi"
            message={aiReportErrorMessage(createMutation.error)}
          />
        </div>
      ) : null}

      {generated && generatedReused && !createMutation.isPending ? (
        <p className="mt-3 rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-900">
          Aynı veri için mevcut rapor yeniden kullanıldı; yeni bir üretim yapılmadı.
        </p>
      ) : null}

      {detailQuery.isLoading && selectedReportId != null ? (
        <div className="mt-4">
          <ChartStatus
            variant="loading"
            title="Rapor yükleniyor..."
            message="Arşivdeki rapor backend'den alınıyor."
          />
        </div>
      ) : null}

      {detailQuery.isError ? (
        <div className="mt-4">
          <ChartStatus
            variant="error"
            title="Rapor açılamadı"
            message={aiReportErrorMessage(detailQuery.error)}
            onRetry={() => {
              void detailQuery.refetch();
            }}
          />
        </div>
      ) : null}

      {shownReport ? <ReportBody report={shownReport} /> : null}

      <div className="mt-6 border-t border-slate-100 pt-4">
        <h3 className="text-sm font-semibold text-slate-900">Geçmiş raporlar</h3>
        {listQuery.isLoading ? (
          <p className="mt-2 text-sm text-slate-600">Geçmiş raporlar yükleniyor...</p>
        ) : listQuery.isError ? (
          <div className="mt-2">
            <ChartStatus
              variant="error"
              title="Geçmiş raporlar alınamadı"
              message={aiReportErrorMessage(listQuery.error)}
              onRetry={() => {
                void listQuery.refetch();
              }}
            />
          </div>
        ) : listItems.length === 0 ? (
          <p className="mt-2 text-sm text-slate-600">
            Bu enstrüman için henüz AI raporu üretilmedi. Yukarıdaki butondan ilk raporu üretebilirsiniz.
          </p>
        ) : (
          <>
            <ul className="mt-2 divide-y divide-slate-100">
              {listItems.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    aria-pressed={item.id === shownReport?.id}
                    onClick={() => setSelectedReportId(item.id)}
                    className={`flex w-full flex-wrap items-center justify-between gap-2 px-2 py-2 text-left text-sm hover:bg-slate-50 ${
                      item.id === shownReport?.id ? "bg-slate-50 font-medium text-slate-900" : "text-slate-700"
                    }`}
                  >
                    <span>{item.headline}</span>
                    <span className="text-xs text-slate-500">
                      Veri: {formatIsoDate(item.as_of_bar_date)} · Üretim: {formatDateTime(item.created_at)} ·{" "}
                      {item.model_name}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
            <p className="mt-2 text-xs text-slate-500">Toplam {listTotal} rapor arşivlendi.</p>
            {listItems.length < listTotal ? (
              <button
                type="button"
                onClick={() => setListLimit((previous) => previous + 20)}
                className="mt-2 rounded-md border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
              >
                Daha fazla göster
              </button>
            ) : null}
          </>
        )}
      </div>

      <p className="mt-4 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs leading-relaxed text-amber-900">
        {AI_REPORT_DISCLAIMER}
      </p>
    </section>
  );
}

function ReportBody({ report }: { report: AIReportDetail }) {
  const content = report.report_json;
  if (isAIReportContentV2(content)) {
    return <V2ReportBody report={report} content={content} />;
  }
  return <LegacyReportBody report={report} content={content} />;
}

// --- M4.1 multi-timeframe renderer ----------------------------------------

function V2ReportBody({ report, content }: { report: AIReportDetail; content: AIReportContentV2 }) {
  const dq = content.data_quality;
  const timeframes = dq.timeframes_used.length > 0 ? dq.timeframes_used.join(", ") : "1d";
  const hasWeeklyData = dq.timeframes_used.includes("1wk");

  return (
    <article className="mt-5 space-y-5">
      <header>
        <h3 className="text-lg font-semibold text-slate-900">{content.headline}</h3>
        <dl className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-xs text-slate-600">
          <span>
            Son tamamlanmış veri tarihi: <strong>{formatIsoDate(content.as_of_bar_date)}</strong>
          </span>
          <span>
            Rapor üretim tarihi: <strong>{formatIsoDate(dq.report_generated_date)}</strong>
          </span>
          <span>Kullanılan zaman dilimleri: {timeframes}</span>
          <span>Para birimi: {report.currency}</span>
          <span>Veri kaynağı: {dq.data_source || report.data_source || "—"}</span>
          <span>
            Üretim: {formatDateTime(report.created_at)} · {report.provider_name} / {report.model_name}
          </span>
          {report.data_delay_note ? <span>Veri notu: {report.data_delay_note}</span> : null}
        </dl>
      </header>

      <DataWarningBanners content={content} />

      <section aria-label="Yönetici Özeti">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h4 className="text-sm font-semibold text-slate-900">Yönetici Özeti</h4>
          <OutlookBadge outlook={content.overall_technical_outlook} />
        </div>
        <p className="mt-2 rounded-lg border border-slate-200 bg-slate-50 p-3 text-base leading-relaxed text-slate-800">
          {content.executive_summary}
        </p>
      </section>

      <section>
        <h4 className="text-sm font-semibold text-slate-900">Vade Bazlı Görünüm</h4>
        <div className="mt-2 grid gap-3 lg:grid-cols-3">
          <HorizonCard
            title="Kısa Vade"
            timeframe="1d"
            assessment={content.time_horizon_analysis.short_term}
            tone="sky"
          />
          <HorizonCard
            title="Orta Vade"
            timeframe="1wk"
            assessment={content.time_horizon_analysis.medium_term}
            tone="indigo"
          />
          <HorizonCard
            title="Uzun Vade"
            timeframe="1wk"
            assessment={content.time_horizon_analysis.long_term}
            tone="violet"
          />
        </div>
      </section>

      <details className="rounded-lg border border-slate-200 bg-white p-3">
        <summary className="cursor-pointer text-sm font-semibold text-slate-900">
          Gösterge Yorumları ({content.indicator_interpretation.length})
        </summary>
        <div className="mt-3">
          {content.indicator_interpretation.length === 0 ? (
            <p className="text-sm text-slate-600">
              Yeterli/geçerli gösterge değeri bulunmadığı için yorum eklenmedi.
            </p>
          ) : (
            <ul className="space-y-3">
              {content.indicator_interpretation.map((item, index) => (
                <li
                  key={`${item.timeframe}-${item.indicator}-${index}`}
                  className="rounded-md border border-slate-200 p-2.5 text-sm text-slate-700"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium text-slate-900">
                      {TIMEFRAME_LABELS[item.timeframe]} ·{" "}
                      {INDICATOR_LABELS[item.indicator] ?? item.indicator}
                    </span>
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-800">
                      {formatLevel(item.value)}
                    </span>
                    <span className="rounded border border-slate-200 px-1.5 py-0.5 text-xs text-slate-700">
                      {item.state}
                    </span>
                  </div>
                  <p className="mt-1">{item.meaning}</p>
                  <p className="mt-1 text-xs text-slate-600">
                    <strong>Uyum/çelişki:</strong> {item.consistency}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </div>
      </details>

      <section>
        <h4 className="text-sm font-semibold text-slate-900">Destek ve Direnç Analizi</h4>
        <p className="mt-1 text-sm leading-relaxed text-slate-700">
          {content.support_resistance_analysis.summary}
        </p>
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <SupportResistanceColumn
            title="Destek bölgeleri"
            items={content.support_resistance_analysis.supports}
            currency={report.currency}
            tone="support"
          />
          <SupportResistanceColumn
            title="Direnç bölgeleri"
            items={content.support_resistance_analysis.resistances}
            currency={report.currency}
            tone="resistance"
          />
        </div>
      </section>

      <section>
        <h4 className="text-sm font-semibold text-slate-900">Senaryolar</h4>
        <div className="mt-2 grid gap-3 lg:grid-cols-3">
          <ScenarioCard label="Olumlu Senaryo" scenario={content.scenarios.bullish} tone="bullish" currency={report.currency} />
          <ScenarioCard label="Ana Senaryo" scenario={content.scenarios.base} tone="base" currency={report.currency} />
          <ScenarioCard label="Olumsuz Senaryo" scenario={content.scenarios.bearish} tone="bearish" currency={report.currency} />
        </div>
      </section>

      <section>
        <h4 className="text-sm font-semibold text-slate-900">İzleme Listesi</h4>
        <ul className="mt-1 list-disc space-y-1 pl-5 text-sm leading-relaxed text-slate-700">
          {content.watchlist.map((item, index) => (
            <li key={`${item.title}-${index}`}>
              <strong>{item.title}:</strong> {item.detail}
              {item.reference ? (
                <span className="text-slate-600">
                  {" "}
                  Referans: {referenceLabel(item.reference)} ({formatLevel(item.reference.level)}{" "}
                  {report.currency})
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      </section>

      <section>
        <h4 className="text-sm font-semibold text-slate-900">Veri Kalitesi ve Sınırlamalar</h4>
        <dl className="mt-2 grid gap-x-6 gap-y-2 text-sm text-slate-700 sm:grid-cols-2">
          <DataQualityRow
            label="Son tamamlanmış veri tarihi"
            value={formatIsoDate(dq.last_completed_bar_date)}
          />
          <DataQualityRow label="Rapor üretim tarihi" value={formatIsoDate(dq.report_generated_date)} />
          <DataQualityRow label="Kullanılan zaman dilimleri" value={timeframes} />
          <DataQualityRow label="Veri kaynağı" value={dq.data_source || "—"} />
          <DataQualityRow
            label="Günlük (1d) son bar"
            value={`${formatIsoDate(dq.daily_last_bar_date)} · yaş: ${dq.daily_data_age_days ?? "—"} gün · ${
              sufficiencyLabel(dq.daily_data_sufficiency)
            } · ${dq.daily_bar_count} bar`}
          />
          <DataQualityRow
            label="Haftalık (1wk) son bar"
            value={
              hasWeeklyData && dq.weekly_last_bar_date
                ? `${formatIsoDate(dq.weekly_last_bar_date)} · yaş: ${
                    dq.weekly_data_age_days ?? "—"
                  } gün · ${sufficiencyLabel(dq.weekly_data_sufficiency)} · ${
                    dq.weekly_bar_count ?? "—"
                  } bar`
                : "Mevcut değil"
            }
          />
          <DataQualityRow
            label="Uzun vadeli haftalık geçmiş yeterli mi"
            value={dq.weekly_history_sufficient_for_long_term ? "Evet" : "Hayır"}
          />
          <DataQualityRow
            label="Tamamlanmamış bar dışlandı mı"
            value={
              dq.incomplete_bars_excluded > 0
                ? `Evet — ${dq.incomplete_bars_excluded} (1d: ${dq.excluded_daily_incomplete_bars}, 1wk: ${dq.excluded_weekly_incomplete_bars})`
                : "Hayır"
            }
          />
          <DataQualityRow
            label="Veri gecikmesi (stale)"
            value={`${dq.stale ? "Evet" : "Hayır"} (1d: ${dq.daily_stale ? "Evet" : "Hayır"}, 1wk: ${
              dq.weekly_stale ? "Evet" : "Hayır"
            })`}
          />
        </dl>
        {dq.data_gap_note ? (
          <p className="mt-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
            <strong>Veri tarihi / rapor tarihi farkı:</strong> {dq.data_gap_note}
          </p>
        ) : null}
        {dq.warnings.length > 0 ? (
          <div className="mt-3">
            <p className="text-sm font-medium text-slate-800">Veri uyarıları</p>
            <ul className="mt-1 list-disc space-y-1 pl-5 text-sm text-slate-700">
              {dq.warnings.map((warning) => (
                <li key={warning}>{warningLabel(warning)}</li>
              ))}
            </ul>
          </div>
        ) : null}
        {dq.notes.length > 0 ? (
          <div className="mt-3">
            <p className="text-sm font-medium text-slate-800">Veri kalitesi notları</p>
            <ul className="mt-1 list-disc space-y-1 pl-5 text-sm text-slate-700">
              {dq.notes.map((note, index) => (
                <li key={`${index}-${note}`}>{note}</li>
              ))}
            </ul>
          </div>
        ) : null}
        {dq.model_note ? (
          <p className="mt-3 text-sm text-slate-700">
            <strong>Değerlendirme notu:</strong> {dq.model_note}
          </p>
        ) : null}
        {content.limitations ? (
          <p className="mt-3 rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-700">
            <strong>Veri sınırlamaları:</strong> {content.limitations}
          </p>
        ) : null}
      </section>
    </article>
  );
}

function DataWarningBanners({ content }: { content: AIReportContentV2 }) {
  const dq = content.data_quality;
  const warnings: React.ReactNode[] = [];
  if (dq.stale) {
    warnings.push(
      <div
        key="stale"
        role="alert"
        className="rounded-lg border border-rose-300 bg-rose-50 px-3 py-2 text-sm text-rose-900"
      >
        <p className="font-semibold">
          Veri güncel değil — son tamamlanmış veri{" "}
          {formatIsoDate(dq.daily_last_bar_date ?? content.as_of_bar_date)} tarihine ait.
        </p>
        {dq.data_gap_note ? <p className="mt-1">{dq.data_gap_note}</p> : null}
        {dq.warnings.includes("stale_daily_data") && dq.daily_data_age_days != null ? (
          <p className="mt-1">Günlük veri yaşı: {dq.daily_data_age_days} gün.</p>
        ) : null}
        {dq.warnings.includes("stale_weekly_data") && dq.weekly_data_age_days != null ? (
          <p className="mt-1">Haftalık veri yaşı: {dq.weekly_data_age_days} gün.</p>
        ) : null}
      </div>,
    );
  }
  if (!dq.timeframes_used.includes("1wk")) {
    warnings.push(
      <div
        key="weekly-missing"
        role="status"
        className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900"
      >
        <p className="font-semibold">Haftalık (1wk) veri bulunmuyor.</p>
        <p className="mt-1">
          Orta ve uzun vadeli teknik görünüm değerlendirilemiyor; eksik veri günlük verilerden
          türetilmez.
        </p>
      </div>,
    );
  } else if (!dq.weekly_history_sufficient_for_long_term) {
    warnings.push(
      <div
        key="long-term-insufficient"
        role="status"
        className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900"
      >
        <p className="font-semibold">
          Uzun vadeli değerlendirme için yeterli haftalık geçmiş bulunmuyor.
        </p>
        <p className="mt-1">
          Haftalık bar sayısı: {dq.weekly_bar_count ?? "—"}. Uzun vadeli görünüm veri yetersiz
          olarak işaretlendi.
        </p>
      </div>,
    );
  }
  if (dq.incomplete_bars_excluded > 0) {
    warnings.push(
      <div
        key="incomplete"
        role="status"
        className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900"
      >
        Analizden {dq.incomplete_bars_excluded} tamamlanmamış bar dışlandı (1d:{" "}
        {dq.excluded_daily_incomplete_bars}, 1wk: {dq.excluded_weekly_incomplete_bars}).
      </div>,
    );
  }
  if (warnings.length === 0) {
    return null;
  }
  return <div className="space-y-2">{warnings}</div>;
}

function OutlookBadge({ outlook }: { outlook: ReportOutlook }) {
  return (
    <span
      className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${OUTLOOK_STYLES[outlook]}`}
    >
      {OUTLOOK_LABELS[outlook]}
    </span>
  );
}

const HORIZON_TONES = {
  sky: "border-sky-200 bg-sky-50/70",
  indigo: "border-indigo-200 bg-indigo-50/70",
  violet: "border-violet-200 bg-violet-50/70",
} as const;

function HorizonCard({
  title,
  timeframe,
  assessment,
  tone,
}: {
  title: string;
  timeframe: ReportTimeframe;
  assessment: HorizonAssessment;
  tone: keyof typeof HORIZON_TONES;
}) {
  return (
    <section
      aria-label={`${title} görünümü`}
      className={`rounded-lg border p-3 text-sm text-slate-700 ${
        assessment.outlook === "insufficient_data"
          ? `border-dashed ${HORIZON_TONES[tone]}`
          : HORIZON_TONES[tone]
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h5 className="font-semibold text-slate-900">
          {title} <span className="text-xs font-normal text-slate-500">({timeframe})</span>
        </h5>
        <OutlookBadge outlook={assessment.outlook} />
      </div>
      <p className="mt-2">
        <strong>Görünüm:</strong> {OUTLOOK_LABELS[assessment.outlook]}
      </p>
      <p className="mt-2">
        <strong>Ne görüyoruz?</strong> {assessment.what_we_see}
      </p>
      <p className="mt-2">
        <strong>Bunun yatırımcı açısından anlamı nedir?</strong> {assessment.investor_meaning}
      </p>
      <p className="mt-2">
        <strong>Görünümü ne değiştirebilir?</strong> {assessment.what_could_change}
      </p>
    </section>
  );
}

function SupportResistanceColumn({
  title,
  items,
  currency,
  tone,
}: {
  title: string;
  items: SupportResistanceLevel[];
  currency: string;
  tone: "support" | "resistance";
}) {
  const border = tone === "support" ? "border-emerald-200 bg-emerald-50/50" : "border-rose-200 bg-rose-50/50";
  return (
    <div className="rounded-lg border border-slate-200 p-3">
      <p className="font-medium text-slate-800">{title}</p>
      {items.length === 0 ? (
        <p className="mt-1 text-sm text-slate-600">Belirgin bir bölge belirtilmedi.</p>
      ) : (
        <ul className="mt-2 space-y-2">
          {items.map((item, index) => (
            <li
              key={`${item.timeframe}-${item.level}-${index}`}
              className={`rounded-md border p-2 text-sm text-slate-700 ${border}`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium text-slate-900">{item.label}</span>
                <span className="rounded bg-white/70 px-1.5 py-0.5 text-xs text-slate-600">
                  {TIMEFRAME_LABELS[item.timeframe]}
                </span>
              </div>
              <p className="mt-1">
                Seviye: <strong>{formatLevel(item.level)}</strong> {currency} · Son kapanışa uzaklık:{" "}
                <strong>{formatSignedPct(item.distance_pct)}</strong>
              </p>
              <p className="mt-1">{item.significance}</p>
              <p className="mt-1 text-xs text-slate-600">
                <strong>Kırılım/tepki:</strong> {item.breakout_implication}
              </p>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

const SCENARIO_TONES = {
  bullish: "border-emerald-300 bg-emerald-50/70",
  base: "border-slate-300 bg-slate-50",
  bearish: "border-rose-300 bg-rose-50/70",
} as const;

function ScenarioCard({
  label,
  scenario,
  tone,
  currency,
}: {
  label: string;
  scenario: ScenarioV2;
  tone: keyof typeof SCENARIO_TONES;
  currency: string;
}) {
  return (
    <section aria-label={`${label}: ${scenario.name}`} className={`rounded-lg border p-3 text-sm text-slate-700 ${SCENARIO_TONES[tone]}`}>
      <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">{label}</p>
      <div className="mt-1 flex flex-wrap items-center justify-between gap-2">
        <h5 className="font-semibold text-slate-900">{scenario.name}</h5>
        <span className="rounded-full border border-slate-200 bg-white/70 px-2 py-0.5 text-[11px] text-slate-600">
          {RELIABILITY_LABELS[scenario.reliability]}
        </span>
      </div>
      <dl className="mt-2 space-y-1.5">
        <div>
          <dt className="font-medium text-slate-800">Tetikleyici koşul</dt>
          <dd>{scenario.trigger_condition}</dd>
        </div>
        <div>
          <dt className="font-medium text-slate-800">İzlenecek seviye/bölge</dt>
          <dd>
            {referenceLabel(scenario.key_level)} ({formatLevel(scenario.key_level.level)} {currency})
          </dd>
        </div>
        <div>
          <dt className="font-medium text-slate-800">Beklenen teknik davranış</dt>
          <dd>{scenario.expected_technical_behavior}</dd>
        </div>
        <div>
          <dt className="font-medium text-slate-800">Destekleyen göstergeler</dt>
          <dd>
            <ul className="list-disc space-y-0.5 pl-5">
              {scenario.supporting_factors.map((factor, index) => (
                <li key={`${index}-${factor}`}>{factor}</li>
              ))}
            </ul>
          </dd>
        </div>
        <div>
          <dt className="font-medium text-slate-800">Geçersizlik koşulu</dt>
          <dd>{scenario.invalidation_condition}</dd>
        </div>
      </dl>
    </section>
  );
}

function referenceLabel(reference: PriceReferenceV2): string {
  return `${TIMEFRAME_LABELS[reference.timeframe]} · ${
    KIND_LABELS[reference.kind] ?? reference.kind
  } · ${reference.label}`;
}

function DataQualityRow({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs text-slate-500">{label}</dt>
      <dd className="font-medium text-slate-800">{value}</dd>
    </div>
  );
}

// --- legacy v1 renderer (archive compatibility) ----------------------------

function LegacyReportBody({
  report,
  content,
}: {
  report: AIReportDetail;
  content: LegacyAIReportContent;
}) {
  return (
    <article className="mt-5 space-y-5">
      <header>
        <h3 className="text-lg font-semibold text-slate-900">{content.headline}</h3>
        <p className="mt-1 text-xs font-medium uppercase tracking-wide text-slate-500">
          Eski rapor biçimi (v{content.schema_version})
        </p>
        <dl className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-xs text-slate-600">
          <span>
            Veri tarihi: <strong>{formatIsoDate(content.as_of_bar_date)}</strong>
          </span>
          <span>Rapor üretim tarihi: {formatDateTime(report.created_at)}</span>
          <span>Zaman dilimi: {report.timeframe}</span>
          <span>Para birimi: {report.currency}</span>
          <span>Veri kaynağı: {report.data_source || "—"}</span>
          <span>
            Üretim: {formatDateTime(report.created_at)} · {report.provider_name} / {report.model_name}
          </span>
          {report.data_delay_note ? <span>Veri notu: {report.data_delay_note}</span> : null}
        </dl>
      </header>

      <ReportSection title="Genel Değerlendirme">
        <p>{content.overall_view}</p>
      </ReportSection>

      <ReportSection title="Trend Analizi">
        <p>
          <strong>Yön:</strong> {labelFor(content.trend.direction)}
        </p>
        <p className="mt-1">{content.trend.summary}</p>
        <EvidenceList items={content.trend.evidence} />
      </ReportSection>

      <ReportSection title="Momentum Analizi">
        <p>
          <strong>Yön:</strong> {labelFor(content.momentum.direction)}
        </p>
        <p className="mt-1">{content.momentum.summary}</p>
        <EvidenceList items={content.momentum.evidence} />
      </ReportSection>

      <ReportSection title="Volatilite Değerlendirmesi">
        <p>
          <strong>Durum:</strong> {labelFor(content.volatility.regime)}
        </p>
        <p className="mt-1">{content.volatility.summary}</p>
        <EvidenceList items={content.volatility.evidence} />
      </ReportSection>

      <ReportSection title="Destek ve Direnç Değerlendirmesi">
        <p>{content.support_resistance.summary}</p>
        <div className="mt-2 grid gap-3 sm:grid-cols-2">
          <div>
            <p className="font-medium text-slate-800">Destek bölgeleri</p>
            {content.support_resistance.key_supports.length === 0 ? (
              <p className="mt-1 text-slate-600">Belirgin bir destek bölgesi belirtilmedi.</p>
            ) : (
              <ul className="mt-1 list-disc space-y-1 pl-5">
                {content.support_resistance.key_supports.map((reference, index) => (
                  <li key={`${reference.level}-${index}`}>
                    {reference.label}: <strong>{formatLevel(reference.level)}</strong> {report.currency}
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div>
            <p className="font-medium text-slate-800">Direnç bölgeleri</p>
            {content.support_resistance.key_resistances.length === 0 ? (
              <p className="mt-1 text-slate-600">Belirgin bir direnç bölgesi belirtilmedi.</p>
            ) : (
              <ul className="mt-1 list-disc space-y-1 pl-5">
                {content.support_resistance.key_resistances.map((reference, index) => (
                  <li key={`${reference.level}-${index}`}>
                    {reference.label}: <strong>{formatLevel(reference.level)}</strong> {report.currency}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </ReportSection>

      <ReportSection title="Olumlu Sinyaller">
        <EvidenceList items={content.positive_signals} emptyText="Belirgin bir olumlu sinyal belirtilmedi." />
      </ReportSection>

      <ReportSection title="Riskler">
        <EvidenceList items={content.risks} emptyText="Belirgin bir risk belirtilmedi." />
      </ReportSection>

      <ReportSection title="Çelişen Sinyaller">
        <EvidenceList
          items={content.conflicting_signals}
          emptyText="Belirgin bir çelişen sinyal belirtilmedi."
        />
      </ReportSection>

      <ReportSection title="Olası Senaryolar">
        <div className="space-y-3">
          {content.scenarios.map((scenario) => (
            <div key={scenario.name} className="rounded-md border border-slate-200 p-3">
              <p className="font-medium text-slate-900">{scenario.name}</p>
              <dl className="mt-1 space-y-1">
                <div>
                  <dt className="inline font-medium text-slate-700">Koşul: </dt>
                  <dd className="inline">{scenario.condition}</dd>
                </div>
                <div>
                  <dt className="inline font-medium text-slate-700">Beklenen davranış: </dt>
                  <dd className="inline">{scenario.expected_behavior}</dd>
                </div>
                {scenario.invalidation ? (
                  <div>
                    <dt className="inline font-medium text-slate-700">Geçersizlik: </dt>
                    <dd className="inline">{scenario.invalidation}</dd>
                  </div>
                ) : null}
              </dl>
            </div>
          ))}
        </div>
      </ReportSection>

      <ReportSection title="Sonuç">
        <p>{content.conclusion}</p>
      </ReportSection>

      {content.data_limitations ? (
        <ReportSection title="Veri Sınırlamaları">
          <p>{content.data_limitations}</p>
        </ReportSection>
      ) : null}
    </article>
  );
}

function ReportSection({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section>
      <h4 className="text-sm font-semibold text-slate-900">{title}</h4>
      <div className="mt-1 text-sm leading-relaxed text-slate-700">{children}</div>
    </section>
  );
}

function EvidenceList({ items, emptyText }: { items: EvidenceItem[]; emptyText?: string }) {
  if (items.length === 0) {
    return emptyText ? <p className="mt-1 text-slate-600">{emptyText}</p> : null;
  }
  return (
    <ul className="mt-2 list-disc space-y-1 pl-5">
      {items.map((item) => (
        <li key={`${item.title}-${item.detail}`}>
          <strong>{item.title}:</strong> {item.detail}
        </li>
      ))}
    </ul>
  );
}

function labelFor(value: string | undefined): string {
  if (!value) {
    return "Belirsiz";
  }
  return TREND_LABELS[value] ?? value;
}
