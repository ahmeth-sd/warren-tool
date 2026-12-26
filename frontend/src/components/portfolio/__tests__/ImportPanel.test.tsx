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

const binancePreviewData: ImportPreview = {
  broker: "Binance",
  format_type: "transaction_history",
  base_currency: "USD",
  file_hash: "b".repeat(64),
  file_name: "Binance-Transaction-History-202612222004(UTC+3)-part1-of1.csv",
  file_size: 100,
  summary: {
    total: 2,
    swap: 1,
    reward: 1,
    needs_user_decision: 1,
    classified: 1,
    internal_no_ledger: 0,
    error: 0,
    unsupported: 0,
    duplicate_possible: 0,
  },
  currencies: [],
  rows: [
    {
      index: 1,
      section: "Cash Voucher",
      status: "classified",
      transaction_type: "REWARD",
      executed_at: "2024-01-01T00:00:00",
      symbol: "USDT",
      description: null,
      quantity: 1,
      unit_price: null,
      fee: 0,
      currency: null,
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
      errors: [],
      raw: {},
      source_row_number: 1,
      account: "Spot",
      operation: "Cash Voucher",
      coin: "USDT",
      change: "1",
      classification: "REWARD",
      ledger_effect: "REWARD",
      requires_user_decision: false,
      decision_codes: [],
    },
    {
      index: 2,
      section: "Binance Convert",
      status: "needs_user_decision",
      transaction_type: "SWAP",
      executed_at: "2026-09-22T13:03:20",
      symbol: "USDT",
      description: null,
      quantity: 10,
      unit_price: null,
      fee: 0,
      currency: null,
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
      errors: [],
      raw: {},
      source_row_number: 2,
      account: "Spot",
      operation: "Binance Convert",
      coin: "USDT",
      change: "10",
      classification: "SWAP",
      ledger_effect: "SWAP",
      requires_user_decision: true,
      decision_codes: ["convert_pairing_ambiguous"],
    },
  ],
  estimated_positions: [],
  estimated_cash_by_currency: {},
  cash_ending_by_currency: {},
  instrument_info: [],
  open_positions: [],
  reconciliation_warnings: ["Ham CSV net dağılımı: 0 net-negatif coin."],
  file_warnings: ["Timezone: kaynak duvar saati korunuyor."],
  binance: {
    broker: "Binance",
    format_type: "transaction_history",
    encoding: "utf-8-sig",
    delimiter: ",",
    header: ["Time", "Account", "Operation", "Coin", "Change", "Remark"],
    source_timezone_hint: "UTC+3 (dosya adı)",
    timezone_applied: false,
    timezone_confirmation_required: true,
    timezone_note: "Duvar saati korunuyor.",
    stage1_read_only: true,
    commit_enabled: false,
    summary: {
      total_rows: 2,
      operation_count: 2,
      coin_count: 1,
      classified: 1,
      needs_user_decision: 1,
      internal_no_ledger: 0,
      unsupported: 0,
      error: 0,
      duplicate_candidate_rows: 0,
      strong_ref_rows: 0,
    },
    classification_counts: { REWARD: 1, SWAP: 1 },
    status_counts: { classified: 1, needs_user_decision: 1 },
    operation_counts: [
      {
        operation: "Binance Convert",
        count: 1,
        classification: ["SWAP"],
        status_counts: { needs_user_decision: 1 },
        decision_required_count: 1,
        coin_count: 1,
      },
    ],
    coin_reconciliation: [
      {
        coin: "USDT",
        row_count: 2,
        positive_rows: 2,
        negative_rows: 0,
        raw_net_quantity: "11",
        raw_net_direction: "positive",
        ledger_net_quantity: "11",
        ledger_net_direction: "positive",
        opening_balance_required: false,
        minimum_opening_quantity: "0",
        raw_minimum_opening_quantity: "0",
        raw_opening_balance_required: false,
        ledger_opening_balance_required: false,
        first_negative_at: null,
        first_raw_negative_at: null,
        note: "Net pozitif.",
      },
    ],
    events: [],
    decision_items: [
      {
        decision_code: "convert_pairing_ambiguous",
        kind: "SWAP",
        event_group_id: "evt-swap-1",
        source_rows: [2],
        coins: ["USDT"],
        executed_at: "2026-09-22T13:03:20",
        message: "Eşleştirme kullanıcı kararı gerektirir.",
      },
    ],
    pairing_notes: [
      {
        event_group_id: "evt-swap-1",
        kind: "SWAP",
        method: "multi_leg_convert_cluster",
        ambiguous: true,
        source_rows: [2],
        note: "Eşleştirme kullanıcı kararı gerektirir.",
      },
    ],
    duplicate_policy: ["Aynı dosya hash'i kesin duplicate sinyali olabilir."],
  },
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

  it("auto-detects a Binance preview as read-only without commit controls", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      void init;
      if (String(input).includes("/import/preview")) {
        return jsonResponse(binancePreviewData);
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderPanel();

    const file = new File(["x"], "binance.csv", { type: "text/csv" });
    fireEvent.change(screen.getByTestId("import-file-input"), {
      target: { files: [file] },
    });
    fireEvent.click(screen.getByRole("button", { name: "Analiz Et" }));
    await waitFor(() =>
      expect(screen.getByTestId("binance-import-preview")).toBeInTheDocument(),
    );
    expect(screen.getByText(/Broker: Binance/)).toBeInTheDocument();
    expect(screen.getByText(/Toplam satır: 2/)).toBeInTheDocument();
    expect(screen.getByText(/Salt okunur önizleme/)).toBeInTheDocument();
    expect(screen.getByText(/UTC\+3 \(dosya adı\)/)).toBeInTheDocument();
    expect(screen.getByText(/Kullanıcı Kararı Gerektiren Olaylar/)).toBeInTheDocument();
    expect(screen.getAllByText(/convert_pairing_ambiguous/).length).toBeGreaterThan(0);
    expect(screen.getByText(/Kaynak Satırlar \(2\)/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Seçili .* Aktar/ })).not.toBeInTheDocument();
    expect(screen.queryByTestId("import-preview")).not.toBeInTheDocument();
  });
});
