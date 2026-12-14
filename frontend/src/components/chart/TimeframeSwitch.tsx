import type { ChartTimeframe } from "../../api/chart";

interface TimeframeSwitchProps {
  value: ChartTimeframe;
  onChange: (timeframe: ChartTimeframe) => void;
}

const TIMEFRAMES: { value: ChartTimeframe; label: string }[] = [
  { value: "1d", label: "Günlük" },
  { value: "1wk", label: "Haftalık" },
];

export function TimeframeSwitch({ value, onChange }: TimeframeSwitchProps) {
  return (
    <div className="flex flex-col gap-1">
      <span className="text-xs font-medium text-slate-600">Zaman dilimi</span>
      <div
        className="inline-flex overflow-hidden rounded-md border border-slate-300"
        role="group"
        aria-label="Zaman dilimi"
      >
        {TIMEFRAMES.map((timeframe) => {
          const isActive = timeframe.value === value;
          return (
            <button
              key={timeframe.value}
              type="button"
              aria-pressed={isActive}
              className={
                isActive
                  ? "bg-slate-900 px-4 py-2 text-sm font-medium text-white"
                  : "bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
              }
              onClick={() => {
                onChange(timeframe.value);
              }}
            >
              {timeframe.label}
            </button>
          );
        })}
      </div>
    </div>
  );
}
