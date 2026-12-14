import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";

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

describe("MarketScope AI App", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("renders the chart workspace heading and loading state while requests are pending", () => {
    const pendingFetch = vi.fn(() => new Promise<Response>(() => {}));
    vi.stubGlobal("fetch", pendingFetch);

    renderAppWithQueryClient();

    expect(screen.getByRole("heading", { name: "MarketScope AI" })).toBeInTheDocument();
    expect(screen.getByText("Enstrümanlar yükleniyor...")).toBeInTheDocument();
    expect(screen.getByTestId("backend-status-badge")).toHaveTextContent("Kontrol ediliyor...");
  });

  it("displays backend liveness and the empty instrument state on success", async () => {
    const fetchMock = vi.fn().mockImplementation(async (input: RequestInfo | URL) => {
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
      if (url.endsWith("/instruments")) {
        return jsonResponse([]);
      }
      return jsonResponse({}, 404);
    });

    vi.stubGlobal("fetch", fetchMock);

    renderAppWithQueryClient();

    await waitFor(() => {
      expect(screen.getByTestId("backend-status-badge")).toHaveTextContent("Backend Bağlı");
    });

    expect(await screen.findByText("Henüz enstrüman yok")).toBeInTheDocument();
    expect(screen.getByText("marketscope-backend (ok)")).toBeInTheDocument();
    expect(screen.getByText("ready (wal, FK: Aktif)")).toBeInTheDocument();
  });

  it("displays a Turkish error state when health API fails", async () => {
    const fetchMock = vi.fn().mockRejectedValue(new Error("connect ECONNREFUSED"));
    vi.stubGlobal("fetch", fetchMock);

    renderAppWithQueryClient();

    await waitFor(() => {
      expect(screen.getByTestId("backend-status-badge")).toHaveTextContent("Bağlantı Hatası");
    });

    expect(screen.getByText("Backend sunucusuna ulaşılamadı")).toBeInTheDocument();
    expect(screen.getByText("Enstrüman listesi alınamadı")).toBeInTheDocument();
  });
});
