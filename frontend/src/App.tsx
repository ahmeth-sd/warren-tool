import { useCallback, useEffect, useState } from "react";
import { useBackendHealth } from "./api/health";
import { BackendStatusBadge } from "./components/BackendStatusBadge";
import { BackendStatusCard } from "./components/BackendStatusCard";
import { ChartWorkspace } from "./components/chart/ChartWorkspace";
import { Dashboard } from "./components/dashboard/Dashboard";
import { InvestorPage } from "./components/investor/InvestorPage";
import { PortfolioPage } from "./components/portfolio/PortfolioPage";

type Route =
  | { page: "dashboard" }
  | { page: "portfolio" }
  | { page: "investor" }
  | { page: "instrument"; instrumentId: number };

function parseRoute(pathname: string): Route {
  if (/^\/portfolio\/?$/.test(pathname)) {
    return { page: "portfolio" };
  }
  if (/^\/investor\/?$/.test(pathname)) {
    return { page: "investor" };
  }
  const match = /^\/instrument\/(\d+)\/?$/.exec(pathname);
  if (match?.[1]) {
    const instrumentId = Number(match[1]);
    if (Number.isInteger(instrumentId) && instrumentId > 0) {
      return { page: "instrument", instrumentId };
    }
  }
  return { page: "dashboard" };
}

function isSameRoute(left: Route, right: Route): boolean {
  if (left.page !== right.page) {
    return false;
  }
  return (
    left.page === "dashboard" ||
    left.page === "portfolio" ||
    left.page === "investor" ||
    (right.page === "instrument" && left.instrumentId === right.instrumentId)
  );
}

function useAppRoute() {
  const [route, setRoute] = useState<Route>(() => parseRoute(window.location.pathname));

  useEffect(() => {
    const handlePopState = () => {
      setRoute(parseRoute(window.location.pathname));
    };
    window.addEventListener("popstate", handlePopState);
    return () => {
      window.removeEventListener("popstate", handlePopState);
    };
  }, []);

  const navigate = useCallback((path: string) => {
    const nextRoute = parseRoute(path);
    window.history.pushState({}, "", path);
    setRoute((previous) => (isSameRoute(previous, nextRoute) ? previous : nextRoute));
  }, []);

  const replace = useCallback((path: string) => {
    const nextRoute = parseRoute(path);
    window.history.replaceState({}, "", path);
    setRoute((previous) => (isSameRoute(previous, nextRoute) ? previous : nextRoute));
  }, []);

  return { route, navigate, replace };
}

export function App() {
  const healthQuery = useBackendHealth();
  const { route, navigate, replace } = useAppRoute();
  const isConnected = healthQuery.data?.liveness.status === "ok";
  const isReady = healthQuery.data?.readiness?.status === "ready";

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-4 py-4 sm:px-6 lg:px-8">
          <div>
            <h1 className="text-xl font-bold tracking-tight text-slate-900">MarketScope AI</h1>
            <p className="text-xs text-slate-500">
              Yerel Yatırım Araştırma ve Teknik Analiz Çalışma Alanı
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <nav aria-label="Ana gezinme" className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => navigate("/")}
                aria-current={route.page === "dashboard" ? "page" : undefined}
                className={`rounded-md px-3 py-1.5 text-sm font-medium ${
                  route.page === "dashboard"
                    ? "bg-slate-900 text-white"
                    : "text-slate-600 hover:bg-slate-100"
                }`}
              >
                Panel
              </button>
              <button
                type="button"
                onClick={() => navigate("/portfolio")}
                aria-current={route.page === "portfolio" ? "page" : undefined}
                className={`rounded-md px-3 py-1.5 text-sm font-medium ${
                  route.page === "portfolio"
                    ? "bg-slate-900 text-white"
                    : "text-slate-600 hover:bg-slate-100"
                }`}
              >
                Portföy
              </button>
              <button
                type="button"
                onClick={() => navigate("/investor")}
                aria-current={route.page === "investor" ? "page" : undefined}
                className={`rounded-md px-3 py-1.5 text-sm font-medium ${
                  route.page === "investor"
                    ? "bg-slate-900 text-white"
                    : "text-slate-600 hover:bg-slate-100"
                }`}
              >
                Yatırımcı
              </button>
            </nav>
            <BackendStatusBadge
              isLoading={healthQuery.isLoading}
              isError={healthQuery.isError}
              isConnected={isConnected}
              isReady={isReady}
            />
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-6 px-4 py-8 sm:px-6 lg:px-8">
        {route.page === "dashboard" ? (
          <Dashboard
            onOpenInstrument={(instrumentId) => {
              navigate(`/instrument/${instrumentId}`);
            }}
          />
        ) : route.page === "portfolio" ? (
          <PortfolioPage onOpenInvestor={() => navigate("/investor")} />
        ) : route.page === "investor" ? (
          <InvestorPage />
        ) : (
          <ChartWorkspace
            key={route.instrumentId}
            initialInstrumentId={route.instrumentId}
            onBackToDashboard={() => {
              navigate("/");
            }}
            onInstrumentChange={(instrumentId) => {
              replace(`/instrument/${instrumentId}`);
            }}
          />
        )}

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
