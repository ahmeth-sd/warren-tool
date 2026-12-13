import type { BackendHealthStatus } from "../api/health";

interface BackendStatusCardProps {
  data?: BackendHealthStatus;
  isLoading: boolean;
  isFetching: boolean;
  isError: boolean;
  errorMessage?: string;
  onRetry: () => void;
}

export function BackendStatusCard({
  data,
  isLoading,
  isFetching,
  isError,
  errorMessage,
  onRetry,
}: BackendStatusCardProps) {
  const readiness = data?.readiness;
  const dbReady = readiness?.status === "ready" && readiness.database?.connected === true;

  return (
    <section
      aria-labelledby="backend-status-heading"
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-4">
        <div>
          <h2 id="backend-status-heading" className="text-base font-semibold text-slate-900">
            Sistem ve Backend Bağlantısı
          </h2>
          <p className="mt-1 text-sm text-slate-500">
            Yerel FastAPI servisi ve SQLite veritabanı durumu
          </p>
        </div>
        <button
          type="button"
          onClick={onRetry}
          disabled={isFetching}
          className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {isFetching ? "Yenileniyor..." : "Yeniden Kontrol Et"}
        </button>
      </div>

      <div className="mt-4">
        {isLoading ? (
          <div
            role="status"
            className="flex items-center gap-3 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm text-slate-700"
          >
            <span className="h-3 w-3 animate-pulse rounded-full bg-amber-500" />
            <span>Backend bağlantısı kontrol ediliyor...</span>
          </div>
        ) : isError || !data ? (
          <div
            role="alert"
            className="rounded-lg border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800"
          >
            <p className="font-semibold">Backend sunucusuna ulaşılamadı</p>
            <p className="mt-1 text-rose-700">
              {errorMessage ?? "FastAPI servisinin 127.0.0.1:8000 üzerinde çalıştığını doğrulayın."}
            </p>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="rounded-lg border border-slate-100 bg-slate-50 p-3">
                <p className="text-xs font-medium tracking-wide text-slate-500 uppercase">
                  Servis / Liveness
                </p>
                <p className="mt-1 font-mono text-sm font-semibold text-slate-900">
                  {data.liveness.service} ({data.liveness.status})
                </p>
              </div>
              <div className="rounded-lg border border-slate-100 bg-slate-50 p-3">
                <p className="text-xs font-medium tracking-wide text-slate-500 uppercase">
                  Çalışma Ortamı
                </p>
                <p className="mt-1 font-mono text-sm font-semibold text-slate-900">
                  {data.liveness.environment}
                </p>
              </div>
              <div className="rounded-lg border border-slate-100 bg-slate-50 p-3">
                <p className="text-xs font-medium tracking-wide text-slate-500 uppercase">
                  SQLite Readiness
                </p>
                <p
                  className={`mt-1 font-mono text-sm font-semibold ${
                    dbReady ? "text-emerald-700" : "text-amber-700"
                  }`}
                >
                  {dbReady && readiness?.database
                    ? `ready (${readiness.database.journal_mode}, FK: ${
                        readiness.database.foreign_keys ? "Aktif" : "Pasif"
                      })`
                    : (readiness?.detail ?? "not_ready")}
                </p>
              </div>
              <div className="rounded-lg border border-slate-100 bg-slate-50 p-3">
                <p className="text-xs font-medium tracking-wide text-slate-500 uppercase">
                  API Temel Adresi
                </p>
                <p className="mt-1 truncate font-mono text-sm font-semibold text-slate-900">
                  {data.apiBaseUrl}
                </p>
              </div>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
