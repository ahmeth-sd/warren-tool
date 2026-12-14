import type { ChartVisibility } from "./usePriceChart";
import {
  OVERLAY_TOGGLES,
  PANE_TOGGLES,
  type VisibilityKey,
} from "./indicatorDefinitions";

interface IndicatorTogglesProps {
  visibility: ChartVisibility;
  onToggle: (key: VisibilityKey) => void;
}

function ToggleGroup({
  title,
  items,
  visibility,
  onToggle,
}: {
  title: string;
  items: { key: VisibilityKey; label: string }[];
  visibility: ChartVisibility;
  onToggle: (key: VisibilityKey) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="text-xs font-medium text-slate-600">{title}</span>
      {items.map((item) => {
        const isActive = visibility[item.key];
        return (
          <button
            key={item.key}
            type="button"
            aria-pressed={isActive}
            className={
              isActive
                ? "rounded-full border border-slate-900 bg-slate-900 px-3 py-1 text-xs font-medium text-white"
                : "rounded-full border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-600 hover:bg-slate-100"
            }
            onClick={() => {
              onToggle(item.key);
            }}
          >
            {item.label}
          </button>
        );
      })}
    </div>
  );
}

export function IndicatorToggles({ visibility, onToggle }: IndicatorTogglesProps) {
  return (
    <div className="space-y-3">
      <ToggleGroup
        title="Fiyat paneli"
        items={OVERLAY_TOGGLES}
        visibility={visibility}
        onToggle={onToggle}
      />
      <ToggleGroup
        title="Alt paneller"
        items={PANE_TOGGLES}
        visibility={visibility}
        onToggle={onToggle}
      />
    </div>
  );
}
