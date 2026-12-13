interface BackendStatusBadgeProps {
  isLoading: boolean;
  isError: boolean;
  isConnected: boolean;
  isReady: boolean;
}

export function BackendStatusBadge({
  isLoading,
  isError,
  isConnected,
  isReady,
}: BackendStatusBadgeProps) {
  if (isLoading) {
    return (
      <span
        data-testid="backend-status-badge"
        className="inline-flex items-center gap-2 rounded-full border border-slate-200 bg-slate-100 px-3 py-1 text-xs font-medium text-slate-700"
      >
        <span className="h-2 w-2 animate-pulse rounded-full bg-amber-500" />
        Kontrol ediliyor...
      </span>
    );
  }

  if (isError || !isConnected) {
    return (
      <span
        data-testid="backend-status-badge"
        className="inline-flex items-center gap-2 rounded-full border border-rose-200 bg-rose-50 px-3 py-1 text-xs font-medium text-rose-700"
      >
        <span className="h-2 w-2 rounded-full bg-rose-500" />
        Bağlantı Hatası
      </span>
    );
  }

  if (!isReady) {
    return (
      <span
        data-testid="backend-status-badge"
        className="inline-flex items-center gap-2 rounded-full border border-amber-200 bg-amber-50 px-3 py-1 text-xs font-medium text-amber-800"
      >
        <span className="h-2 w-2 rounded-full bg-amber-500" />
        Kısmi Bağlantı
      </span>
    );
  }

  return (
    <span
      data-testid="backend-status-badge"
      className="inline-flex items-center gap-2 rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-700"
    >
      <span className="h-2 w-2 rounded-full bg-emerald-500" />
      Backend Bağlı
    </span>
  );
}
