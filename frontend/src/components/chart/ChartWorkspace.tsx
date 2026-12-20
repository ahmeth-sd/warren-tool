import { useState } from "react";
import {
  useChartData,
  useInstrumentTimeframes,
  type ChartData,
  type ChartTimeframe,
} from "../../api/chart";
import { useInstruments } from "../../api/instruments";
import { AIReportPanel } from "../ai/AIReportPanel";
import { ChartStatus } from "./ChartStatus";
import { IndicatorToggles } from "./IndicatorToggles";
import { InstrumentSelect } from "./InstrumentSelect";
import { PriceChart } from "./PriceChart";
import { TimeframeSwitch } from "./TimeframeSwitch";
import { CHART_COLORS } from "./chartOptions";
import { lastSeriesValue } from "./seriesAdapters";
import { formatIsoDateTime } from "./timeFormat";
import { DEFAULT_CHART_VISIBILITY, type ChartVisibility } from "./usePriceChart";

type VisibilityKey = keyof ChartVisibility;

function formatIsoDate(iso: string | null): string {
  if (!iso) {
    return "—";
  }
  const [year, month, day] = iso.split("-");
  if (!year || !month || !day) {
    return iso;
  }
  return `${day}.${month}.${year}`;
}

function formatMoney(value: number | null, currency: string): string {
  if (value == null) {
    return "—";
  }
  try {
    return new Intl.NumberFormat("tr-TR", {
      style: "currency",
      currency,
      maximumFractionDigits: 2,
    }).format(value);
  } catch {
    return value.toFixed(2);
  }
}

function formatNumber(value: number | null, digits = 2): string {
  if (value == null) {
    return "—";
  }
  return new Intl.NumberFormat("tr-TR", {
    maximumFractionDigits: digits,
  }).format(value);
}

function resolveActiveTimeframe(
  selected: ChartTimeframe,
  options: { timeframe: ChartTimeframe }[],
  isSuccess: boolean,
): ChartTimeframe {
  if (!isSuccess || options.length === 0) {
    return selected;
  }
  if (options.some((option) => option.timeframe === selected)) {
    return selected;
  }
  const daily = options.find((option) => option.timeframe === "1d");
  return daily?.timeframe ?? options[0]!.timeframe;
}

interface LegendEntry {
  label: string;
  color: string;
  value: number | null;
  visible: boolean;
}

function buildLegend(data: ChartData | undefined, visibility: ChartVisibility): LegendEntry[] {
  if (!data) {
    return [];
  }
  const series = data.series;
  const entries: LegendEntry[] = [
    { label: "SMA 20", color: CHART_COLORS.sma20, value: lastSeriesValue(series.sma_20), visible: visibility.sma20 },
    { label: "SMA 50", color: CHART_COLORS.sma50, value: lastSeriesValue(series.sma_50), visible: visibility.sma50 },
    { label: "SMA 200", color: CHART_COLORS.sma200, value: lastSeriesValue(series.sma_200), visible: visibility.sma200 },
    { label: "EMA 12", color: CHART_COLORS.ema12, value: lastSeriesValue(series.ema_12), visible: visibility.ema12 },
    { label: "EMA 26", color: CHART_COLORS.ema26, value: lastSeriesValue(series.ema_26), visible: visibility.ema26 },
    { label: "EMA 50", color: CHART_COLORS.ema50, value: lastSeriesValue(series.ema_50), visible: visibility.ema50 },
    { label: "BB üst", color: CHART_COLORS.bollinger, value: lastSeriesValue(series.bollinger_upper), visible: visibility.bollinger },
    { label: "BB baz", color: CHART_COLORS.bollinger, value: lastSeriesValue(series.bollinger_basis), visible: visibility.bollinger },
    { label: "BB alt", color: CHART_COLORS.bollinger, value: lastSeriesValue(series.bollinger_lower), visible: visibility.bollinger },
    { label: "RSI 14", color: CHART_COLORS.rsi, value: lastSeriesValue(series.rsi_14), visible: visibility.rsi },
    { label: "MACD", color: CHART_COLORS.macdLine, value: lastSeriesValue(series.macd_line), visible: visibility.macd },
  ];
  return entries.filter((entry) => entry.visible);
}

interface ChartWorkspaceProps {
  initialInstrumentId?: number | null;
  onBackToDashboard?: () => void;
  onInstrumentChange?: (instrumentId: number) => void;
}

export function ChartWorkspace({
  initialInstrumentId = null,
  onBackToDashboard,
  onInstrumentChange,
}: ChartWorkspaceProps = {}) {
  const instrumentsQuery = useInstruments();
  const instruments = instrumentsQuery.data ?? [];

  const [selectedInstrumentId, setSelectedInstrumentId] = useState<number | null>(
    initialInstrumentId,
  );
  const [timeframe, setTimeframe] = useState<ChartTimeframe>("1d");
  const [visibility, setVisibility] = useState<ChartVisibility>(DEFAULT_CHART_VISIBILITY);

  const effectiveInstrumentId =
    selectedInstrumentId ?? (instruments.length > 0 ? instruments[0]!.id : null);
  const activeInstrument =
    instruments.find((instrument) => instrument.id === effectiveInstrumentId) ?? null;
  const instrumentNotFound =
    instrumentsQuery.isSuccess &&
    instruments.length > 0 &&
    effectiveInstrumentId != null &&
    activeInstrument == null;

  const timeframesQuery = useInstrumentTimeframes(effectiveInstrumentId);
  const availableTimeframes = timeframesQuery.data ?? [];
  const activeTimeframe = resolveActiveTimeframe(
    timeframe,
    availableTimeframes,
    timeframesQuery.isSuccess,
  );

  const chartInstrumentId = timeframesQuery.isSuccess ? effectiveInstrumentId : null;
  const chartQuery = useChartData(chartInstrumentId, activeTimeframe);
  const rawData = chartQuery.data;
  // Never render a payload that belongs to the previous instrument/timeframe.
  const data =
    rawData &&
    rawData.instrument_id === effectiveInstrumentId &&
    rawData.timeframe === activeTimeframe
      ? rawData
      : undefined;
  const legend = buildLegend(data, visibility);
  const incompleteBarCount = data?.incomplete_bar_count ?? 0;
  const hasIncompleteBar =
    data != null &&
    data.bar_count > 0 &&
    (data.last_bar_complete === false || incompleteBarCount > 0);

  const handleToggle = (key: VisibilityKey) => {
    setVisibility((previous) => ({ ...previous, [key]: !previous[key] }));
  };

  const chartLoading = timeframesQuery.isLoading || chartQuery.isLoading;

  return (
    <section className="space-y-4">
      {onBackToDashboard ? (
        <div>
          <button
            type="button"
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
            onClick={onBackToDashboard}
          >
            ← Panele dön
          </button>
        </div>
      ) : null}
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
        <div className="flex flex-wrap items-end gap-4">
          <InstrumentSelect
            instruments={instruments}
            value={effectiveInstrumentId}
            disabled={instrumentsQuery.isLoading || instruments.length === 0}
            onChange={(instrumentId) => {
              setSelectedInstrumentId(instrumentId);
              if (instrumentId != null) {
                onInstrumentChange?.(instrumentId);
              }
            }}
          />
          <TimeframeSwitch
            value={activeTimeframe}
            options={availableTimeframes}
            disabled={timeframesQuery.isLoading || availableTimeframes.length === 0}
            onChange={setTimeframe}
          />
        </div>

        {instrumentsQuery.isLoading ? (
          <div className="mt-4">
            <ChartStatus
              variant="loading"
              title="Enstrümanlar yükleniyor..."
              message="Enstrüman listesi backend'den alınıyor."
            />
          </div>
        ) : null}

        {instrumentsQuery.isError ? (
          <div className="mt-4">
            <ChartStatus
              variant="error"
              title="Enstrüman listesi alınamadı"
              message={
                instrumentsQuery.error instanceof Error
                  ? instrumentsQuery.error.message
                  : "Bilinmeyen bir hata oluştu."
              }
              onRetry={() => {
                void instrumentsQuery.refetch();
              }}
            />
          </div>
        ) : null}

        {instrumentNotFound ? (
          <div className="mt-4">
            <ChartStatus
              variant="error"
              title="Enstrüman bulunamadı"
              message="Bu bağlantıdaki enstrüman kayıtlı değil veya kaldırılmış olabilir. Panele dönüp listeden tekrar seçin."
            />
          </div>
        ) : null}

        {!instrumentsQuery.isLoading && !instrumentsQuery.isError && instruments.length === 0 ? (
          <div className="mt-4">
            <ChartStatus
              variant="empty"
              title="Henüz enstrüman yok"
              message="Backend'de başlangıç enstrümanlarını seed edin (README M1.2) ve sayfayı yenileyin."
            />
          </div>
        ) : null}

        {activeInstrument && timeframesQuery.isLoading ? (
          <div className="mt-4">
            <ChartStatus
              variant="loading"
              title="Zaman dilimleri yükleniyor..."
              message="Kullanılabilir zaman dilimleri backend'den alınıyor."
            />
          </div>
        ) : null}

        {activeInstrument && timeframesQuery.isError ? (
          <div className="mt-4">
            <ChartStatus
              variant="error"
              title="Zaman dilimleri alınamadı"
              message={
                timeframesQuery.error instanceof Error
                  ? timeframesQuery.error.message
                  : "Bilinmeyen bir hata oluştu."
              }
              onRetry={() => {
                void timeframesQuery.refetch();
              }}
            />
          </div>
        ) : null}

        {activeInstrument &&
        timeframesQuery.isSuccess &&
        availableTimeframes.length === 0 ? (
          <div className="mt-4">
            <ChartStatus
              variant="empty"
              title="Saklı veri bulunan zaman dilimi yok"
              message="Bu enstrüman için doğrulanmış eşleme ile veri senkronize edin; ardından kullanılabilir zaman dilimleri burada listelenir."
            />
          </div>
        ) : null}

        {activeInstrument ? (
          <div className="mt-4 flex flex-wrap items-center gap-x-6 gap-y-1 text-sm text-slate-600">
            <span className="font-semibold text-slate-900">
              {activeInstrument.symbol} · {activeInstrument.name}
            </span>
            <span>
              {activeInstrument.exchange} · {activeInstrument.currency}
            </span>
            {data ? (
              <>
                {data.is_intraday ? (
                  <>
                    <span>
                      Son bar:{" "}
                      {formatIsoDateTime(
                        data.as_of_bar_timestamp ?? data.as_of_bar_date,
                      ) ?? "—"}
                      {data.timezone ? ` (${data.timezone})` : ""}
                    </span>
                    <span>Son fiyat: {formatMoney(data.last_close, data.currency)}</span>
                  </>
                ) : (
                  <>
                    <span>Son veri: {formatIsoDate(data.as_of_bar_date)}</span>
                    <span>
                      {data.timeframe === "1d" ? "Son veri kapanışı" : "Son kapanış"}:{" "}
                      {formatMoney(data.last_close, data.currency)}
                    </span>
                  </>
                )}
                <span>
                  Gösterilen bar: {data.bar_count} / hesaplanan: {data.history_bar_count}
                </span>
              </>
            ) : null}
          </div>
        ) : null}
      </div>

      {activeInstrument ? (
        <>
          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
            <IndicatorToggles visibility={visibility} onToggle={handleToggle} />
          </div>

          <div className="rounded-xl border border-slate-200 bg-white px-3 py-3 shadow-sm sm:px-4">
            {legend.length > 0 ? (
              <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600">
                {legend.map((entry) => (
                  <span key={entry.label} className="inline-flex items-center gap-1.5">
                    <span
                      className="inline-block h-2 w-2 rounded-full"
                      style={{ backgroundColor: entry.color }}
                      aria-hidden="true"
                    />
                    {entry.label}: {formatNumber(entry.value)}
                  </span>
                ))}
              </div>
            ) : null}

            {data && data.data_sufficiency !== "sufficient" && data.bar_count > 0 ? (
              <div className="mb-2">
                <ChartStatus
                  variant="insufficient"
                  title="Bu zaman dilimi için geçmiş veri kısmi"
                  message="Uzun dönem göstergelerin ısınma dönemleri boş bırakıldı. Daha uzun geçmiş için veri senkronizasyonu gerekebilir."
                />
              </div>
            ) : null}

            {hasIncompleteBar ? (
              <div className="mb-2">
                <ChartStatus
                  variant="insufficient"
                  title="Son bar tamamlanmamış"
                  message={`Grafikte tüm saklı barlar gösterilir (${incompleteBarCount} tamamlanmamış bar). Teknik analiz ve AI raporu yalnızca tamamlanmış barları kullanır; devam eden son bar hesaplamalara dahil edilmez.`}
                />
              </div>
            ) : null}

            <div className="relative">
              <PriceChart data={data ?? null} visibility={visibility} />

              {chartLoading ? (
                <div className="absolute inset-0 z-10 flex items-center justify-center bg-white/85 p-4">
                  <ChartStatus
                    variant="loading"
                    title="Grafik verisi yükleniyor..."
                    message="İndikatör serileri backend'den hesaplanıyor."
                  />
                </div>
              ) : null}

              {chartQuery.isError ? (
                <div className="absolute inset-0 z-10 flex items-center justify-center bg-white/85 p-4">
                  <ChartStatus
                    variant="error"
                    title="Grafik verisi alınamadı"
                    message={
                      chartQuery.error instanceof Error
                        ? chartQuery.error.message
                        : "Bilinmeyen bir hata oluştu."
                    }
                    onRetry={() => {
                      void chartQuery.refetch();
                    }}
                  />
                </div>
              ) : null}

              {data && data.bar_count === 0 ? (
                <div className="absolute inset-0 z-10 flex items-center justify-center bg-white/85 p-4">
                  <ChartStatus
                    variant="empty"
                    title="Seçili zaman diliminde saklı veri yok"
                    message="Veri hazırlamak için sağlayıcı sembol eşlemesini doğrulayın ve ilgili zaman dilimiyle senkronizasyonu çalıştırın (README M1.2)."
                  />
                </div>
              ) : null}
            </div>

            {data ? (
              <>
                <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2 text-xs text-slate-500">
                  <span>
                    {data.data_delay_note ??
                      (data.is_intraday
                        ? "İntraday veriler gecikmeli olabilir; canlı fiyat değildir."
                        : "Veriler gün sonu (EOD) olabilir; canlı fiyat değildir.")}
                  </span>
                  <span>Analiz ve AI raporu yalnızca tamamlanmış barları kullanır.</span>
                  <a
                    href="https://www.tradingview.com/"
                    target="_blank"
                    rel="noreferrer"
                    className="underline decoration-slate-300 underline-offset-2 hover:text-slate-700"
                  >
                    TradingView Lightweight Charts™
                  </a>
                </div>

                <div className="mt-3 grid gap-3 text-xs sm:grid-cols-2">
                  <ZoneList
                    title="Destek bölgeleri"
                    zones={data.support_resistance.supports}
                    tone="text-emerald-700"
                  />
                  <ZoneList
                    title="Direnç bölgeleri"
                    zones={data.support_resistance.resistances}
                    tone="text-red-700"
                  />
                </div>
              </>
            ) : null}
          </div>

          <AIReportPanel
            key={activeInstrument.id}
            instrumentId={effectiveInstrumentId}
            instrumentLabel={`${activeInstrument.symbol} · ${activeInstrument.name}`}
            timeframe={activeTimeframe}
          />
        </>
      ) : null}
    </section>
  );
}

function ZoneList({
  title,
  zones,
  tone,
}: {
  title: string;
  zones: {
    level: number;
    zone_low: number;
    zone_high: number;
    touches: number;
    last_touch_date: string;
  }[];
  tone: string;
}) {
  return (
    <div>
      <p className="font-medium text-slate-700">{title}</p>
      {zones.length === 0 ? (
        <p className="text-slate-500">Bu tarafta bölge tespit edilmedi.</p>
      ) : (
        <ul className="mt-1 space-y-0.5">
          {zones.map((zone) => (
            <li key={`${zone.level}-${zone.last_touch_date}`} className={tone}>
              {formatNumber(zone.level)} ({formatNumber(zone.zone_low)} –{" "}
              {formatNumber(zone.zone_high)}) · {zone.touches} temas · son{" "}
              {formatIsoDate(zone.last_touch_date)}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
