import { useRef } from "react";
import type { ChartData } from "../../api/chart";
import { usePriceChart, type ChartVisibility } from "./usePriceChart";

interface PriceChartProps {
  data: ChartData | null;
  visibility: ChartVisibility;
}

/** Lightweight Charts container; the chart instance lives in the hook. */
export function PriceChart({ data, visibility }: PriceChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  usePriceChart(containerRef, data, visibility);

  return (
    <div
      ref={containerRef}
      data-testid="price-chart"
      className="h-[420px] w-full sm:h-[520px]"
      aria-label="Fiyat grafiği"
      role="img"
    />
  );
}
