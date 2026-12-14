import type { InstrumentSummary } from "../../api/instruments";

interface InstrumentSelectProps {
  instruments: InstrumentSummary[];
  value: number | null;
  disabled?: boolean;
  onChange: (instrumentId: number | null) => void;
}

/** Instrument picker showing symbol, exchange and currency together. */
export function InstrumentSelect({
  instruments,
  value,
  disabled,
  onChange,
}: InstrumentSelectProps) {
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor="instrument-select" className="text-xs font-medium text-slate-600">
        Enstrüman
      </label>
      <select
        id="instrument-select"
        className="min-w-64 rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 shadow-sm focus:border-slate-500 focus:outline-none focus:ring-2 focus:ring-slate-300 disabled:bg-slate-100"
        value={value == null ? "" : String(value)}
        disabled={disabled}
        onChange={(event) => {
          const raw = event.target.value;
          onChange(raw ? Number(raw) : null);
        }}
      >
        <option value="">Enstrüman seçin</option>
        {instruments.map((instrument) => (
          <option key={instrument.id} value={String(instrument.id)}>
            {instrument.symbol} · {instrument.exchange} · {instrument.currency}
            {instrument.is_active ? "" : " (pasif)"}
          </option>
        ))}
      </select>
    </div>
  );
}
