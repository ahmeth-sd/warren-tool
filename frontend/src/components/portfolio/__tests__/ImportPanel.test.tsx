import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ImportPreview } from "../../../api/portfolio";
import {
  makeAccountView,
  makeInstrumentSummary,
  makeOverview,
} from "../../../test/portfolioFixtures";
import { ImportPanel } from "../ImportPanel";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const previewData: ImportPreview = {
  broker: "Interactive Brokers",
  format_type: "activity_statement",
  base_currency: "USD",
  file_hash: "a".repeat(64),
  file_name: "ibkr.csv",
  file_size: 1234,
  summary: { total: 2, buy: 1, sell: 0, deposit: 0, withdrawal: 0, dividend: 0, fee: 0, error: 0, unsupported: 1, duplicate_possible: 0 },
  currencies: ["USD"],
  rows: [
    {
      index: 1,
      section: "Trades",
      status: "ready",
      transaction_type: "BUY",
      executed_at: "2026-01-05T10:30:00",
      symbol: "AAPL",
      description: null,
      quantity: 10,
      unit_price: 100,
      fee: 1,
      currency: "USD",
      fx_rate_file: null,
      cash_amount: null,
      ibkr_realized_pl: 0,
      instrument_id: 9,
      instrument_symbol: "AAPL",
      transfer_source_currency: null,
      transfer_dest_currency: null,
      fee_currency: null,
      duplicate_possible: false,
      warnings: [],
      errors: [],
      raw: {},
    },
    {
      index: 2,
      section: "CurrencyTrades",
      status: "unsupported",
      transaction_type: null,
      executed_at: "2026-01-10T10:00:00",
      symbol: "EUR.USD",
      description: null,
      quantity: null,
      unit_price: null,
      fee: 0,
      currency: "USD",
      fx_rate_file: null,
      cash_amount: null,
      ibkr_realized_pl: null,
      instrument_id: null,
      instrument_symbol: null,
      transfer_source_currency: null,
      transfer_dest_currency: null,
      fee_currency: null,
      duplicate_possible: false,
      warnings: [],
      errors: ["FX dönüşümü iki bacaklıdır."],
      raw: {},
    },
  ],
  estimated_positions: [
    { symbol: "AAPL", quantity: 10, avg_cost: 100.1, cost_basis: 1001 },
  ],
  estimated_cash_by_currency: { USD: -1001 },
  cash_ending_by_currency: { USD: -1001 },
  instrument_info: [],
  open_positions: [],
  reconciliation_warnings: [],
  file_warnings: [],
};

function installFetch() {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    void init;
    const url = String(input);
    if (url.includes("/import/preview")) {
      return jsonResponse(previewData);
    }
    if (url.includes("/import/commit")) {
      return jsonResponse({
        file_hash: "a".repeat(64),
        created_count: 1,
        created_ids: [42],
        by_type: { BUY: 1 },
        overview: makeOverview(),
      });
    }
    return jsonResponse({}, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderPanel() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <ImportPanel
        accounts={[makeAccountView({ account_id: 3, name: "IBKR USD", currency: "USD" })]}
        instruments={[makeInstrumentSummary({ id: 9, symbol: "AAPL", currency: "USD" })]}
      />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ImportPanel", () => {
  it("analyzes a file, shows preview and commits after explicit confirmation", async () => {
    const fetchMock = installFetch();
    renderPanel();

    const file = new File(["a,b\n1,2"], "ibkr.csv", { type: "text/csv" });
    fireEvent.change(screen.getByTestId("import-file-input"), {
      target: { files: [file] },
    });
    expect(screen.getByText(/ibkr\.csv/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Analiz Et" }));
    await waitFor(() => expect(screen.getByTestId("import-preview")).toBeInTheDocument());
    expect(screen.getByText(/Toplam satır: 2/)).toBeInTheDocument();
    expect(screen.getByText(/Desteklenmeyen: 1/)).toBeInTheDocument();
    expect(screen.getByText(/Tahmini Son Pozisyonlar/)).toBeInTheDocument();
    expect(screen.getByLabelText("Satır 1 dahil et")).toBeChecked();

    fireEvent.click(screen.getByRole("button", { name: /Seçili 1 İşlemi Aktar/ }));
    expect(screen.getByText(/Onaylıyor musunuz/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Evet, Aktar" }));
    await waitFor(() => expect(screen.getByTestId("import-result")).toBeInTheDocument());
    expect(screen.getByText(/Aktarım tamamlandı: 1 işlem/)).toBeInTheDocument();

    const urls = fetchMock.mock.calls.map((call) => String(call[0]));
    expect(urls.some((u) => u.includes("/portfolio/import/preview"))).toBe(true);
    expect(urls.some((u) => u.includes("/portfolio/import/commit"))).toBe(true);
    const commitCall = fetchMock.mock.calls.find((call) =>
      String(call[0]).includes("/import/commit"),
    );
    const body = (commitCall?.[1] as RequestInit)?.body as FormData;
    expect(body.get("payload")).toContain("a".repeat(64));
  });
});
