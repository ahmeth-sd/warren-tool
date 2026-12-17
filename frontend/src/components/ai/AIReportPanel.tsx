import { useState } from "react";
import type { ChartTimeframe } from "../../api/chart";
import {
  aiReportErrorMessage,
  useAIReportDetail,
  useAIReportList,
  useCreateAIReport,
  type AIReportDetail,
  type EvidenceItem,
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
          AI raporları şu anda yalnızca <strong>günlük (1d)</strong> zaman diliminde destekleniyor.
          {timeframe === "1wk" ? " Haftalık (1wk) raporlama desteklenmiyor;" : ` Seçili zaman dilimi (${timeframe}) için raporlama desteklenmiyor;`}{" "}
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
            {instrumentLabel} · Günlük (1d) · Doğrulanmış verilerle manuel üretim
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
            message="Doğrulanmış snapshot yapay zekâ ile yorumlanıyor; bu işlem biraz zaman alabilir."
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
  return (
    <article className="mt-5 space-y-5">
      <header>
        <h3 className="text-lg font-semibold text-slate-900">{content.headline}</h3>
        <dl className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-xs text-slate-600">
          <span>
            Veri tarihi: <strong>{formatIsoDate(report.as_of_bar_date)}</strong>
          </span>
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
