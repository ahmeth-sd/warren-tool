import { useBackendHealth } from "./api/health";
import { BackendStatusBadge } from "./components/BackendStatusBadge";
import { BackendStatusCard } from "./components/BackendStatusCard";
import { ChartWorkspace } from "./components/chart/ChartWorkspace";

export function App() {
  const healthQuery = useBackendHealth();
  const isConnected = healthQuery.data?.liveness.status === "ok";
  const isReady = healthQuery.data?.readiness?.status === "ready";

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-4 py-4 sm:px-6 lg:px-8">
          <div>
            <h1 className="text-xl font-bold tracking-tight text-slate-900">MarketScope AI</h1>
            <p className="text-xs text-slate-500">
              Yerel Yatırım Araştırma ve Teknik Analiz Çalışma Alanı
            </p>
          </div>
          <BackendStatusBadge
            isLoading={healthQuery.isLoading}
            isError={healthQuery.isError}
            isConnected={isConnected}
            isReady={isReady}
          />
        </div>
      </header>

      <main className="mx-auto max-w-6xl space-y-6 px-4 py-8 sm:px-6 lg:px-8">
        <ChartWorkspace />

        <details className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
          <summary className="cursor-pointer text-sm font-medium text-slate-700">
            Backend ve veritabanı durumu
          </summary>
          <div className="mt-4">
            <BackendStatusCard
              data={healthQuery.data}
              isLoading={healthQuery.isLoading}
              isFetching={healthQuery.isFetching}
              isError={healthQuery.isError}
              errorMessage={
                healthQuery.error instanceof Error ? healthQuery.error.message : undefined
              }
              onRetry={() => {
                void healthQuery.refetch();
              }}
            />
          </div>
        </details>
      </main>
    </div>
  );
}

export default App;
