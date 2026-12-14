import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AIReportDetail, AIReportSummary } from "../../../api/aiReports";
import { AIReportPanel } from "../AIReportPanel";

function makeSummary(overrides: Partial<AIReportSummary> = {}): AIReportSummary {
  return {
    id: 7,
    instrument_id: 1,
    timeframe: "1d",
    as_of_bar_date: "2024-06-03",
    currency: "USD",
    headline: "AAPL için doğrulanmış veriyle teknik görünüm",
    model_name: "mock-model",
    provider_name: "mock",
    prompt_version: "m4-report-v1",
    schema_version: "1.0.0",
    created_at: "2024-06-03T12:00:00",
    ...overrides,
  };
}

function makeDetail(overrides: Partial<AIReportDetail> = {}): AIReportDetail {
  return {
    ...makeSummary(),
    data_source: "yfinance",
    data_delay_note: "Veriler gün sonu (EOD) olabilir.",
    report_markdown: "# markdown",
    input_snapshot_json: { pack_version: "1.0.0", snapshot_hash: "abc" },
    report_json: {
      schema_version: "1.0.0",
      language: "tr",
      as_of_bar_date: "2024-06-03",
      headline: "AAPL için doğrulanmış veriyle teknik görünüm",
      overall_view: "Genel değerlendirme metni burada yer alır ve verilerle sınırlıdır.",
      trend: {
        direction: "sideways",
        summary: "Trend özeti burada yer alır.",
        evidence: [{ title: "Ortalama yapısı", detail: "Ortalama yapısı detay metni." }],
      },
      momentum: {
        direction: "mixed",
        summary: "Momentum özeti burada yer alır.",
        evidence: [{ title: "Uyumsuzluk", detail: "Momentum detay metni." }],
      },
      volatility: {
        regime: "normal",
        summary: "Volatilite özeti burada yer alır.",
        evidence: [{ title: "Bant", detail: "Volatilite detay metni." }],
      },
      support_resistance: {
        summary: "Destek direnç özeti burada yer alır.",
        key_supports: [{ level: 97, kind: "support", label: "Yakın destek bölgesi" }],
        key_resistances: [{ level: 103, kind: "resistance", label: "Yakın direnç bölgesi" }],
      },
      positive_signals: [{ title: "Destek korunumu", detail: "Olumlu sinyal detay metni." }],
      risks: [{ title: "Yön teyidi", detail: "Risk detay metni." }],
      conflicting_signals: [{ title: "Ayrışma", detail: "Çelişen sinyal detay metni." }],
      scenarios: [
        {
          name: "Direnç üzerinde kalıcılık",
          condition: "Fiyat direnç üzerinde kapanırsa",
          expected_behavior: "Yukarı eğilim güçlenebilir.",
          invalidation: "Fiyat altına dönerse.",
        },
        {
          name: "Destek altına sarkma",
          condition: "Fiyat destek altında kapanırsa",
          expected_behavior: "Aşağı risk artabilir.",
          invalidation: null,
        },
      ],
      conclusion: "Sonuç metni burada yer alır.",
      data_limitations: "Veri sınırlaması metni burada yer alır.",
    },
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

interface FetchOptions {
  listItems?: AIReportSummary[];
  listStatus?: number;
  detail?: AIReportDetail;
  postStatus?: number;
  postReused?: boolean;
  postPending?: boolean;
  postBody?: unknown;
}

function stubFetch(options: FetchOptions = {}) {
  const calls: { url: string; method: string; body: string | null }[] = [];
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: typeof init?.body === "string" ? init.body : null });

    if (method === "POST" && url.includes("/ai-reports")) {
      if (options.postPending) {
        return new Promise<Response>(() => {});
      }
      const status = options.postStatus ?? 201;
      if (status >= 400) {
        return Promise.resolve(jsonResponse({ detail: "AI sağlayıcı hatası" }, status));
      }
      return Promise.resolve(
        jsonResponse(
          { report: options.detail ?? makeDetail(), reused: options.postReused ?? false },
          status,
        ),
      );
    }
    if (method === "GET" && /\/ai-reports\/\d+$/.test(url)) {
      return Promise.resolve(jsonResponse(options.detail ?? makeDetail()));
    }
    if (method === "GET" && url.includes("/ai-reports")) {
      if (options.listStatus && options.listStatus !== 200) {
        return Promise.resolve(jsonResponse({ detail: "Liste hatası" }, options.listStatus));
      }
      const items = options.listItems ?? [];
      return Promise.resolve(jsonResponse({ items, total: items.length }));
    }
    return Promise.resolve(jsonResponse({}, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return { fetchMock, calls };
}

function renderPanel(timeframe: "1d" | "1wk" = "1d") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AIReportPanel instrumentId={1} instrumentLabel="AAPL · Apple Inc." timeframe={timeframe} />
    </QueryClientProvider>,
  );
}

describe("AIReportPanel", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders the generate button, disclaimer, and empty archive state", async () => {
    stubFetch();
    renderPanel();

    expect(screen.getByRole("button", { name: "AI Raporu Üret" })).toBeTruthy();
    expect(screen.getByText(/Yatırım riski uyarısı/)).toBeTruthy();
    await waitFor(() => {
      expect(screen.getByText(/henüz AI raporu üretilmedi/)).toBeTruthy();
    });
  });

  it("shows an unsupported message for weekly timeframe without a generate button", async () => {
    stubFetch();
    renderPanel("1wk");

    expect(screen.queryByRole("button", { name: "AI Raporu Üret" })).toBeNull();
    expect(screen.getByText(/yalnızca/)).toBeTruthy();
    expect(screen.getByText(/Haftalık \(1wk\) raporlama desteklenmiyor/)).toBeTruthy();
  });

  it("shows loading state while generation is pending", async () => {
    stubFetch({ postPending: true });
    renderPanel();

    fireEvent.click(screen.getByRole("button", { name: "AI Raporu Üret" }));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Rapor üretiliyor..." })).toBeTruthy();
    });
    expect(screen.getByText(/AI raporu üretiliyor/)).toBeTruthy();
    expect(
      (screen.getByRole("button", { name: "Rapor üretiliyor..." }) as HTMLButtonElement).disabled,
    ).toBe(true);
  });

  it("renders all report sections after successful generation", async () => {
    stubFetch({ postStatus: 201 });
    renderPanel();

    fireEvent.click(screen.getByRole("button", { name: "AI Raporu Üret" }));

    await waitFor(() => {
      expect(screen.getByText("AAPL için doğrulanmış veriyle teknik görünüm")).toBeTruthy();
    });
    for (const heading of [
      "Genel Değerlendirme",
      "Trend Analizi",
      "Momentum Analizi",
      "Volatilite Değerlendirmesi",
      "Destek ve Direnç Değerlendirmesi",
      "Olumlu Sinyaller",
      "Riskler",
      "Çelişen Sinyaller",
      "Olası Senaryolar",
      "Sonuç",
      "Veri Sınırlamaları",
    ]) {
      expect(screen.getByText(heading)).toBeTruthy();
    }
    expect(screen.getByText(/Yakın destek bölgesi/)).toBeTruthy();
    expect(screen.getAllByText(/03\.06\.2024/).length).toBeGreaterThan(0);
  });

  it("indicates when an existing report was reused", async () => {
    stubFetch({ postStatus: 200, postReused: true });
    renderPanel();

    fireEvent.click(screen.getByRole("button", { name: "AI Raporu Üret" }));

    await waitFor(() => {
      expect(screen.getByText(/mevcut rapor yeniden kullanıldı/i)).toBeTruthy();
    });
  });

  it("sends force=true when the forced regeneration option is checked", async () => {
    const { calls } = stubFetch({ postStatus: 201 });
    renderPanel();

    fireEvent.click(screen.getByLabelText(/Zorla yeniden üret/));
    fireEvent.click(screen.getByRole("button", { name: "AI Raporu Üret" }));

    await waitFor(() => {
      expect(screen.getByText("AAPL için doğrulanmış veriyle teknik görünüm")).toBeTruthy();
    });
    const postCall = calls.find((call) => call.method === "POST");
    expect(postCall).toBeTruthy();
    expect(JSON.parse(postCall?.body ?? "{}")).toEqual({ timeframe: "1d", force: true });
  });

  it("shows a Turkish error message on provider failure", async () => {
    stubFetch({ postStatus: 503 });
    renderPanel();

    fireEvent.click(screen.getByRole("button", { name: "AI Raporu Üret" }));

    await waitFor(() => {
      expect(screen.getByText(/AI raporu şu anda kullanılamıyor/)).toBeTruthy();
    });
    expect(screen.getByRole("alert")).toBeTruthy();
  });

  it("lists archived reports and opens a report detail on click", async () => {
    stubFetch({ listItems: [makeSummary()] });
    renderPanel();

    await waitFor(() => {
      expect(screen.getByText(/Toplam 1 rapor arşivlendi/)).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: /doğrulanmış veriyle teknik görünüm/ }));

    await waitFor(() => {
      expect(screen.getByText("Genel Değerlendirme")).toBeTruthy();
    });
    expect(screen.getByText(/Genel değerlendirme metni/)).toBeTruthy();
    expect(screen.getByText(/Direnç üzerinde kalıcılık/)).toBeTruthy();
  });

  it("renders model text as plain text without executing markup", async () => {
    const detail = makeDetail();
    detail.report_json.headline = "<script>alert(1)</script> başlık";
    stubFetch({ postStatus: 201, detail });
    const { container } = renderPanel();

    fireEvent.click(screen.getByRole("button", { name: "AI Raporu Üret" }));

    await waitFor(() => {
      expect(screen.getByText(/alert\(1\)/)).toBeTruthy();
    });
    expect(container.querySelector("script")).toBeNull();
  });
});
