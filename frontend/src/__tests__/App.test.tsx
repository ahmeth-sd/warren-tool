import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";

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

describe("MarketScope AI App", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("renders main heading and loading state while health request is pending", () => {
    const pendingFetch = vi.fn(() => new Promise<Response>(() => {}));
    vi.stubGlobal("fetch", pendingFetch);

    renderAppWithQueryClient();

    expect(screen.getByRole("heading", { name: "MarketScope AI" })).toBeInTheDocument();
    expect(screen.getByText("Temel Altyapı Hazır")).toBeInTheDocument();
    expect(screen.getByText("Backend bağlantısı kontrol ediliyor...")).toBeInTheDocument();
    expect(screen.getByTestId("backend-status-badge")).toHaveTextContent("Kontrol ediliyor...");
  });

  it("displays backend liveness and SQLite readiness when health API succeeds", async () => {
    const fetchMock = vi.fn().mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/health")) {
        return new Response(
          JSON.stringify({
            status: "ok",
            service: "marketscope-backend",
            environment: "development",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      return new Response(
        JSON.stringify({
          status: "ready",
          database: {
            connected: true,
            journal_mode: "wal",
            foreign_keys: true,
          },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });

    vi.stubGlobal("fetch", fetchMock);

    renderAppWithQueryClient();

    await waitFor(() => {
      expect(screen.getByTestId("backend-status-badge")).toHaveTextContent("Backend Bağlı");
    });

    expect(screen.getByText("marketscope-backend (ok)")).toBeInTheDocument();
    expect(screen.getByText("development")).toBeInTheDocument();
    expect(screen.getByText("ready (wal, FK: Aktif)")).toBeInTheDocument();
  });

  it("displays Turkish error state when health API fails", async () => {
    const fetchMock = vi.fn().mockRejectedValue(new Error("connect ECONNREFUSED"));
    vi.stubGlobal("fetch", fetchMock);

    renderAppWithQueryClient();

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });

    expect(screen.getByTestId("backend-status-badge")).toHaveTextContent("Bağlantı Hatası");
    expect(screen.getByText("Backend sunucusuna ulaşılamadı")).toBeInTheDocument();
  });
});
