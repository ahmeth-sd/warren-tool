interface ChartStatusProps {
  variant: "loading" | "error" | "empty" | "insufficient";
  title: string;
  message?: string;
  onRetry?: () => void;
}

const VARIANT_STYLES = {
  loading: "border-slate-200 bg-white text-slate-600",
  error: "border-red-200 bg-red-50 text-red-800",
  empty: "border-amber-200 bg-amber-50 text-amber-900",
  insufficient: "border-amber-200 bg-amber-50 text-amber-900",
} as const;

/** Turkish loading / error / empty / insufficient-data presentation block. */
export function ChartStatus({ variant, title, message, onRetry }: ChartStatusProps) {
  const isError = variant === "error";
  return (
    <div
      role={isError ? "alert" : "status"}
      className={`rounded-lg border px-4 py-3 text-sm ${VARIANT_STYLES[variant]}`}
    >
      <p className="font-medium">{title}</p>
      {message ? <p className="mt-1 leading-relaxed">{message}</p> : null}
      {onRetry ? (
        <button
          type="button"
          className="mt-3 rounded-md border border-current px-3 py-1.5 text-xs font-medium"
          onClick={onRetry}
        >
          Tekrar dene
        </button>
      ) : null}
    </div>
  );
}
