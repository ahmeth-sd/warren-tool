import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { makeDashboard } from "../test/dashboardFixtures";
import { makeOverview } from "../test/portfolioFixtures";

vi.mock("lightweight-charts", () => ({
  createChart: vi.fn(),
  CandlestickSeries: "candlestick",
  HistogramSeries: "histogram",
  LineSeries: "line",
  LineStyle: { Solid: 0, Dotted: 1, Dashed: 2 },
  ColorType: { Solid: "solid" },
  CrosshairMode: { Normal: 0 },
}));

function renderAppWithQueryClient() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
      },
    },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>,
  );
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function healthFetchMock() {
  return async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.endsWith("/health/ready")) {
      return jsonResponse({
        status: "ready",
        database: {
          connected: true,
          journal_mode: "wal",
          foreign_keys: true,
        },
      });
    }
    if (url.endsWith("/health")) {
      return jsonResponse({
        status: "ok",
        service: "marketscope-backend",
        environment: "development",
      });
    }
    return jsonResponse({}, 404);
  };
}

describe("MarketScope AI App", () => {
  beforeEach(() => {
    window.history.replaceState({}, "", "/");
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("renders the dashboard heading and loading state while requests are pending", () => {
    const pendingFetch = vi.fn(() => new Promise<Response>(() => {}));
    vi.stubGlobal("fetch", pendingFetch);

    renderAppWithQueryClient();

    expect(screen.getByRole("heading", { name: "MarketScope AI" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Yatırımcı Paneli" })).toBeInTheDocument();
    expect(screen.getByText("Panel yükleniyor...")).toBeInTheDocument();
    expect(screen.getByTestId("backend-status-badge")).toHaveTextContent("Kontrol ediliyor...");
  });

  it("displays backend liveness and the empty watchlist state on success", async () => {
    const fetchMock = vi.fn().mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/dashboard")) {
        return jsonResponse(
          makeDashboard({
            instruments: [],
            summary: {
              total_instruments: 0,
              daily_positive: 0,
              daily_neutral: 0,
              daily_negative: 0,
              daily_insufficient: 0,
              weekly_positive: 0,
              weekly_neutral: 0,
              weekly_negative: 0,
              weekly_insufficient: 0,
              data_issues_count: 0,
              stale_or_missing_count: 0,
              last_successful_sync: null,
              latest_ai_report: null,
            },
          }),
        );
      }
      return healthFetchMock()(input);
    });

    vi.stubGlobal("fetch", fetchMock);

    renderAppWithQueryClient();

    await waitFor(() => {
      expect(screen.getByTestId("backend-status-badge")).toHaveTextContent("Backend Bağlı");
    });

    expect(await screen.findByText("İzleme listeniz boş")).toBeInTheDocument();
    expect(screen.getByText("Henüz AI raporu yok")).toBeInTheDocument();
    expect(screen.getByText("marketscope-backend (ok)")).toBeInTheDocument();
    expect(screen.getByText("ready (wal, FK: Aktif)")).toBeInTheDocument();
  });

  it("displays a Turkish error state when the dashboard API fails", async () => {
    const fetchMock = vi.fn().mockRejectedValue(new Error("connect ECONNREFUSED"));
    vi.stubGlobal("fetch", fetchMock);

    renderAppWithQueryClient();

    await waitFor(() => {
      expect(screen.getByTestId("backend-status-badge")).toHaveTextContent("Bağlantı Hatası");
    });

    expect(screen.getByText("Backend sunucusuna ulaşılamadı")).toBeInTheDocument();
    expect(screen.getByText("Panel verileri alınamadı")).toBeInTheDocument();
  });

  it("navigates from a dashboard row to the instrument detail route and back", async () => {
    const fetchMock = vi.fn().mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/dashboard")) {
        return jsonResponse(makeDashboard());
      }
      if (url.endsWith("/instruments")) {
        return jsonResponse([
          {
            id: 1,
            symbol: "AAPL",
            exchange: "NASDAQ",
            currency: "USD",
            asset_type: "equity",
            name: "Apple Inc.",
            timezone: "America/New_York",
            is_active: true,
            provider_mappings: [],
          },
        ]);
      }
      if (url.includes("/instruments/1/timeframes")) {
        return jsonResponse([]);
      }
      return healthFetchMock()(input);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderAppWithQueryClient();

    const symbolLink = await screen.findByRole("link", { name: "AAPL" });
    fireEvent.click(symbolLink);

    await waitFor(() => {
      expect(window.location.pathname).toBe("/instrument/1");
    });
    expect(screen.getByRole("button", { name: "← Panele dön" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "← Panele dön" }));
    await waitFor(() => {
      expect(window.location.pathname).toBe("/");
    });
    expect(await screen.findByRole("heading", { name: "Yatırımcı Paneli" })).toBeInTheDocument();
  });

  it("navigates to the separate portfolio page from the header navigation", async () => {
    const fetchMock = vi.fn().mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/dashboard")) {
        return jsonResponse(makeDashboard());
      }
      if (url.startsWith("/api/portfolio?")) {
        return jsonResponse(makeOverview());
      }
      if (url.startsWith("/api/portfolio/transactions")) {
        return jsonResponse([]);
      }
      if (url.startsWith("/api/portfolio/manual-assets")) {
        return jsonResponse([]);
      }
      if (url.startsWith("/api/portfolio/fx-rates")) {
        return jsonResponse([]);
      }
      if (url.endsWith("/instruments")) {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/investor/profile")) {
        return jsonResponse(null);
      }
      if (url.endsWith("/api/investor/profile/revisions")) {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/investor/decisions")) {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/investor/prompts")) {
        return jsonResponse(null);
      }
      if (url.endsWith("/api/investor/preferences")) {
        return jsonResponse({ contextual_prompts_enabled: true });
      }
      if (url.endsWith("/api/portfolio/manual-assets")) {
        return jsonResponse([]);
      }
      return healthFetchMock()(input);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderAppWithQueryClient();
    await screen.findByRole("heading", { name: "Yatırımcı Paneli" });

    fireEvent.click(screen.getByRole("button", { name: "Portföy" }));
    await waitFor(() => {
      expect(window.location.pathname).toBe("/portfolio");
    });
    expect(await screen.findByRole("heading", { name: "Portföy Yönetimi" })).toBeInTheDocument();
    expect(await screen.findByTestId("position-row-AAPL")).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: "Yatırımcı profili ve karar günlüğü sayfasına git →" }),
    );
    await waitFor(() => {
      expect(window.location.pathname).toBe("/investor");
    });
    expect(
      await screen.findByRole("heading", { name: "Yatırımcı Hafızası" }),
    ).toBeInTheDocument();
    expect(await screen.findByTestId("profile-empty-state")).toBeInTheDocument();
  });

  it("navigates to the investor page from the header navigation", async () => {
    const fetchMock = vi.fn().mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/investor/profile")) {
        return jsonResponse(null);
      }
      if (url.endsWith("/api/investor/profile/revisions")) {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/investor/decisions")) {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/investor/prompts")) {
        return jsonResponse(null);
      }
      if (url.endsWith("/api/investor/preferences")) {
        return jsonResponse({ contextual_prompts_enabled: true });
      }
      if (url.endsWith("/instruments")) {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/portfolio/manual-assets")) {
        return jsonResponse([]);
      }
      return healthFetchMock()(input);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderAppWithQueryClient();
    await screen.findByRole("heading", { name: "Yatırımcı Paneli" });

    fireEvent.click(screen.getByRole("button", { name: "Yatırımcı" }));
    await waitFor(() => {
      expect(window.location.pathname).toBe("/investor");
    });
    expect(
      await screen.findByRole("heading", { name: "Yatırımcı Hafızası" }),
    ).toBeInTheDocument();
  });
});
