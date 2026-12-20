import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { DashboardInstrument } from "../../../api/dashboard";
import {
  makeDashboard,
  makeInstrument,
  makeReportSummary,
  makeSnapshot,
} from "../../../test/dashboardFixtures";
import { Dashboard } from "../Dashboard";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function noContent(): Response {
  return new Response(null, { status: 204 });
}

function installFetch(
  handler: (url: string, init?: RequestInit) => Response | Promise<Response>,
) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
    handler(String(input), init),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderDashboard() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  const onOpenInstrument = vi.fn();
  render(
    <QueryClientProvider client={queryClient}>
      <Dashboard onOpenInstrument={onOpenInstrument} />
    </QueryClientProvider>,
  );
  return { onOpenInstrument };
}

function getCalls(fetchMock: ReturnType<typeof installFetch>) {
  return fetchMock.mock.calls.map(([input, init]) => ({
    url: String(input),
    method: (init?.method ?? "GET").toUpperCase(),
    body: init?.body,
  }));
}

function rowSymbols(): string[] {
  return screen
    .getAllByTestId(/^watchlist-row-/)
    .map((row) => row.getAttribute("data-testid")?.replace("watchlist-row-", "") ?? "");
}

const emptySummary = {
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
};

describe("Dashboard", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows a loading state while the dashboard request is pending", () => {
    installFetch(() => new Promise<Response>(() => {}));
    renderDashboard();

    expect(screen.getByRole("heading", { name: "Yatırımcı Paneli" })).toBeInTheDocument();
    expect(screen.getByText("Panel yükleniyor...")).toBeInTheDocument();
  });

  it("shows the empty watchlist state and makes no provider or AI calls", async () => {
    const fetchMock = installFetch(() =>
      jsonResponse(makeDashboard({ instruments: [], summary: emptySummary })),
    );
    renderDashboard();

    expect(await screen.findByText("İzleme listeniz boş")).toBeInTheDocument();
    expect(screen.getByText("Henüz AI raporu yok")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Tümünü Senkronize Et (1d + 1wk)" })).toBeDisabled();
    const calls = getCalls(fetchMock);
    expect(calls).toHaveLength(1);
    expect(calls[0]?.url).toBe("/api/dashboard");
    expect(calls[0]?.method).toBe("GET");
  });

  it("shows an error state and retries when the dashboard API fails", async () => {
    let fail = true;
    const fetchMock = installFetch((url) => {
      if (url === "/api/dashboard" && !fail) {
        return jsonResponse(makeDashboard({ instruments: [] }));
      }
      throw new Error("connect ECONNREFUSED");
    });
    renderDashboard();

    expect(await screen.findByText("Panel verileri alınamadı")).toBeInTheDocument();
    expect(
      screen.getByText("Backend sunucusuna bağlanılamadı. Sunucunun çalıştığından emin olun."),
    ).toBeInTheDocument();

    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Tekrar dene" }));

    expect(await screen.findByText("İzleme listeniz boş")).toBeInTheDocument();
    expect(fetchMock.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it("renders summary cards, table metrics, warnings, and latest AI report metadata", async () => {
    const aapl = makeInstrument({
      latest_ai_report: makeReportSummary(),
    });
    const msft = makeInstrument({
      instrument_id: 2,
      symbol: "MSFT",
      name: "Microsoft Corp.",
      sort_order: 1,
      last_close: 410.25,
      last_close_date: "2026-05-20",
      daily_snapshot: makeSnapshot({ last_close: 410.25, as_of_bar_date: "2026-05-20" }),
      daily_trend: "negative",
      daily_data_status: "stale",
      daily_data_age_days: 15,
      weekly_snapshot: null,
      weekly_trend: "insufficient_data",
      weekly_data_status: "missing",
      weekly_data_age_days: null,
      last_sync_status: "failed",
      warnings: ["stale_daily_data", "missing_weekly_data"],
    });
    const fetchMock = installFetch(() =>
      jsonResponse(makeDashboard({ instruments: [aapl, msft] })),
    );
    const { onOpenInstrument } = renderDashboard();

    const aaplRow = await screen.findByTestId("watchlist-row-AAPL");
    const msftRow = screen.getByTestId("watchlist-row-MSFT");
    expect(within(aaplRow).getByText("Apple Inc.")).toBeInTheDocument();
    expect(within(aaplRow).getAllByText("Olumlu")).toHaveLength(2);
    expect(within(aaplRow).getByText("61,2")).toBeInTheDocument();
    expect(within(aaplRow).getByText(/Fiyat ≥ SMA50/)).toBeInTheDocument();
    expect(within(aaplRow).getByText("Son tamamlanan bar: 03.06.2026")).toBeInTheDocument();
    expect(within(aaplRow).getByText("AAPL uzun vadeli teknik görünüm")).toBeInTheDocument();
    expect(within(aaplRow).getByText("Şema v2.0.0")).toBeInTheDocument();
    expect(within(aaplRow).getByText("Kaynak: yfinance")).toBeInTheDocument();

    expect(within(msftRow).getByText("Olumsuz")).toBeInTheDocument();
    expect(within(msftRow).getAllByText("Eski veri").length).toBeGreaterThanOrEqual(1);
    expect(within(msftRow).getByText("Veri yok")).toBeInTheDocument();
    expect(within(msftRow).getByText(/Günlük veri eski/)).toBeInTheDocument();
    expect(within(msftRow).getByText(/Haftalık veri yok/)).toBeInTheDocument();
    expect(within(msftRow).getByText("Henüz rapor yok")).toBeInTheDocument();

    const summarySection = screen.getByRole("region", { name: "Panel özeti" });
    expect(within(summarySection).getByText(/Apple Inc\./)).toBeInTheDocument();
    expect(
      within(summarySection).getByText("AAPL uzun vadeli teknik görünüm"),
    ).toBeInTheDocument();
    expect(
      within(summarySection).getByText("eski veya eksik verili enstrüman"),
    ).toBeInTheDocument();

    fireEvent.click(within(summarySection).getByRole("button", { name: /AAPL · Apple Inc\./ }));
    expect(onOpenInstrument).toHaveBeenCalledWith(1);

    fireEvent.click(within(aaplRow).getByRole("link", { name: "Raporu gör" }));
    expect(onOpenInstrument).toHaveBeenCalledWith(1);

    // Opening the dashboard only issues one read-only GET; no sync or AI call.
    expect(getCalls(fetchMock)).toEqual([
      { url: "/api/dashboard", method: "GET", body: undefined },
    ]);
  });

  it("searches, filters, sorts, and disables reordering while sorted or filtered", async () => {
    const aapl = makeInstrument({ sort_order: 0 });
    const msft = makeInstrument({
      instrument_id: 2,
      symbol: "MSFT",
      name: "Microsoft Corp.",
      sort_order: 1,
      daily_snapshot: makeSnapshot({
        indicators: {
          sma_50: 400,
          sma_200: 390,
          rsi_14: 38.5,
          macd: { line: -1, signal: -0.5, histogram: -0.5 },
        },
      }),
      daily_trend: "negative",
      daily_data_status: "stale",
      warnings: ["stale_daily_data"],
    });
    const nvda = makeInstrument({
      instrument_id: 3,
      symbol: "NVDA",
      name: "NVIDIA Corp.",
      sort_order: 2,
      last_close: null,
      last_close_date: null,
      daily_snapshot: null,
      daily_trend: "insufficient_data",
      daily_data_status: "missing",
      daily_data_age_days: null,
      weekly_snapshot: null,
      weekly_trend: "insufficient_data",
      weekly_data_status: "missing",
      weekly_data_age_days: null,
      warnings: ["missing_daily_data", "missing_weekly_data"],
    });
    installFetch(() => jsonResponse(makeDashboard({ instruments: [aapl, msft, nvda] })));
    renderDashboard();

    await screen.findByTestId("watchlist-row-AAPL");
    expect(rowSymbols()).toEqual(["AAPL", "MSFT", "NVDA"]);

    fireEvent.change(screen.getByLabelText("Listede ara"), {
      target: { value: "microsoft" },
    });
    expect(rowSymbols()).toEqual(["MSFT"]);
    expect(screen.getByText(/1 \/ 3 enstrüman gösteriliyor/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Filtreleri Temizle" }));
    expect(rowSymbols()).toEqual(["AAPL", "MSFT", "NVDA"]);

    fireEvent.change(screen.getByLabelText("Günlük trend"), {
      target: { value: "negative" },
    });
    expect(rowSymbols()).toEqual(["MSFT"]);

    fireEvent.click(screen.getByRole("button", { name: "Filtreleri Temizle" }));
    fireEvent.change(screen.getByLabelText("Veri durumu"), {
      target: { value: "missing" },
    });
    expect(rowSymbols()).toEqual(["NVDA"]);
    expect(
      within(screen.getByTestId("watchlist-row-NVDA")).getByRole("button", {
        name: "NVDA enstrümanını yukarı taşı",
      }),
    ).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Filtreleri Temizle" }));
    fireEvent.click(screen.getByRole("button", { name: /^Sembol/ }));
    expect(rowSymbols()).toEqual(["AAPL", "MSFT", "NVDA"]);
    fireEvent.click(screen.getByRole("button", { name: /^Sembol/ }));
    expect(rowSymbols()).toEqual(["NVDA", "MSFT", "AAPL"]);
    expect(
      within(screen.getByTestId("watchlist-row-AAPL")).getByRole("button", {
        name: "AAPL enstrümanını yukarı taşı",
      }),
    ).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: /^RSI14/ }));
    expect(rowSymbols()).toEqual(["MSFT", "AAPL", "NVDA"]);
    fireEvent.click(screen.getByRole("button", { name: /^RSI14/ }));
    expect(rowSymbols()).toEqual(["AAPL", "MSFT", "NVDA"]);
  });

  it("searches instruments, disables duplicates, and adds a new watchlist item", async () => {
    let added = false;
    let dashboardCalls = 0;
    let postedBody: unknown = null;
    const fetchMock = installFetch((url, init) => {
      const method = (init?.method ?? "GET").toUpperCase();
      if (url === "/api/dashboard") {
        dashboardCalls += 1;
        return jsonResponse(
          makeDashboard({
            instruments: added ? [makeInstrument()] : [],
            summary: added ? undefined : emptySummary,
          }),
        );
      }
      if (url.startsWith("/api/watchlist/search")) {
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
            is_in_watchlist: false,
          },
          {
            id: 5,
            symbol: "VOO",
            exchange: "NYSEARCA",
            currency: "USD",
            asset_type: "etf",
            name: "Vanguard S&P 500 ETF",
            timezone: "America/New_York",
            is_active: true,
            is_in_watchlist: true,
          },
        ]);
      }
      if (url === "/api/watchlist" && method === "POST") {
        postedBody = JSON.parse(String(init?.body));
        added = true;
        return jsonResponse({ id: 1, instrument_id: 1 }, 201);
      }
      return jsonResponse({}, 404);
    });
    renderDashboard();

    expect(await screen.findByText("İzleme listeniz boş")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("İzleme Listesine Enstrüman Ekle"), {
      target: { value: "AAPL" },
    });

    const addButton = await screen.findByRole("button", {
      name: "AAPL izleme listesine ekle",
    });
    const duplicateButton = screen.getByRole("button", { name: "VOO izleme listesine ekle" });
    expect(duplicateButton).toBeDisabled();
    expect(duplicateButton).toHaveTextContent("Listede");

    fireEvent.click(addButton);

    expect(await screen.findByText("AAPL izleme listesine eklendi.")).toBeInTheDocument();
    expect(await screen.findByTestId("watchlist-row-AAPL")).toBeInTheDocument();
    expect(postedBody).toEqual({ instrument_id: 1 });
    expect(dashboardCalls).toBeGreaterThanOrEqual(2);
    expect(fetchMock.mock.calls.length).toBeGreaterThan(0);
  });

  it("reorders with up/down buttons and removes with confirmation", async () => {
    let current: DashboardInstrument[] = [
      makeInstrument({ instrument_id: 1, symbol: "AAPL", name: "Apple Inc.", sort_order: 0 }),
      makeInstrument({
        instrument_id: 2,
        symbol: "MSFT",
        name: "Microsoft Corp.",
        sort_order: 1,
      }),
      makeInstrument({
        instrument_id: 3,
        symbol: "NVDA",
        name: "NVIDIA Corp.",
        sort_order: 2,
      }),
    ];
    const fetchMock = installFetch((url, init) => {
      const method = (init?.method ?? "GET").toUpperCase();
      if (url === "/api/dashboard") {
        return jsonResponse(makeDashboard({ instruments: current }));
      }
      if (url === "/api/watchlist/reorder" && method === "PATCH") {
        const body = JSON.parse(String(init?.body)) as {
          items: { instrument_id: number; sort_order: number }[];
        };
        current = [...current]
          .sort((left, right) => {
            const leftOrder =
              body.items.find((item) => item.instrument_id === left.instrument_id)?.sort_order ??
              0;
            const rightOrder =
              body.items.find((item) => item.instrument_id === right.instrument_id)?.sort_order ??
              0;
            return leftOrder - rightOrder;
          })
          .map((item) => ({
            ...item,
            sort_order:
              body.items.find((entry) => entry.instrument_id === item.instrument_id)
                ?.sort_order ?? item.sort_order,
          }));
        return jsonResponse({ status: "reordered" });
      }
      if (url === "/api/watchlist/2" && method === "DELETE") {
        current = current.filter((item) => item.instrument_id !== 2);
        return noContent();
      }
      return jsonResponse({}, 404);
    });
    renderDashboard();

    await screen.findByTestId("watchlist-row-AAPL");
    fireEvent.click(
      screen.getByRole("button", { name: "AAPL enstrümanını aşağı taşı" }),
    );

    await waitFor(() => {
      const patch = getCalls(fetchMock).find((call) => call.method === "PATCH");
      expect(patch).toBeDefined();
      expect(JSON.parse(String(patch?.body))).toEqual({
        items: [
          { instrument_id: 2, sort_order: 0 },
          { instrument_id: 1, sort_order: 1 },
          { instrument_id: 3, sort_order: 2 },
        ],
      });
    });
    await waitFor(() => {
      expect(rowSymbols()).toEqual(["MSFT", "AAPL", "NVDA"]);
    });

    const msftRow = screen.getByTestId("watchlist-row-MSFT");
    fireEvent.click(within(msftRow).getByRole("button", { name: "Kaldır" }));
    expect(
      within(screen.getByTestId("watchlist-row-MSFT")).getByText(/Verileri silinmez/),
    ).toBeInTheDocument();
    fireEvent.click(
      within(screen.getByTestId("watchlist-row-MSFT")).getByRole("button", {
        name: "Evet, kaldır",
      }),
    );

    await waitFor(() => {
      expect(
        getCalls(fetchMock).some(
          (call) => call.method === "DELETE" && call.url === "/api/watchlist/2",
        ),
      ).toBe(true);
    });
    await waitFor(() => {
      expect(screen.queryByTestId("watchlist-row-MSFT")).toBeNull();
    });
  });

  it("syncs one instrument over daily and weekly timeframes and refreshes the dashboard", async () => {
    let dashboardCalls = 0;
    const fetchMock = installFetch((url, init) => {
      const method = (init?.method ?? "GET").toUpperCase();
      if (url === "/api/dashboard") {
        dashboardCalls += 1;
        return jsonResponse(makeDashboard());
      }
      if (url.startsWith("/api/instruments/1/sync") && method === "POST") {
        const timeframe = new URL(url, "http://localhost").searchParams.get("timeframe");
        return jsonResponse({
          instrument_id: 1,
          timeframe,
          provider_name: "yfinance",
          provider_symbol: "AAPL",
          cache_hit: false,
          inserted: 1,
          updated: 0,
          last_bar_date: "2026-06-03",
          last_bar_timestamp: null,
          last_bar_complete: true,
          fetched_at: "2026-06-04T10:00:00",
          data_delay_note: null,
        });
      }
      return jsonResponse({}, 404);
    });
    renderDashboard();

    const row = await screen.findByTestId("watchlist-row-AAPL");
    fireEvent.click(within(row).getByRole("button", { name: "Senkronize et" }));

    expect(await within(row).findByText("1d, 1wk güncellendi.")).toBeInTheDocument();
    const syncCalls = getCalls(fetchMock).filter(
      (call) => call.method === "POST" && call.url.startsWith("/api/instruments/1/sync"),
    );
    expect(syncCalls.map((call) => call.url)).toEqual([
      "/api/instruments/1/sync?timeframe=1d&refresh=true",
      "/api/instruments/1/sync?timeframe=1wk&refresh=true",
    ]);
    await waitFor(() => {
      expect(dashboardCalls).toBeGreaterThanOrEqual(2);
    });
  });

  it("shows per-row error feedback when single sync fails", async () => {
    const fetchMock = installFetch((url, init) => {
      const method = (init?.method ?? "GET").toUpperCase();
      if (url === "/api/dashboard") {
        return jsonResponse(makeDashboard());
      }
      if (url.startsWith("/api/instruments/1/sync") && method === "POST") {
        return jsonResponse({ detail: "Provider mapping not verified" }, 422);
      }
      return jsonResponse({}, 404);
    });
    renderDashboard();

    const row = await screen.findByTestId("watchlist-row-AAPL");
    fireEvent.click(within(row).getByRole("button", { name: "Senkronize et" }));

    expect(await within(row).findByText("Provider mapping not verified")).toBeInTheDocument();
    const syncCalls = getCalls(fetchMock).filter((call) => call.method === "POST");
    expect(syncCalls).toHaveLength(1);
    expect(syncCalls[0]?.url).toBe("/api/instruments/1/sync?timeframe=1d&refresh=true");
  });

  it("bulk syncs sequentially and isolates partial failures per instrument", async () => {
    let dashboardCalls = 0;
    const fetchMock = installFetch((url, init) => {
      const method = (init?.method ?? "GET").toUpperCase();
      if (url === "/api/dashboard") {
        dashboardCalls += 1;
        return jsonResponse(
          makeDashboard({
            instruments: [
              makeInstrument({ instrument_id: 1, symbol: "AAPL", sort_order: 0 }),
              makeInstrument({
                instrument_id: 2,
                symbol: "MSFT",
                name: "Microsoft Corp.",
                sort_order: 1,
              }),
            ],
          }),
        );
      }
      if (url === "/api/dashboard/sync" && method === "POST") {
        const body = JSON.parse(String(init?.body)) as {
          timeframe: string;
          instrument_ids: number[];
        };
        if (body.timeframe === "1d") {
          return jsonResponse({
            timeframe: "1d",
            started_at: "2026-06-04T10:00:00",
            completed_at: "2026-06-04T10:00:01",
            results: [
              {
                instrument_id: 1,
                symbol: "AAPL",
                success: true,
                timeframe: "1d",
                inserted: 1,
                updated: 0,
                last_bar_date: "2026-06-03",
                last_bar_complete: true,
                fetched_at: "2026-06-04T10:00:00",
                data_delay_note: null,
                error: null,
                cache_hit: false,
              },
              {
                instrument_id: 2,
                symbol: "MSFT",
                success: false,
                timeframe: "1d",
                inserted: 0,
                updated: 0,
                last_bar_date: null,
                last_bar_complete: null,
                fetched_at: null,
                data_delay_note: null,
                error: "Provider symbol mapping is not verified",
                cache_hit: false,
              },
            ],
          });
        }
        return jsonResponse({
          timeframe: "1wk",
          started_at: "2026-06-04T10:00:01",
          completed_at: "2026-06-04T10:00:02",
          results: body.instrument_ids.map((instrumentId) => ({
            instrument_id: instrumentId,
            symbol: instrumentId === 1 ? "AAPL" : "MSFT",
            success: true,
            timeframe: "1wk",
            inserted: 1,
            updated: 0,
            last_bar_date: "2026-06-01",
            last_bar_complete: true,
            fetched_at: "2026-06-04T10:00:02",
            data_delay_note: null,
            error: null,
            cache_hit: false,
          })),
        });
      }
      return jsonResponse({}, 404);
    });
    renderDashboard();

    const aaplRow = await screen.findByTestId("watchlist-row-AAPL");
    fireEvent.click(
      screen.getByRole("button", { name: "Tümünü Senkronize Et (1d + 1wk)" }),
    );

    expect(
      await screen.findByText(
        "Senkronizasyon tamamlandı: 1 başarılı, 1 hatalı. Ayrıntılar satırlarda.",
      ),
    ).toBeInTheDocument();
    expect(await within(aaplRow).findByText("1d, 1wk güncellendi.")).toBeInTheDocument();
    const msftRow = screen.getByTestId("watchlist-row-MSFT");
    expect(
      await within(msftRow).findByText(/1d: Provider symbol mapping is not verified/),
    ).toBeInTheDocument();

    const bulkCalls = getCalls(fetchMock).filter(
      (call) => call.method === "POST" && call.url === "/api/dashboard/sync",
    );
    expect(bulkCalls.map((call) => JSON.parse(String(call.body)))).toEqual([
      { timeframe: "1d", instrument_ids: [1, 2] },
      { timeframe: "1wk", instrument_ids: [1, 2] },
    ]);
    await waitFor(() => {
      expect(dashboardCalls).toBeGreaterThanOrEqual(2);
    });
  });

  it("reports a total bulk sync failure without breaking the dashboard", async () => {
    installFetch((url, init) => {
      const method = (init?.method ?? "GET").toUpperCase();
      if (url === "/api/dashboard") {
        return jsonResponse(
          makeDashboard({
            instruments: [
              makeInstrument({ instrument_id: 1, symbol: "AAPL", sort_order: 0 }),
              makeInstrument({
                instrument_id: 2,
                symbol: "MSFT",
                name: "Microsoft Corp.",
                sort_order: 1,
              }),
            ],
          }),
        );
      }
      if (url === "/api/dashboard/sync" && method === "POST") {
        return jsonResponse({ detail: "Provider unavailable" }, 502);
      }
      return jsonResponse({}, 404);
    });
    renderDashboard();

    await screen.findByTestId("watchlist-row-AAPL");
    fireEvent.click(
      screen.getByRole("button", { name: "Tümünü Senkronize Et (1d + 1wk)" }),
    );

    expect(
      await screen.findByText(
        "Senkronizasyon tamamlandı: 0 başarılı, 2 hatalı. Ayrıntılar satırlarda.",
      ),
    ).toBeInTheDocument();
    expect(
      within(screen.getByTestId("watchlist-row-AAPL")).getByRole("alert"),
    ).toHaveTextContent(/1d: .*1wk:/);
    expect(screen.getByTestId("watchlist-row-MSFT")).toBeInTheDocument();
  });

  it("creates a manual AI report on demand and refreshes report metadata", async () => {
    let reportCreated = false;
    let dashboardCalls = 0;
    let postedBody: unknown = null;
    const fetchMock = installFetch((url, init) => {
      const method = (init?.method ?? "GET").toUpperCase();
      if (url === "/api/dashboard") {
        dashboardCalls += 1;
        return jsonResponse(
          makeDashboard({
            instruments: [
              makeInstrument({
                latest_ai_report: reportCreated ? makeReportSummary() : null,
              }),
            ],
          }),
        );
      }
      if (url === "/api/instruments/1/ai-reports" && method === "POST") {
        postedBody = JSON.parse(String(init?.body));
        reportCreated = true;
        return jsonResponse(
          {
            report: {
              id: 7,
              instrument_id: 1,
              timeframe: "1d",
              as_of_bar_date: "2026-06-03",
              currency: "USD",
              headline: "AAPL uzun vadeli teknik görünüm",
              model_name: "mock-model",
              provider_name: "mock",
              prompt_version: "test",
              schema_version: "2.0.0",
              created_at: "2026-06-04T10:00:00",
              data_source: "yfinance",
              data_delay_note: null,
              report_json: {},
              report_markdown: "# rapor",
              input_snapshot_json: {},
            },
            reused: false,
          },
          201,
        );
      }
      return jsonResponse({}, 404);
    });
    renderDashboard();

    const row = await screen.findByTestId("watchlist-row-AAPL");
    expect(within(row).getByText("Henüz rapor yok")).toBeInTheDocument();
    expect(getCalls(fetchMock).some((call) => call.method === "POST")).toBe(false);

    fireEvent.click(
      within(row).getByRole("button", { name: "AAPL için manuel AI raporu oluştur" }),
    );

    expect(await within(row).findByText("AI raporu oluşturuldu.")).toBeInTheDocument();
    expect(postedBody).toEqual({ timeframe: "1d", force: false });
    expect(
      await within(row).findByText("AAPL uzun vadeli teknik görünüm"),
    ).toBeInTheDocument();
    expect(within(row).getByText("Şema v2.0.0")).toBeInTheDocument();
    await waitFor(() => {
      expect(dashboardCalls).toBeGreaterThanOrEqual(2);
    });
  });

  it("shows a Turkish error when manual AI report creation fails", async () => {
    installFetch((url, init) => {
      const method = (init?.method ?? "GET").toUpperCase();
      if (url === "/api/dashboard") {
        return jsonResponse(makeDashboard());
      }
      if (url === "/api/instruments/1/ai-reports" && method === "POST") {
        return jsonResponse(
          { detail: "Rapor üretmek için yeterli saklı günlük veri yok." },
          422,
        );
      }
      return jsonResponse({}, 404);
    });
    renderDashboard();

    const row = await screen.findByTestId("watchlist-row-AAPL");
    fireEvent.click(
      within(row).getByRole("button", { name: "AAPL için manuel AI raporu oluştur" }),
    );

    expect(
      await within(row).findByText("Rapor üretmek için yeterli saklı günlük veri yok."),
    ).toBeInTheDocument();
  });
});
