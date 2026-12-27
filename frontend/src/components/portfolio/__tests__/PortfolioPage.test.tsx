import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { InstrumentSummary } from "../../../api/instruments";
import type {
  AccountRecord,
  FxRate,
  ManualAssetRecord,
  ManualAssetValuation,
  PortfolioOverview,
  TransactionRecord,
} from "../../../api/portfolio";
import {
  makeAccountRecord,
  makeAccountView,
  makeFxRate,
  makeInstrumentSummary,
  makeManualAsset,
  makeOverview,
  makePosition,
  makePortfolioSummary,
  makeTransaction,
  makeValuation,
} from "../../../test/portfolioFixtures";
import { PortfolioPage } from "../PortfolioPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

interface RecordedRequest {
  method: string;
  path: string;
  search: string;
  body: Record<string, unknown> | null;
}

interface MockState {
  overview: PortfolioOverview;
  transactions: TransactionRecord[];
  manualAssets: ManualAssetRecord[];
  fxRates: FxRate[];
  valuations: Record<number, ManualAssetValuation[]>;
  instruments: InstrumentSummary[];
  failOverviewNetwork: boolean;
  requests: RecordedRequest[];
  nextId: number;
}

function createState(overrides: Partial<MockState> = {}): MockState {
  return {
    overview: makeOverview(),
    transactions: [],
    manualAssets: [],
    fxRates: [makeFxRate()],
    valuations: {},
    instruments: [makeInstrumentSummary()],
    failOverviewNetwork: false,
    requests: [],
    nextId: 50,
    ...overrides,
  };
}

function installFetch(state: MockState) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const rawUrl = String(input);
    const url = new URL(rawUrl, "http://localhost");
    const path = url.pathname;
    const method = (init?.method ?? "GET").toUpperCase();
    const parsedBody =
      typeof init?.body === "string" ? (JSON.parse(init.body) as Record<string, unknown>) : null;
    state.requests.push({ method, path, search: url.search, body: parsedBody });

    if (path === "/api/instruments") {
      return jsonResponse(state.instruments);
    }
    if (path === "/api/portfolio") {
      if (state.failOverviewNetwork) {
        throw new Error("connect ECONNREFUSED");
      }
      return jsonResponse(state.overview);
    }
    if (path === "/api/portfolio/transactions") {
      if (method === "GET") {
        return jsonResponse(state.transactions);
      }
      if (method === "POST") {
        const body = parsedBody ?? {};
        const id = state.nextId++;
        const created = makeTransaction({
          id,
          account_id: Number(body.account_id),
          account_name: "Ana Hesap",
          account_currency: "TRY",
          transaction_type: body.transaction_type as TransactionRecord["transaction_type"],
          executed_at: String(body.executed_at),
          quantity: Number(body.quantity),
          unit_price: Number(body.unit_price),
          fee: Number(body.fee),
          currency: body.currency as TransactionRecord["currency"],
          fx_rate: body.fx_rate == null ? 1 : Number(body.fx_rate),
          instrument_id: body.instrument_id == null ? null : Number(body.instrument_id),
          manual_asset_id:
            body.manual_asset_id == null ? null : Number(body.manual_asset_id),
          asset_kind: body.instrument_id != null ? "instrument" : "manual_asset",
          symbol: "AAPL",
          asset_name: "Apple Inc.",
          transfer_account_id: null,
          transfer_account_name: null,
          note: body.note == null ? null : String(body.note),
        });
        state.transactions = [created, ...state.transactions];
        return jsonResponse(created, 201);
      }
    }
    const transactionMatch = /^\/api\/portfolio\/transactions\/(\d+)$/.exec(path);
    if (transactionMatch?.[1] && method === "PUT") {
      const id = Number(transactionMatch[1]);
      const existing = state.transactions.find((item) => item.id === id);
      if (!existing) {
        return jsonResponse({ detail: "İşlem bulunamadı." }, 404);
      }
      const body = parsedBody ?? {};
      const updated: TransactionRecord = {
        ...existing,
        quantity: Number(body.quantity),
        unit_price: Number(body.unit_price),
        fee: Number(body.fee),
        currency: body.currency as TransactionRecord["currency"],
        fx_rate: body.fx_rate == null ? 1 : Number(body.fx_rate),
        executed_at: String(body.executed_at),
        note: body.note == null ? null : String(body.note),
        updated_at: "2026-06-04T15:00:00",
      };
      state.transactions = state.transactions.map((item) => (item.id === id ? updated : item));
      return jsonResponse(updated);
    }
    if (transactionMatch?.[1] && method === "DELETE") {
      const id = Number(transactionMatch[1]);
      state.transactions = state.transactions.filter((item) => item.id !== id);
      return new Response(null, { status: 204 });
    }
    if (path === "/api/portfolio/accounts" && method === "POST") {
      const body = parsedBody ?? {};
      const id = state.nextId++;
      const record = makeAccountRecord({
        id,
        name: String(body.name),
        broker: body.broker == null ? null : String(body.broker),
        currency: body.currency as AccountRecord["currency"],
        account_type: String(body.account_type),
        note: body.note == null ? null : String(body.note),
      });
      const view = makeAccountView({
        account_id: id,
        name: record.name,
        broker: record.broker,
        currency: record.currency,
        account_type: record.account_type,
        note: record.note,
        cash_balance: 0,
        cash_balance_display: 0,
        deposits: 0,
        fees_total: 0,
        dividends_net: 0,
        transaction_count: 0,
      });
      state.overview = {
        ...state.overview,
        accounts: [...state.overview.accounts, view],
        summary: {
          ...state.overview.summary,
          account_count: state.overview.accounts.length + 1,
        },
      };
      return jsonResponse(record, 201);
    }
    const accountMatch = /^\/api\/portfolio\/accounts\/(\d+)$/.exec(path);
    if (accountMatch?.[1] && method === "PATCH") {
      const id = Number(accountMatch[1]);
      const body = parsedBody ?? {};
      const existing = state.overview.accounts.find((item) => item.account_id === id);
      if (!existing) {
        return jsonResponse({ detail: "Hesap bulunamadı." }, 404);
      }
      state.overview = {
        ...state.overview,
        accounts: state.overview.accounts.map((item) =>
          item.account_id === id
            ? {
                ...item,
                name: String(body.name ?? item.name),
                broker: body.broker == null ? null : String(body.broker),
                currency: body.currency as AccountRecord["currency"],
                account_type: String(body.account_type ?? item.account_type),
                note: body.note == null ? null : String(body.note),
                is_active: Boolean(body.is_active ?? item.is_active),
              }
            : item,
        ),
      };
      return jsonResponse(
        makeAccountRecord({
          id,
          name: String(body.name ?? existing.name),
          broker: body.broker == null ? null : String(body.broker),
          currency: body.currency as AccountRecord["currency"],
          account_type: String(body.account_type ?? existing.account_type),
          note: body.note == null ? null : String(body.note),
          is_active: Boolean(body.is_active ?? existing.is_active),
        }),
      );
    }
    if (accountMatch?.[1] && method === "DELETE") {
      const id = Number(accountMatch[1]);
      state.overview = {
        ...state.overview,
        accounts: state.overview.accounts.filter((item) => item.account_id !== id),
        summary: {
          ...state.overview.summary,
          account_count: Math.max(0, state.overview.summary.account_count - 1),
        },
      };
      return new Response(null, { status: 204 });
    }
    if (path === "/api/portfolio/manual-assets") {
      if (method === "GET") {
        return jsonResponse(state.manualAssets);
      }
      if (method === "POST") {
        const body = parsedBody ?? {};
        const id = state.nextId++;
        const created = makeManualAsset({
          id,
          symbol: String(body.symbol),
          name: String(body.name),
          asset_type: String(body.asset_type),
          currency: body.currency as ManualAssetRecord["currency"],
          unit: String(body.unit ?? "adet"),
          note: body.note == null ? null : String(body.note),
          latest_valuation: null,
        });
        state.manualAssets = [...state.manualAssets, created];
        state.valuations[id] = [];
        return jsonResponse(created, 201);
      }
    }
    const valuationMatch = /^\/api\/portfolio\/manual-assets\/(\d+)\/valuations$/.exec(path);
    if (valuationMatch?.[1]) {
      const assetId = Number(valuationMatch[1]);
      if (method === "GET") {
        return jsonResponse(state.valuations[assetId] ?? []);
      }
      if (method === "POST") {
        const body = parsedBody ?? {};
        const existing = state.valuations[assetId] ?? [];
        const created = makeValuation({
          id: state.nextId++,
          manual_asset_id: assetId,
          valuation_date: String(body.valuation_date),
          unit_price: Number(body.unit_price),
          source: "manual",
          note: body.note == null ? null : String(body.note),
        });
        state.valuations[assetId] = [created, ...existing];
        state.manualAssets = state.manualAssets.map((asset) =>
          asset.id === assetId ? { ...asset, latest_valuation: created } : asset,
        );
        return jsonResponse(created, 201);
      }
    }
    if (path === "/api/portfolio/fx-rates" && method === "GET") {
      return jsonResponse(state.fxRates);
    }
    return jsonResponse({ detail: `Beklenmeyen istek: ${method} ${path}` }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderPortfolio() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <PortfolioPage />
    </QueryClientProvider>,
  );
}

function emptyOverview(): PortfolioOverview {
  return makeOverview({
    accounts: [],
    positions: [],
    allocation_by_asset: [],
    allocation_by_currency: [],
    fx_rates: [],
    summary: makePortfolioSummary({
      total_value: null,
      total_positions_value: null,
      total_cash_value: null,
      total_cost_basis: null,
      unrealized_pnl: null,
      unrealized_price_effect: null,
      unrealized_fx_effect: null,
      realized_pnl: null,
      realized_price_effect: null,
      realized_fx_effect: null,
      dividend_income: null,
      fees: null,
      total_value_reporting: null,
      total_positions_value_reporting: null,
      total_cash_value_reporting: null,
      total_cost_basis_reporting: null,
      unrealized_pnl_reporting: null,
      unrealized_price_effect_reporting: null,
      unrealized_fx_effect_reporting: null,
      realized_pnl_reporting: null,
      realized_price_effect_reporting: null,
      realized_fx_effect_reporting: null,
      return_pct_reporting: null,
      missing_historical_fx_count: 0,
      missing_current_fx_count: 0,
      stale_price_count: 0,
      stale_fx_pair_count: 0,
      used_fx_rates: [],
      cash_balances: [],
      position_count: 0,
      account_count: 0,
      missing_price_count: 0,
      missing_fx_count: 0,
      warnings: [],
      warning_details: [],
    }),
  });
}

describe("PortfolioPage", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows a Turkish loading state while the overview request is pending", () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})));
    renderPortfolio();

    expect(screen.getByRole("heading", { name: "Portföy Yönetimi" })).toBeInTheDocument();
    expect(screen.getByText("Portföy yükleniyor...")).toBeInTheDocument();
  });

  it("renders the empty portfolio state across all sections", async () => {
    const state = createState({ overview: emptyOverview(), fxRates: [] });
    installFetch(state);
    renderPortfolio();

    expect(await screen.findByTestId("portfolio-empty-state")).toHaveTextContent("Portföy boş");
    expect(await screen.findByTestId("positions-empty")).toHaveTextContent("Açık pozisyon yok");
    expect(await screen.findByTestId("accounts-empty")).toHaveTextContent("Henüz hesap yok");
    expect(await screen.findByTestId("transactions-empty")).toHaveTextContent(
      "Henüz işlem kaydı yok",
    );
    expect(await screen.findByTestId("manual-assets-empty")).toHaveTextContent(
      "Henüz manuel varlık yok",
    );
    expect(await screen.findByTestId("fx-rates-empty")).toHaveTextContent("Henüz döviz kuru yok");
    expect(screen.getByTestId("allocation-by-asset-empty")).toHaveTextContent(
      "Dağılım için değerlenebilir pozisyon veya nakit yok",
    );
  });

  it("renders positions table, currency formatting, allocation percentages, and P/L split", async () => {
    const state = createState();
    installFetch(state);
    renderPortfolio();

    const row = await screen.findByTestId("position-row-AAPL");
    expect(within(row).getByText("Apple Inc.")).toBeInTheDocument();
    expect(within(row).getByText("Enstrüman · USD")).toBeInTheDocument();
    expect(within(row).getByText("$205,00")).toBeInTheDocument();
    expect(within(row).getByText("$2.050,00")).toBeInTheDocument();
    expect(within(row).getAllByText("₺2.050,00").length).toBeGreaterThan(0);
    expect(within(row).getByText("+$250,00")).toBeInTheDocument();
    expect(within(row).getByText("+₺180,00")).toBeInTheDocument();
    expect(within(row).getByText("+₺70,00")).toBeInTheDocument();
    expect(within(row).getByText("+$120,00")).toBeInTheDocument();

    const summary = screen.getByTestId("summary-unrealized");
    expect(within(summary).getByText("+₺4.950,00")).toBeInTheDocument();
    expect(within(summary).getByText("+₺3.744,00")).toBeInTheDocument();
    expect(within(summary).getByText("+₺1.206,00")).toBeInTheDocument();
    expect(screen.getByTestId("summary-total-value")).toHaveTextContent("₺109.488,00");
    expect(screen.getByTestId("summary-realized")).toHaveTextContent("+₺3.998,00");

    const assetAllocation = screen.getByTestId("allocation-by-asset");
    expect(assetAllocation).toHaveTextContent("₺2.050,00 · 1,87%");
    expect(assetAllocation).toHaveTextContent("₺86.448,00 · 78,96%");
    const currencyAllocation = screen.getByTestId("allocation-by-currency");
    expect(currencyAllocation).toHaveTextContent("₺23.040,00 · 21,04%");
  });

  it("shows missing price and missing FX warnings instead of estimating values", async () => {
    const missingPosition = makePosition({
      instrument_id: 2,
      symbol: "GOLD",
      name: "Altın",
      asset_kind: "manual_asset",
      manual_asset_id: 3,
      detail: "gold",
      currency: "EUR",
      quantity: 2,
      avg_cost: 1000,
      cost_basis: 2000,
      market_value: null,
      unrealized_pnl: null,
      current_price: null,
      price_date: null,
      price_source: null,
      market_value_display: null,
      cost_basis_display: null,
      unrealized_pnl_display: null,
      price_effect_display: null,
      fx_effect_display: null,
      realized_pnl_display: null,
      dividends_display: null,
      fees_display: null,
      market_value_reporting: null,
      cost_basis_reporting: null,
      unrealized_pnl_reporting: null,
      price_effect_reporting: null,
      fx_effect_reporting: null,
      return_pct_reporting: null,
      warnings: ["missing_price", "missing_fx"],
      warning_details: [],
    });
    const overview = makeOverview({
      positions: [missingPosition],
      summary: {
        total_value: null,
        total_positions_value: null,
        total_cash_value: null,
        total_cost_basis: null,
        unrealized_pnl: null,
        unrealized_price_effect: null,
        unrealized_fx_effect: null,
        realized_pnl: null,
        realized_price_effect: null,
        realized_fx_effect: null,
        dividend_income: null,
        fees: null,
        total_value_reporting: null,
        total_positions_value_reporting: null,
        total_cash_value_reporting: null,
        total_cost_basis_reporting: null,
        unrealized_pnl_reporting: null,
        unrealized_price_effect_reporting: null,
        unrealized_fx_effect_reporting: null,
        realized_pnl_reporting: null,
        realized_price_effect_reporting: null,
        realized_fx_effect_reporting: null,
        return_pct_reporting: null,
        missing_historical_fx_count: 0,
        missing_current_fx_count: 0,
        stale_price_count: 0,
        stale_fx_pair_count: 0,
        used_fx_rates: [],
        cash_balances: [],
        position_count: 1,
        account_count: 1,
        missing_price_count: 1,
        missing_fx_count: 1,
        warnings: ["missing_price", "missing_fx"],
        warning_details: [],
      },
    });
    const state = createState({ overview });
    installFetch(state);
    renderPortfolio();

    expect(await screen.findByTestId("portfolio-missing-data-banner")).toHaveTextContent(
      "Eksik veya eski değerleme verisi var",
    );
    const row = await screen.findByTestId("position-row-GOLD");
    expect(within(row).getByText("Fiyat yok")).toBeInTheDocument();
    expect(within(row).getByText("Hesaplanamıyor")).toBeInTheDocument();
    expect(within(row).getByText("Fiyat eksik")).toBeInTheDocument();
    expect(within(row).getByText("Fiyat verisi yok")).toBeInTheDocument();
    expect(within(row).getByText("Döviz kuru yok")).toBeInTheDocument();
    expect(screen.getByTestId("summary-total-value")).toHaveTextContent("—");
    expect(screen.getByTestId("summary-total-value")).toHaveTextContent(
      "Eksik fiyat veya döviz kuru nedeniyle toplam değer hesaplanamıyor",
    );
  });

  it("shows pending quantity separately and partial total without treating missing positions as zero", async () => {
    const position = makePosition({
      symbol: "USDT",
      name: "USDT",
      currency: "USD",
      quantity: 100,
      pending_quantity: 5,
      pending_source_row_count: 1,
      quantity_status: "partial",
      current_price: null,
      market_value: null,
      market_value_display: null,
      market_value_reporting: null,
      unrealized_pnl: null,
      unrealized_pnl_display: null,
      unrealized_pnl_reporting: null,
      warnings: ["pending_import_quantities", "missing_price", "unknown_cost_basis"],
    });
    const overview = makeOverview({
      positions: [position],
      summary: {
        total_value: null,
        total_positions_value: null,
        total_value_reporting: null,
        total_positions_value_reporting: null,
        total_cost_basis_reporting: null,
        unrealized_pnl_reporting: null,
        realized_pnl_reporting: null,
        valued_positions_value_reporting: 0,
        partial_total_value_reporting: 86448,
        unvalued_position_count: 1,
        total_value_complete: false,
        pending_import_source_rows: 1,
        pending_import_position_count: 1,
        missing_price_count: 1,
        warnings: ["pending_import_quantities", "missing_price", "unknown_cost_basis"],
      },
    });
    installFetch(createState({ overview }));
    renderPortfolio();

    expect(await screen.findByTestId("portfolio-pending-import-banner")).toHaveTextContent(
      "Binance kaynak aktarımı tamamlanmadı",
    );
    const row = await screen.findByTestId("position-row-USDT");
    expect(within(row).getByText("Kısmi kaynak — nihai değil")).toBeInTheDocument();
    expect(within(row).getByText(/Pending: \+5/)).toBeInTheDocument();
    expect(within(row).getByText(/1 satır/)).toBeInTheDocument();
    expect(within(row).getByText("100")).toBeInTheDocument();
    expect(screen.getByTestId("summary-partial-total")).toHaveTextContent(
      "Bilinen kısmi değer (tüm portföy değildir)",
    );
    expect(screen.getByTestId("summary-partial-total")).toHaveTextContent(
      "1 pozisyon değerlenemedi",
    );
  });

  it("shows an API error state and retries the overview request", async () => {
    const state = createState({ failOverviewNetwork: true });
    const fetchMock = installFetch(state);
    renderPortfolio();

    expect(await screen.findByText("Portföy özeti alınamadı")).toBeInTheDocument();
    expect(
      screen.getByText("Backend sunucusuna bağlanılamadı. Sunucunun çalıştığından emin olun."),
    ).toBeInTheDocument();

    state.failOverviewNetwork = false;
    fireEvent.click(screen.getByRole("button", { name: "Tekrar dene" }));

    expect(await screen.findByTestId("position-row-AAPL")).toBeInTheDocument();
    expect(fetchMock.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it("validates required trade-time FX and adds a transaction", async () => {
    const account = makeAccountView({
      account_id: 1,
      name: "Ana Hesap",
      currency: "TRY",
    });
    const state = createState({
      overview: makeOverview({ accounts: [account], positions: [] }),
      transactions: [],
    });
    state.overview.summary = {
      ...state.overview.summary,
      position_count: 0,
      account_count: 1,
    };
    installFetch(state);
    renderPortfolio();

    const panel = await screen.findByTestId("transactions-panel");
    fireEvent.change(within(panel).getByLabelText("Miktar"), { target: { value: "2" } });
    fireEvent.change(within(panel).getByLabelText("Birim Fiyat"), { target: { value: "100" } });
    fireEvent.change(within(panel).getByLabelText("Ücret / Komisyon"), {
      target: { value: "5" },
    });
    fireEvent.click(within(panel).getByRole("button", { name: "İşlem Ekle" }));

    expect(
      await within(panel).findByText(/Farklı para birimli işlem için işlem anındaki kur zorunludur/),
    ).toBeInTheDocument();
    expect(
      state.requests.filter(
        (request) => request.method === "POST" && request.path === "/api/portfolio/transactions",
      ),
    ).toHaveLength(0);

    fireEvent.change(within(panel).getByLabelText(/İşlem Anı Döviz Kuru/), {
      target: { value: "32.5" },
    });
    fireEvent.change(within(panel).getByLabelText("Not (opsiyonel)"), {
      target: { value: "Test alışı" },
    });
    fireEvent.click(within(panel).getByRole("button", { name: "İşlem Ekle" }));

    expect(await within(panel).findByText("İşlem eklendi.")).toBeInTheDocument();
    const post = state.requests.find(
      (request) => request.method === "POST" && request.path === "/api/portfolio/transactions",
    );
    expect(post?.search).toBe("");
    expect(post?.body).toMatchObject({
      account_id: 1,
      transaction_type: "BUY",
      quantity: 2,
      unit_price: 100,
      fee: 5,
      currency: "USD",
      fx_rate: 32.5,
      instrument_id: 1,
      note: "Test alışı",
    });
    expect(await within(panel).findByText("AAPL · Apple Inc.")).toBeInTheDocument();
  });

  it("edits and deletes an existing transaction and revalidates the ledger", async () => {
    const state = createState({
      transactions: [makeTransaction()],
    });
    installFetch(state);
    renderPortfolio();

    const panel = await screen.findByTestId("transactions-panel");
    const initialRow = await within(panel).findByTestId("transaction-row-1");
    fireEvent.click(within(initialRow).getByRole("button", { name: "Düzenle" }));

    expect(within(panel).getByRole("heading", { name: "İşlemi Düzenle" })).toBeInTheDocument();
    fireEvent.change(within(panel).getByLabelText("Miktar"), { target: { value: "12" } });
    fireEvent.click(within(panel).getByRole("button", { name: "İşlemi Güncelle" }));

    expect(await within(panel).findByText("İşlem güncellendi ve portföy yeniden hesaplandı.")).toBeInTheDocument();
    const put = state.requests.find(
      (request) => request.method === "PUT" && request.path === "/api/portfolio/transactions/1",
    );
    expect(put?.search).toBe("");
    expect(put?.body).toMatchObject({
      account_id: 1,
      transaction_type: "BUY",
      quantity: 12,
      unit_price: 180,
      fee: 12,
      currency: "USD",
      fx_rate: 32.5,
      instrument_id: 1,
    });

    const updatedRow = await within(panel).findByTestId("transaction-row-1");
    await waitFor(() => {
      expect(within(updatedRow).getByText("12")).toBeInTheDocument();
    });
    fireEvent.click(within(updatedRow).getByRole("button", { name: "Sil" }));
    fireEvent.click(within(updatedRow).getByRole("button", { name: "Onayla" }));

    expect(await within(panel).findByTestId("transactions-empty")).toBeInTheDocument();
    expect(
      state.requests.some(
        (request) =>
          request.method === "DELETE" && request.path === "/api/portfolio/transactions/1",
      ),
    ).toBe(true);
  });

  it("shows advanced, transfer, and K3 transaction types as read-only with labels", async () => {
    const labeledTypes: Array<[TransactionRecord["transaction_type"], string]> = [
      ["OPENING_BALANCE", "Açılış Bakiyesi"],
      ["SWAP", "Takas (Swap)"],
      ["REWARD", "Ödül Geliri"],
      ["ASSET_TRANSFER_IN", "Varlık Transferi (Giriş)"],
      ["ASSET_TRANSFER_OUT", "Varlık Transferi (Çıkış)"],
      ["EXTERNAL_TRANSFER_IN", "Dış Cüzdan Transferi (Giriş)"],
      ["EXTERNAL_TRANSFER_OUT", "Dış Cüzdan Transferi (Çıkış)"],
      ["TOKEN_MIGRATION_IN", "Token Migration (Giriş)"],
      ["TOKEN_MIGRATION_OUT", "Token Migration (Çıkış)"],
    ];
    const transactions = labeledTypes.map(([transactionType], index) =>
      makeTransaction({
        id: index + 1,
        transaction_type: transactionType,
      }),
    );
    transactions.push(
      makeTransaction({
        id: 100,
        transaction_type: "BUY",
        secondary_instrument_id: 2,
        secondary_quantity: 0.5,
      }),
      makeTransaction({
        id: 101,
        transaction_type: "TRANSFER",
        symbol: null,
        asset_kind: null,
        transfer_account_name: "Hedef Hesap",
      }),
    );
    const state = createState({ transactions });
    installFetch(state);
    renderPortfolio();

    const panel = await screen.findByTestId("transactions-panel");
    for (const [index, [, label]] of labeledTypes.entries()) {
      const row = await within(panel).findByTestId(`transaction-row-${index + 1}`);
      expect(within(row).getByText(label)).toBeInTheDocument();
      expect(within(row).queryByRole("button", { name: "Düzenle" })).not.toBeInTheDocument();
      expect(within(row).queryByRole("button", { name: "Sil" })).not.toBeInTheDocument();
      const readOnly = within(row).getByTestId(`transaction-readonly-${index + 1}`);
      expect(readOnly).toHaveTextContent("Salt okunur");
      expect(readOnly).toHaveTextContent(
        "Bu gelişmiş işlem türü genel düzenleme/silme akışında salt okunurdur.",
      );
    }

    const advancedBuyRow = await within(panel).findByTestId("transaction-row-100");
    expect(within(advancedBuyRow).queryByRole("button", { name: "Düzenle" })).not.toBeInTheDocument();
    expect(within(advancedBuyRow).queryByRole("button", { name: "Sil" })).not.toBeInTheDocument();
    expect(within(advancedBuyRow).getByText("Salt okunur")).toBeInTheDocument();
    expect(within(advancedBuyRow).getByTestId("transaction-readonly-100")).toHaveTextContent(
      "Bu kayıt gelişmiş muhasebe alanları içerdiği için",
    );

    const transferRow = await within(panel).findByTestId("transaction-row-101");
    expect(within(transferRow).getByText("Hesaplar Arası Transfer")).toBeInTheDocument();
    expect(within(transferRow).queryByRole("button", { name: "Sil" })).not.toBeInTheDocument();
    expect(within(transferRow).getByTestId("transaction-readonly-101")).toHaveTextContent(
      "Hesaplar arası transferler iki hesabı birlikte etkilediği için",
    );
    expect(
      state.requests.some(
        (request) => request.method === "PUT" || request.method === "DELETE",
      ),
    ).toBe(false);
  });

  it("keeps the creation type list limited to basic transactions and TRANSFER", async () => {
    const state = createState();
    installFetch(state);
    renderPortfolio();

    const panel = await screen.findByTestId("transactions-panel");
    const typeSelect = within(panel).getByLabelText("İşlem Türü");
    expect(within(typeSelect).getAllByRole("option").map((option) => option.getAttribute("value"))).toEqual([
      "BUY",
      "SELL",
      "DEPOSIT",
      "WITHDRAWAL",
      "FEE",
      "DIVIDEND",
      "TRANSFER",
    ]);
  });

  it("creates, edits, and deletes an account", async () => {
    const state = createState();
    installFetch(state);
    renderPortfolio();

    const panel = await screen.findByTestId("accounts-panel");
    fireEvent.change(within(panel).getByLabelText("Hesap Adı"), {
      target: { value: "Yeni Hesap" },
    });
    fireEvent.change(within(panel).getByLabelText("Para Birimi"), {
      target: { value: "USD" },
    });
    fireEvent.click(within(panel).getByRole("button", { name: "Hesap Ekle" }));

    expect(await within(panel).findByText("Hesap eklendi: Yeni Hesap")).toBeInTheDocument();
    const post = state.requests.find(
      (request) => request.method === "POST" && request.path === "/api/portfolio/accounts",
    );
    expect(post?.body).toMatchObject({
      name: "Yeni Hesap",
      currency: "USD",
      account_type: "broker",
      broker: null,
      note: null,
    });

    const createdRow = await within(panel).findByTestId("account-row-50");
    fireEvent.click(within(createdRow).getByRole("button", { name: "Düzenle" }));
    const editForm = within(panel).getByTestId("account-edit-form");
    fireEvent.change(within(editForm).getByLabelText("Hesap Adı"), {
      target: { value: "Yeni Hesap 2" },
    });
    fireEvent.click(within(editForm).getByRole("button", { name: "Hesabı Kaydet" }));

    expect(await within(panel).findByText("Hesap güncellendi: Yeni Hesap 2")).toBeInTheDocument();
    const patch = state.requests.find(
      (request) => request.method === "PATCH" && request.path === "/api/portfolio/accounts/50",
    );
    expect(patch?.body).toMatchObject({
      name: "Yeni Hesap 2",
      currency: "USD",
      account_type: "broker",
    });

    const updatedRow = await within(panel).findByTestId("account-row-50");
    fireEvent.click(within(updatedRow).getByRole("button", { name: "Sil" }));
    fireEvent.click(within(updatedRow).getByRole("button", { name: "Onayla" }));
    await waitFor(() => {
      expect(within(panel).queryByTestId("account-row-50")).not.toBeInTheDocument();
    });
    expect(
      state.requests.some(
        (request) =>
          request.method === "DELETE" && request.path === "/api/portfolio/accounts/50",
      ),
    ).toBe(true);
  });

  it("adds a manual asset and appends valuation history without overwriting", async () => {
    const state = createState({
      overview: makeOverview({ accounts: [], positions: [], allocation_by_asset: [] }),
    });
    state.overview.summary = {
      ...state.overview.summary,
      account_count: 0,
      position_count: 0,
    };
    installFetch(state);
    renderPortfolio();

    const panel = await screen.findByTestId("manual-assets-panel");
    fireEvent.change(within(panel).getByLabelText("Sembol"), { target: { value: "ALTIN" } });
    fireEvent.change(within(panel).getByLabelText("Varlık Adı"), {
      target: { value: "Cumhuriyet Altını" },
    });
    fireEvent.click(within(panel).getByRole("button", { name: "Manuel Varlık Ekle" }));

    expect(await within(panel).findByText("Manuel varlık eklendi: Cumhuriyet Altını")).toBeInTheDocument();
    const assetPost = state.requests.find(
      (request) => request.method === "POST" && request.path === "/api/portfolio/manual-assets",
    );
    expect(assetPost?.body).toMatchObject({
      symbol: "ALTIN",
      name: "Cumhuriyet Altını",
      asset_type: "gold",
      currency: "TRY",
      unit: "gram",
    });

    const valuationsSection = await within(panel).findByTestId("manual-asset-valuations");
    expect(within(valuationsSection).getByTestId("valuations-empty")).toHaveTextContent(
      "Bu varlık için henüz değerleme yok",
    );
    fireEvent.change(within(valuationsSection).getByLabelText("Birim Değer (TRY)"), {
      target: { value: "42000" },
    });
    fireEvent.click(within(valuationsSection).getByRole("button", { name: "Değerleme Ekle" }));

    expect(
      await within(valuationsSection).findByText(
        "Değerleme eklendi. Eski değerlemeler değiştirilmez.",
      ),
    ).toBeInTheDocument();
    const valuationPost = state.requests.find(
      (request) =>
        request.method === "POST" &&
        request.path === "/api/portfolio/manual-assets/50/valuations",
    );
    expect(valuationPost?.body).toMatchObject({
      unit_price: 42000,
      note: null,
    });
    expect(await within(valuationsSection).findByTestId(/^valuation-row-/)).toHaveTextContent(
      "₺42.000,00",
    );
  });

  it("shows reporting dates, collapsible price/FX effects, and switches reporting currency", async () => {
    const state = createState();
    installFetch(state);
    renderPortfolio();

    const row = await screen.findByTestId("position-row-AAPL");
    expect(within(row).getByText("Detay")).toBeInTheDocument();
    expect(within(row).getByText("Fiyat etkisi")).toBeInTheDocument();
    expect(within(row).getByText("Kur etkisi")).toBeInTheDocument();
    expect(within(row).getByText(/Fiyat tarihi: 03\.06\.2026/)).toBeInTheDocument();
    expect(screen.getByTestId("portfolio-data-dates")).toHaveTextContent(
      "Fiyat tarihleri pozisyon bazında",
    );
    expect(screen.getByTestId("summary-used-fx")).toHaveTextContent("USD/TRY");
    expect(screen.getByTestId("used-fx-USD-TRY")).toHaveTextContent("Kur tarihi: 03.06.2026");
    expect(screen.getByTestId("summary-unrealized")).toHaveTextContent(
      "Gerçekleşmemiş Pozisyon Getirisi",
    );

    const selector = screen.getByLabelText("Raporlama Para Birimi");
    expect(selector).toHaveValue("TRY");

    state.overview = makeOverview({
      display_currency: "USD",
      reporting_currency: "USD",
      summary: {
        display_currency: "USD",
        reporting_currency: "USD",
        total_value_reporting: 1000,
        total_positions_value_reporting: 1000,
      },
    });
    fireEvent.change(selector, { target: { value: "USD" } });

    await waitFor(() => {
      expect(
        state.requests.some(
          (request) =>
            request.path === "/api/portfolio" &&
            request.search.includes("reporting_currency=USD"),
        ),
      ).toBe(true);
    });
    expect(await screen.findByTestId("summary-total-value")).toHaveTextContent("$1.000,00");
  });

  it("shows stale and granular missing FX warnings with pair/date details", async () => {
    const stalePosition = makePosition({
      instrument_id: 2,
      symbol: "STALE",
      name: "Stale Co",
      price_date: "2026-05-01",
      warnings: ["stale_price", "missing_historical_fx", "missing_current_fx", "missing_fx"],
      warning_details: [
        {
          code: "stale_price",
          base_currency: null,
          quote_currency: null,
          required_date: "2026-06-03",
          observed_date: "2026-05-01",
          context: "price_valuation",
        },
        {
          code: "missing_historical_fx",
          base_currency: "EUR",
          quote_currency: "TRY",
          required_date: "2026-01-10",
          observed_date: null,
          context: "position_cost",
        },
        {
          code: "missing_current_fx",
          base_currency: "EUR",
          quote_currency: "TRY",
          required_date: "2026-06-03",
          observed_date: null,
          context: "market_valuation",
        },
      ],
    });
    const overview = makeOverview({
      positions: [stalePosition],
      summary: {
        used_fx_rates: [
          {
            base_currency: "USD",
            quote_currency: "TRY",
            rate: 32.5,
            as_of_date: "2026-06-03",
            source: "manual",
            fetched_at: "2026-06-03T12:00:00",
            age_days: 0,
            stale: false,
          },
          {
            base_currency: "EUR",
            quote_currency: "TRY",
            rate: 37,
            as_of_date: "2026-05-20",
            source: "manual",
            fetched_at: "2026-05-20T12:00:00",
            age_days: 14,
            stale: true,
          },
        ],
        stale_price_count: 1,
        missing_historical_fx_count: 1,
        missing_current_fx_count: 1,
        stale_fx_pair_count: 1,
        warnings: [
          "stale_price",
          "missing_historical_fx",
          "missing_current_fx",
          "stale_fx",
          "missing_fx",
        ],
      },
    });
    const state = createState({ overview });
    installFetch(state);
    renderPortfolio();

    expect(await screen.findByTestId("portfolio-missing-data-banner")).toHaveTextContent(
      "Eksik veya eski değerleme verisi var",
    );
    const row = await screen.findByTestId("position-row-STALE");
    expect(within(row).getByText(/Fiyat verisi güncel değil/)).toBeInTheDocument();
    expect(
      within(row).getByText(/Geçmiş işlem tarihi için kur yok EUR\/TRY \(10\.01\.2026\)/),
    ).toBeInTheDocument();
    expect(
      within(row).getByText(/Güncel değerleme için kur yok EUR\/TRY \(03\.06\.2026\)/),
    ).toBeInTheDocument();
    expect(screen.getByTestId("stale-fx-EUR-TRY")).toHaveTextContent("Eski veri (14 gün)");
    expect(screen.getByTestId("summary-data-quality")).toHaveTextContent("Fiyatı eski pozisyon");
  });

  it("shows reward income separately in summary, positions, and accounts", async () => {
    const overview = makeOverview({
      summary: { reward_income: 460, reward_income_reporting: 460 },
      positions: [
        makePosition({
          symbol: "BTC",
          name: "Bitcoin",
          reward_income: 340,
          reward_income_display: 340,
          reward_income_reporting: 340,
        }),
      ],
      accounts: [
        makeAccountView({
          account_id: 1,
          name: "Ana Hesap",
          reward_income: 370,
          reward_income_display: 370,
          reward_income_reporting: 370,
        }),
        makeAccountView({
          account_id: 2,
          name: "İkinci Hesap",
          reward_income: 90,
          reward_income_display: 90,
          reward_income_reporting: 90,
        }),
      ],
    });
    const state = createState({ overview });
    installFetch(state);
    renderPortfolio();

    const summaryCard = await screen.findByTestId("summary-reward-income");
    expect(summaryCard).toHaveTextContent("Ödül Geliri (nakit dışı)");
    expect(summaryCard).toHaveTextContent("460,00");
    expect(screen.getByTestId("summary-total-value")).toHaveTextContent("109.488,00");
    expect(screen.getByTestId("summary-realized")).toHaveTextContent("3.998,00");

    const positionRow = await screen.findByTestId("position-row-BTC");
    expect(positionRow).toHaveTextContent("340,00");

    const accountOne = await screen.findByTestId("account-row-1");
    expect(accountOne).toHaveTextContent("370,00");
    const accountTwo = await screen.findByTestId("account-row-2");
    expect(accountTwo).toHaveTextContent("90,00");
    expect(screen.getAllByRole("columnheader", { name: "Ödül Geliri" })).toHaveLength(2);
  });

  it("distinguishes zero and missing-FX reward income in the UI", async () => {
    const overview = makeOverview({
      summary: { reward_income: null, reward_income_reporting: null },
      positions: [
        makePosition({
          symbol: "ZERO",
          name: "Zero Reward",
          reward_income: 0,
          reward_income_display: 0,
          reward_income_reporting: 0,
        }),
        makePosition({
          instrument_id: 2,
          symbol: "MISSING",
          name: "Missing FX Reward",
          reward_income: 100,
          reward_income_display: null,
          reward_income_reporting: null,
        }),
      ],
      accounts: [
        makeAccountView({
          account_id: 1,
          name: "Zero Hesap",
          reward_income: 0,
          reward_income_display: 0,
          reward_income_reporting: 0,
        }),
        makeAccountView({
          account_id: 2,
          name: "FX Yok Hesap",
          reward_income: 100,
          reward_income_display: null,
          reward_income_reporting: null,
        }),
      ],
    });
    const state = createState({ overview });
    installFetch(state);
    renderPortfolio();

    const summaryCard = await screen.findByTestId("summary-reward-income");
    expect(within(summaryCard).getByTestId("reward-income-missing")).toHaveTextContent("—");
    expect(summaryCard).toHaveTextContent("Eksik döviz kuru nedeniyle ödül geliri hesaplanamıyor");

    const zeroRow = await screen.findByTestId("position-row-ZERO");
    expect(zeroRow).toHaveTextContent("0,00");
    const missingRow = await screen.findByTestId("position-row-MISSING");
    expect(missingRow).toHaveTextContent("100,00");
    expect(missingRow).toHaveTextContent("Raporlama kuru yok");

    const zeroAccount = await screen.findByTestId("account-row-1");
    expect(zeroAccount).toHaveTextContent("0,00");
    const missingAccount = await screen.findByTestId("account-row-2");
    expect(missingAccount).toHaveTextContent("Görüntüleme kuru yok");
  });
});
