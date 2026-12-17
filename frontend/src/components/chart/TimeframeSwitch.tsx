import type { ChartTimeframe, InstrumentTimeframe } from "../../api/chart";

interface TimeframeSwitchProps {
  value: ChartTimeframe;
  options: Pick<InstrumentTimeframe, "timeframe" | "label">[];
  disabled?: boolean;
  onChange: (timeframe: ChartTimeframe) => void;
}

export function TimeframeSwitch({
  value,
  options,
  disabled = false,
  onChange,
}: TimeframeSwitchProps) {
  return (
    <div className="flex flex-col gap-1">
      <span className="text-xs font-medium text-slate-600">Zaman dilimi</span>
      <div
        className="inline-flex flex-wrap overflow-hidden rounded-md border border-slate-300"
        role="group"
        aria-label="Zaman dilimi"
      >
        {options.map((timeframe) => {
          const isActive = timeframe.timeframe === value;
          return (
            <button
              key={timeframe.timeframe}
              type="button"
              disabled={disabled}
              aria-pressed={isActive}
              className={
                isActive
                  ? "bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-60"
                  : "bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-60"
              }
              onClick={() => {
                onChange(timeframe.timeframe);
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
