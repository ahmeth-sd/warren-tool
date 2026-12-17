import { useEffect, useRef, type RefObject } from "react";
import {
  CandlestickSeries,
  HistogramSeries,
  LineSeries,
  LineStyle,
  createChart,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
} from "lightweight-charts";
import type { ChartData } from "../../api/chart";
import { CHART_COLORS, ZONE_LINE_STYLE, buildChartOptions } from "./chartOptions";
import { buildChartTimeOptions } from "./timeFormat";
import {
  buildZoneLines,
  toCandles,
  toLinePoints,
  toMacdHistogramPoints,
  toVolumePoints,
} from "./seriesAdapters";

export interface ChartVisibility {
  sma20: boolean;
  sma50: boolean;
  sma200: boolean;
  ema12: boolean;
  ema26: boolean;
  ema50: boolean;
  bollinger: boolean;
  supportResistance: boolean;
  rsi: boolean;
  macd: boolean;
}

export const DEFAULT_CHART_VISIBILITY: ChartVisibility = {
  sma20: true,
  sma50: true,
  sma200: false,
  ema12: false,
  ema26: false,
  ema50: false,
  bollinger: false,
  supportResistance: true,
  rsi: true,
  macd: true,
};

interface SeriesRefs {
  candle: ISeriesApi<"Candlestick">;
  volume: ISeriesApi<"Histogram">;
  sma20: ISeriesApi<"Line">;
  sma50: ISeriesApi<"Line">;
  sma200: ISeriesApi<"Line">;
  ema12: ISeriesApi<"Line">;
  ema26: ISeriesApi<"Line">;
  ema50: ISeriesApi<"Line">;
  bollingerUpper: ISeriesApi<"Line">;
  bollingerBasis: ISeriesApi<"Line">;
  bollingerLower: ISeriesApi<"Line">;
  rsi: ISeriesApi<"Line">;
  macdLine: ISeriesApi<"Line">;
  macdSignal: ISeriesApi<"Line">;
  macdHistogram: ISeriesApi<"Histogram">;
  priceLines: IPriceLine[];
}

const overlayLineOptions = {
  lineWidth: 2 as const,
  priceLineVisible: false,
  lastValueVisible: false,
  crosshairMarkerVisible: false,
};

/**
 * Own the single Lightweight Charts instance for the workspace.
 *
 * The chart and all series are created once per mount (v5 ``addSeries`` with
 * an explicit pane index).  Data updates call ``setData`` on the existing
 * series, visibility toggles use ``applyOptions``/``setVisible``, and the
 * chart is removed on unmount (including React StrictMode's double mount).
 */
export function usePriceChart(
  containerRef: RefObject<HTMLDivElement | null>,
  data: ChartData | null,
  visibility: ChartVisibility,
): void {
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<SeriesRefs | null>(null);
  const visibilityRef = useRef(visibility);

  useEffect(() => {
    visibilityRef.current = visibility;
  }, [visibility]);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) {
      return;
    }

    const chart = createChart(container, buildChartOptions());

    const candle = chart.addSeries(
      CandlestickSeries,
      {
        upColor: CHART_COLORS.candleUp,
        downColor: CHART_COLORS.candleDown,
        borderVisible: false,
        wickUpColor: CHART_COLORS.candleUp,
        wickDownColor: CHART_COLORS.candleDown,
        priceFormat: { type: "price", precision: 2, minMove: 0.01 },
      },
      0,
    );

    const volume = chart.addSeries(
      HistogramSeries,
      {
        priceFormat: { type: "volume" },
        priceLineVisible: false,
        lastValueVisible: false,
      },
      1,
    );

    const sma20 = chart.addSeries(
      LineSeries,
      { ...overlayLineOptions, color: CHART_COLORS.sma20 },
      0,
    );
    const sma50 = chart.addSeries(
      LineSeries,
      { ...overlayLineOptions, color: CHART_COLORS.sma50 },
      0,
    );
    const sma200 = chart.addSeries(
      LineSeries,
      { ...overlayLineOptions, color: CHART_COLORS.sma200 },
      0,
    );
    const ema12 = chart.addSeries(
      LineSeries,
      { ...overlayLineOptions, color: CHART_COLORS.ema12 },
      0,
    );
    const ema26 = chart.addSeries(
      LineSeries,
      { ...overlayLineOptions, color: CHART_COLORS.ema26 },
      0,
    );
    const ema50 = chart.addSeries(
      LineSeries,
      { ...overlayLineOptions, color: CHART_COLORS.ema50 },
      0,
    );
    const bollingerUpper = chart.addSeries(
      LineSeries,
      {
        ...overlayLineOptions,
        color: CHART_COLORS.bollinger,
        lineWidth: 1 as const,
        lineStyle: LineStyle.Dashed,
      },
      0,
    );
    const bollingerBasis = chart.addSeries(
      LineSeries,
      {
        ...overlayLineOptions,
        color: CHART_COLORS.bollinger,
        lineWidth: 1 as const,
      },
      0,
    );
    const bollingerLower = chart.addSeries(
      LineSeries,
      {
        ...overlayLineOptions,
        color: CHART_COLORS.bollinger,
        lineWidth: 1 as const,
        lineStyle: LineStyle.Dashed,
      },
      0,
    );

    const rsi = chart.addSeries(
      LineSeries,
      {
        ...overlayLineOptions,
        color: CHART_COLORS.rsi,
        autoscaleInfoProvider: () => ({
          priceRange: { minValue: 0, maxValue: 100 },
        }),
      },
      2,
    );
    rsi.createPriceLine({
      price: 30,
      color: CHART_COLORS.reference,
      lineWidth: 1,
      lineStyle: LineStyle.Dotted,
      axisLabelVisible: false,
      title: "30",
    });
    rsi.createPriceLine({
      price: 70,
      color: CHART_COLORS.reference,
      lineWidth: 1,
      lineStyle: LineStyle.Dotted,
      axisLabelVisible: false,
      title: "70",
    });

    const macdLine = chart.addSeries(
      LineSeries,
      { ...overlayLineOptions, color: CHART_COLORS.macdLine },
      3,
    );
    const macdSignal = chart.addSeries(
      LineSeries,
      { ...overlayLineOptions, color: CHART_COLORS.macdSignal },
      3,
    );
    const macdHistogram = chart.addSeries(
      HistogramSeries,
      { priceLineVisible: false, lastValueVisible: false },
      3,
    );
    macdLine.createPriceLine({
      price: 0,
      color: CHART_COLORS.reference,
      lineWidth: 1,
      lineStyle: LineStyle.Dotted,
      axisLabelVisible: false,
      title: "0",
    });

    const panes = chart.panes();
    panes[0]?.setStretchFactor(3);
    panes[1]?.setStretchFactor(1);
    panes[2]?.setStretchFactor(1);
    panes[3]?.setStretchFactor(1);

    chartRef.current = chart;
    seriesRef.current = {
      candle,
      volume,
      sma20,
      sma50,
      sma200,
      ema12,
      ema26,
      ema50,
      bollingerUpper,
      bollingerBasis,
      bollingerLower,
      rsi,
      macdLine,
      macdSignal,
      macdHistogram,
      priceLines: [],
    };

    return () => {
      seriesRef.current = null;
      chartRef.current = null;
      chart.remove();
    };
  }, [containerRef]);

  useEffect(() => {
    const series = seriesRef.current;
    const chart = chartRef.current;
    if (!series || !chart) {
      return;
    }

    const bars = data?.bars ?? [];
    const isIntraday = data?.is_intraday === true;
    chart.applyOptions(buildChartTimeOptions(isIntraday, data?.timezone));
    series.candle.setData(toCandles(bars, isIntraday));
    series.volume.setData(toVolumePoints(bars, isIntraday));
    series.sma20.setData(toLinePoints(bars, data?.series.sma_20, isIntraday));
    series.sma50.setData(toLinePoints(bars, data?.series.sma_50, isIntraday));
    series.sma200.setData(toLinePoints(bars, data?.series.sma_200, isIntraday));
    series.ema12.setData(toLinePoints(bars, data?.series.ema_12, isIntraday));
    series.ema26.setData(toLinePoints(bars, data?.series.ema_26, isIntraday));
    series.ema50.setData(toLinePoints(bars, data?.series.ema_50, isIntraday));
    series.bollingerUpper.setData(toLinePoints(bars, data?.series.bollinger_upper, isIntraday));
    series.bollingerBasis.setData(toLinePoints(bars, data?.series.bollinger_basis, isIntraday));
    series.bollingerLower.setData(toLinePoints(bars, data?.series.bollinger_lower, isIntraday));
    series.rsi.setData(toLinePoints(bars, data?.series.rsi_14, isIntraday));
    series.macdLine.setData(toLinePoints(bars, data?.series.macd_line, isIntraday));
    series.macdSignal.setData(toLinePoints(bars, data?.series.macd_signal, isIntraday));
    series.macdHistogram.setData(
      toMacdHistogramPoints(bars, data?.series.macd_histogram, isIntraday),
    );

    for (const priceLine of series.priceLines) {
      series.candle.removePriceLine(priceLine);
    }
    series.priceLines = [];

    if (data) {
      const zonesVisible = visibilityRef.current.supportResistance;
      for (const spec of buildZoneLines(data)) {
        series.priceLines.push(
          series.candle.createPriceLine({
            price: spec.price,
            color: spec.color,
            lineWidth: 1,
            lineStyle: ZONE_LINE_STYLE[spec.lineStyle],
            axisLabelVisible: zonesVisible && spec.showAxisLabel,
            lineVisible: zonesVisible,
            title: spec.title,
          }),
        );
      }
      chart.timeScale().fitContent();
    }
  }, [data]);

  useEffect(() => {
    const series = seriesRef.current;
    const chart = chartRef.current;
    if (!series || !chart) {
      return;
    }

    series.sma20.applyOptions({ visible: visibility.sma20 });
    series.sma50.applyOptions({ visible: visibility.sma50 });
    series.sma200.applyOptions({ visible: visibility.sma200 });
    series.ema12.applyOptions({ visible: visibility.ema12 });
    series.ema26.applyOptions({ visible: visibility.ema26 });
    series.ema50.applyOptions({ visible: visibility.ema50 });
    series.bollingerUpper.applyOptions({ visible: visibility.bollinger });
    series.bollingerBasis.applyOptions({ visible: visibility.bollinger });
    series.bollingerLower.applyOptions({ visible: visibility.bollinger });

    for (const priceLine of series.priceLines) {
      priceLine.applyOptions({
        lineVisible: visibility.supportResistance,
        axisLabelVisible: visibility.supportResistance,
      });
    }

    const panes = chart.panes();
    panes[2]?.setVisible(visibility.rsi);
    panes[3]?.setVisible(visibility.macd);
  }, [visibility]);
}
