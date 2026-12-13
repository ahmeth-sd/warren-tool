import { useBackendHealth } from "./api/health";
import { BackendStatusBadge } from "./components/BackendStatusBadge";
import { BackendStatusCard } from "./components/BackendStatusCard";

export function App() {
  const healthQuery = useBackendHealth();
  const isConnected = healthQuery.data?.liveness.status === "ok";
  const isReady = healthQuery.data?.readiness?.status === "ready";

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-4 px-4 py-4 sm:px-6 lg:px-8">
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

      <main className="mx-auto max-w-5xl space-y-6 px-4 py-8 sm:px-6 lg:px-8">
        <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-semibold text-slate-900">Temel Altyapı Hazır</h2>
            <span className="rounded-md bg-slate-100 px-2.5 py-1 font-mono text-xs font-medium text-slate-700">
              Aşama: M0.2 Foundation
            </span>
          </div>
          <p className="mt-2 text-sm leading-relaxed text-slate-600">
            MarketScope AI, küresel hisse senetleri ve ETF&apos;ler için local-first tarihsel piyasa
            verisi, deterministik teknik analiz ve Gemini destekli Türkçe araştırma raporları sunmak
            üzere hazırlanmaktadır. Sonraki aşamalarda piyasa verisi senkronizasyonu, grafikler ve
            analiz modülleri eklenecektir.
          </p>
        </section>

        <BackendStatusCard
          data={healthQuery.data}
          isLoading={healthQuery.isLoading}
          isFetching={healthQuery.isFetching}
          isError={healthQuery.isError}
          errorMessage={healthQuery.error instanceof Error ? healthQuery.error.message : undefined}
          onRetry={() => {
            void healthQuery.refetch();
          }}
        />
      </main>
    </div>
  );
}

export default App;
