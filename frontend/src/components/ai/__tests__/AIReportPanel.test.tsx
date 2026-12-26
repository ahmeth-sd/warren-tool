import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type {
  AIReportContentV2,
  AIReportDetail,
  AIReportSummary,
  LegacyAIReportContent,
} from "../../../api/aiReports";
import { AIReportPanel } from "../AIReportPanel";

function makeSummary(overrides: Partial<AIReportSummary> = {}): AIReportSummary {
  return {
    id: 7,
    instrument_id: 1,
    timeframe: "1d",
    as_of_bar_date: "2026-12-15",
    currency: "USD",
    headline: "AAPL için çok vadeli teknik görünüm",
    model_name: "mock-model",
    provider_name: "mock",
    prompt_version: "m4.1-report-v4",
    schema_version: "2.0.0",
    created_at: "2026-12-16T12:00:00",
    ...overrides,
  };
}

function makeV2Content(overrides: Partial<AIReportContentV2> = {}): AIReportContentV2 {
  const base: AIReportContentV2 = {
    schema_version: "2.0.0",
    language: "tr",
    as_of_bar_date: "2026-12-15",
    headline: "AAPL için çok vadeli teknik görünüm",
    executive_summary:
      "AAPL günlük tarafta zayıf görünürken haftalık ana trend olumlu yapısını koruyor. Kısa vadeli düzeltme orta vadeli trendi henüz bozmadı.",
    overall_technical_outlook: "neutral",
    time_horizon_analysis: {
      short_term: {
        outlook: "negative",
        what_we_see: "Günlük fiyat kısa vadeli ortalamaların altında işlem görüyor.",
        investor_meaning: "Kısa vadede satıcı baskısı öne çıkıyor; destek bölgeleri izlenmeli.",
        what_could_change: "Fiyatın kısa vadeli direnç bölgesi üzerinde kapanması görünümü değiştirebilir.",
      },
      medium_term: {
        outlook: "positive",
        what_we_see: "Haftalık ana trend olumlu seyrediyor, kısa vadeli zayıflık düzeltme niteliğinde.",
        investor_meaning: "Ana trend korunuyor; haftalık desteklerin korunması belirleyici olacak.",
        what_could_change: "Haftalık kapanışın önemli destek altına inmesi orta vadeli görünümü bozabilir.",
      },
      long_term: {
        outlook: "positive",
        what_we_see: "Uzun vadeli haftalık yapı yükselen ortalamanın üzerinde bulunuyor.",
        investor_meaning: "Uzun vadeli teknik eğilim olumlu; bu bir getiri garantisi değildir.",
        what_could_change: "Haftalık yapının uzun vadeli ortalama altına kalıcı inmesi görünümü değiştirebilir.",
      },
    },
    indicator_interpretation: [
      {
        timeframe: "1d",
        indicator: "rsi_14",
        value: 55,
        state: "Nötr bölge",
        meaning: "Günlük RSI alıcı ve satıcı dengesinin belirgin şekilde bozulmadığını gösteriyor.",
        consistency: "Fiyatın kısa vadeli ortalamalar altında kalmasıyla kısmen çelişiyor.",
      },
      {
        timeframe: "1wk",
        indicator: "sma_50",
        value: 210.25,
        state: "Fiyatın üzerinde",
        meaning: "Haftalık SMA 50 ana trendin destekleyici referansı olarak çalışıyor.",
        consistency: "Haftalık momentum göstergeleriyle uyumlu görünüyor.",
      },
    ],
    support_resistance_analysis: {
      summary: "Fiyat doğrulanmış destek ve direnç bölgeleri arasında hareket ediyor.",
      supports: [
        {
          timeframe: "1d",
          level: 270,
          kind: "support",
          label: "Günlük destek bölgesi",
          significance: "Fiyatın daha önce tepki verdiği doğrulanmış seviye.",
          breakout_implication: "Altında kalıcı kapanış aşağı yönlü baskıyı artırabilir.",
          distance_pct: -3,
        },
      ],
      resistances: [
        {
          timeframe: "1d",
          level: 290,
          kind: "resistance",
          label: "Günlük direnç bölgesi",
          significance: "Yukarı yönlü hareketin ilk test edeceği doğrulanmış seviye.",
          breakout_implication: "Üzerinde kalıcı kapanış olumlu senaryoyu güçlendirebilir.",
          distance_pct: 2.91,
        },
      ],
    },
    scenarios: {
      bullish: {
        name: "Olumlu teknik kırılım",
        trigger_condition: "Fiyat direnç bölgesinin üzerinde kalıcı kapanış yaparsa",
        key_level: {
          level: 290,
          kind: "resistance",
          timeframe: "1d",
          label: "Günlük direnç bölgesi",
        },
        expected_technical_behavior: "Yukarı yönlü teknik eğilim güç kazanabilir.",
        supporting_factors: ["Haftalık yapının bozulmamış olması"],
        invalidation_condition: "Fiyatın direnç bölgesinin altına geri dönmesi",
        reliability: "high",
      },
      base: {
        name: "Yatay dengenin sürmesi",
        trigger_condition: "Fiyat destek ve direnç bölgeleri arasında kaldıkça",
        key_level: {
          level: 270,
          kind: "support",
          timeframe: "1d",
          label: "Günlük destek bölgesi",
        },
        expected_technical_behavior: "Fiyat bant içinde hareket etmeye devam edebilir.",
        supporting_factors: ["Göstergelerin karışık yönlü seyretmesi"],
        invalidation_condition: "Fiyatın bölge dışında kalıcı kapanış yapması",
        reliability: "high",
      },
      bearish: {
        name: "Olumsuz teknik zayıflama",
        trigger_condition: "Fiyat destek bölgesinin altında kalıcı kapanış yaparsa",
        key_level: {
          level: 270,
          kind: "support",
          timeframe: "1d",
          label: "Günlük destek bölgesi",
        },
        expected_technical_behavior: "Aşağı yönlü baskı artabilir.",
        supporting_factors: ["Günlük yapının zayıf seyretmesi"],
        invalidation_condition: "Fiyatın destek bölgesinin üzerine yeniden dönmesi",
        reliability: "high",
      },
    },
    watchlist: [
      {
        title: "Direnç bölgesi takibi",
        detail: "Direnç üzerinde kalıcı kapanış olup olmadığı izlenmeli.",
        reference: {
          level: 290,
          kind: "resistance",
          timeframe: "1d",
          label: "Günlük direnç bölgesi",
        },
      },
      {
        title: "Haftalık trend takibi",
        detail: "Haftalık kapanışların ana trendi koruyup korumadığı izlenmeli.",
        reference: null,
      },
      {
        title: "Veri tazeliği",
        detail: "Yeni tamamlanmış barlar geldikçe rapor güncellenmeli.",
        reference: null,
      },
    ],
    data_quality: {
      last_completed_bar_date: "2026-12-15",
      report_generated_date: "2026-12-16",
      daily_last_bar_date: "2026-12-15",
      weekly_last_bar_date: "2026-12-15",
      timeframes_used: ["1d", "1wk"],
      data_source: "yfinance",
      daily_data_age_days: 1,
      weekly_data_age_days: 1,
      daily_data_sufficiency: "sufficient",
      weekly_data_sufficiency: "sufficient",
      stale: false,
      daily_stale: false,
      weekly_stale: false,
      incomplete_bars_excluded: 0,
      excluded_daily_incomplete_bars: 0,
      excluded_weekly_incomplete_bars: 0,
      weekly_history_sufficient_for_long_term: true,
      weekly_bar_count: 523,
      daily_bar_count: 1256,
      data_gap_note: null,
      warnings: [],
      notes: ["Analizde yalnızca tamamlanmış barlar kullanılmıştır."],
      model_note: "Veri kalitesi değerlendirmesi backend verileriyle uyumludur.",
    },
    limitations: null,
  };
  return { ...base, ...overrides };
}

function makeDetail(overrides: Partial<AIReportDetail> = {}, content?: Partial<AIReportContentV2>): AIReportDetail {
  return {
    ...makeSummary(),
    data_source: "yfinance",
    data_delay_note: "Veriler gün sonu (EOD) olabilir.",
    report_markdown: "# markdown",
    input_snapshot_json: { pack_version: "2.0.0", snapshot_hash: "abc" },
    report_json: makeV2Content(content),
    ...overrides,
  };
}

function makeLegacyContent(): LegacyAIReportContent {
  return {
    schema_version: "1.0.0",
    language: "tr",
    as_of_bar_date: "2024-06-03",
    headline: "AAPL için eski sürüm teknik görünüm",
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
  };
}

function makeLegacyDetail(): AIReportDetail {
  return {
    ...makeSummary({
      id: 3,
      as_of_bar_date: "2024-06-03",
      headline: "AAPL için eski sürüm teknik görünüm",
      prompt_version: "m4-report-v1",
      schema_version: "1.0.0",
      created_at: "2024-06-03T12:00:00",
    }),
    data_source: "yfinance",
    data_delay_note: "Veriler gün sonu (EOD) olabilir.",
    report_markdown: "# markdown",
    input_snapshot_json: { pack_version: "1.0.0", snapshot_hash: "legacy" },
    report_json: makeLegacyContent(),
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
  postDetail?: string;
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
        return Promise.resolve(
          jsonResponse({ detail: options.postDetail ?? "AI sağlayıcı hatası" }, status),
        );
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
    expect(screen.getByText(/çapasında günlük ve haftalık veriler/)).toBeTruthy();
    expect(screen.getByText(/Haftalık \(1wk\) grafik görünümünde ayrı rapor üretilmez/)).toBeTruthy();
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

  it("renders the M4.1 report with executive summary, horizons, scenarios, levels, and dates", async () => {
    stubFetch({ postStatus: 201 });
    renderPanel();

    fireEvent.click(screen.getByRole("button", { name: "AI Raporu Üret" }));

    await waitFor(() => {
      expect(screen.getByText("AAPL için çok vadeli teknik görünüm")).toBeTruthy();
    });
    expect(screen.getByText("Yönetici Özeti")).toBeTruthy();
    expect(screen.getByText(/AAPL günlük tarafta zayıf görünürken/)).toBeTruthy();
    expect(screen.getByText("Vade Bazlı Görünüm")).toBeTruthy();
    for (const heading of [
      "Destek ve Direnç Analizi",
      "Senaryolar",
      "İzleme Listesi",
      "Veri Kalitesi ve Sınırlamalar",
      "Olumlu Senaryo",
      "Ana Senaryo",
      "Olumsuz Senaryo",
    ]) {
      expect(screen.getByText(heading)).toBeTruthy();
    }
    expect(screen.getByText(/Kısa Vade/)).toBeTruthy();
    expect(screen.getByText(/Orta Vade/)).toBeTruthy();
    expect(screen.getByText(/Uzun Vade/)).toBeTruthy();
    expect(screen.getByText(/Günlük fiyat kısa vadeli ortalamaların altında/)).toBeTruthy();
    expect(screen.getByText(/Haftalık ana trend olumlu seyrediyor/)).toBeTruthy();
    expect(screen.getByText(/Uzun vadeli haftalık yapı yükselen/)).toBeTruthy();
    expect(screen.getAllByText(/Görünüm:/).length).toBeGreaterThanOrEqual(3);
    expect(screen.getAllByText(/Günlük destek bölgesi/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Günlük direnç bölgesi/).length).toBeGreaterThan(0);
    expect(screen.getByText(/%-3,00/)).toBeTruthy();
    expect(screen.getByText(/%\+2,91/)).toBeTruthy();
    expect(screen.getAllByText(/15\.12\.2026/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/16\.12\.2026/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Yüksek güvenilirlik/).length).toBeGreaterThan(0);
  });

  it("renders indicator values inside a collapsible section", async () => {
    stubFetch({ postStatus: 201 });
    const { container } = renderPanel();

    fireEvent.click(screen.getByRole("button", { name: "AI Raporu Üret" }));

    await waitFor(() => {
      expect(screen.getByText("Gösterge Yorumları (2)")).toBeTruthy();
    });
    const details = container.querySelector("details");
    expect(details).not.toBeNull();
    expect(screen.getByText(/RSI 14/)).toBeTruthy();
    expect(screen.getByText("55,00")).toBeTruthy();
    expect(screen.getByText("Nötr bölge")).toBeTruthy();
  });

  it("renders prominent stale and data-gap warnings", async () => {
    const detail = makeDetail({}, {
      limitations: "Veri gecikmiş olduğu için yorumlar güncel piyasa hareketlerini içermez.",
    });
    const content = detail.report_json as AIReportContentV2;
    content.data_quality = {
      ...content.data_quality,
      last_completed_bar_date: "2026-12-10",
      daily_last_bar_date: "2026-12-10",
      daily_data_age_days: 6,
      stale: true,
      daily_stale: true,
      data_gap_note:
        "Bu rapor 16 Aralık 2026 tarihinde oluşturulmuştur ancak son tamamlanmış günlük piyasa verisi 10 Aralık 2026 tarihine aittir.",
      warnings: ["stale_daily_data"],
    };
    stubFetch({ postStatus: 201, detail });
    renderPanel();

    fireEvent.click(screen.getByRole("button", { name: "AI Raporu Üret" }));

    await waitFor(() => {
      expect(screen.getByText(/Veri güncel değil/)).toBeTruthy();
    });
    expect(screen.getAllByText(/10 Aralık 2026/).length).toBeGreaterThan(0);
    expect(screen.getByText(/Günlük veri yaşı: 6 gün/)).toBeTruthy();
    expect(screen.getAllByText(/Veri tarihi \/ rapor tarihi farkı/).length).toBeGreaterThan(0);
  });

  it("renders missing weekly data as insufficient long-term view", async () => {
    const detail = makeDetail(
      {},
      {
        time_horizon_analysis: {
          short_term: makeV2Content().time_horizon_analysis.short_term,
          medium_term: {
            outlook: "insufficient_data",
            what_we_see: "Orta vadeli teknik görünüm için yeterli haftalık veri bulunmuyor.",
            investor_meaning: "Bu nedenle orta vadeli yön için güvenilir yorum yapılamıyor.",
            what_could_change: "Haftalık veri eklendiğinde değerlendirme yenilenebilir.",
          },
          long_term: {
            outlook: "insufficient_data",
            what_we_see: "Uzun vadeli teknik görünüm için yeterli tarihsel veri bulunmuyor.",
            investor_meaning: "Bu nedenle uzun vadeli yön için güvenilir yorum yapılamıyor.",
            what_could_change: "Daha uzun haftalık geçmiş oluştuğunda değerlendirme yenilenebilir.",
          },
        },
      },
    );
    const content = detail.report_json as AIReportContentV2;
    content.data_quality = {
      ...content.data_quality,
      weekly_last_bar_date: null,
      timeframes_used: ["1d"],
      weekly_data_age_days: null,
      weekly_data_sufficiency: null,
      weekly_history_sufficient_for_long_term: false,
      weekly_bar_count: null,
      warnings: ["weekly_data_unavailable", "insufficient_weekly_history_for_long_term"],
    };
    stubFetch({ postStatus: 201, detail });
    renderPanel();

    fireEvent.click(screen.getByRole("button", { name: "AI Raporu Üret" }));

    await waitFor(() => {
      expect(screen.getByText(/Haftalık \(1wk\) veri bulunmuyor/)).toBeTruthy();
    });
    expect(screen.getAllByText("Veri yetersiz").length).toBeGreaterThanOrEqual(2);
    expect(
      screen.getByText(/eksik veri günlük verilerden türetilmez/),
    ).toBeTruthy();
    expect(screen.getByText(/Uzun vadeli teknik görünüm için yeterli tarihsel veri bulunmuyor/)).toBeTruthy();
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
      expect(screen.getByText("AAPL için çok vadeli teknik görünüm")).toBeTruthy();
    });
    const postCall = calls.find((call) => call.method === "POST");
    expect(postCall).toBeTruthy();
    expect(JSON.parse(postCall?.body ?? "{}")).toEqual({ timeframe: "1d", force: true });
  });

  it("shows the backend provider failure category on 503", async () => {
    stubFetch({
      postStatus: 503,
      postDetail: "AI sağlayıcı istek limiti aşıldı; lütfen biraz sonra tekrar deneyin.",
    });
    renderPanel();

    fireEvent.click(screen.getByRole("button", { name: "AI Raporu Üret" }));

    await waitFor(() => {
      expect(screen.getByText(/istek limiti aşıldı/)).toBeTruthy();
    });
    expect(screen.getByRole("alert")).toBeTruthy();
  });

  it("shows the backend validation/provider detail on 502", async () => {
    stubFetch({
      postStatus: 502,
      postDetail: "AI yanıtı doğrulanamadı; lütfen raporu yeniden üretin.",
    });
    renderPanel();

    fireEvent.click(screen.getByRole("button", { name: "AI Raporu Üret" }));

    await waitFor(() => {
      expect(screen.getByText(/AI yanıtı doğrulanamadı/)).toBeTruthy();
    });
  });

  it("lists archived reports and opens a v2 report detail on click", async () => {
    stubFetch({ listItems: [makeSummary()] });
    renderPanel();

    await waitFor(() => {
      expect(screen.getByText(/Toplam 1 rapor arşivlendi/)).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: /çok vadeli teknik görünüm/ }));

    await waitFor(() => {
      expect(screen.getByText("Yönetici Özeti")).toBeTruthy();
    });
    expect(screen.getByText(/AAPL günlük tarafta zayıf görünürken/)).toBeTruthy();
    expect(screen.getByText(/Olumlu teknik kırılım/)).toBeTruthy();
  });

  it("keeps legacy v1 reports readable in the archive", async () => {
    const legacy = makeLegacyDetail();
    stubFetch({
      listItems: [
        makeSummary({
          id: legacy.id,
          as_of_bar_date: legacy.as_of_bar_date,
          headline: legacy.headline,
          prompt_version: legacy.prompt_version,
          schema_version: legacy.schema_version,
          created_at: legacy.created_at,
        }),
      ],
      detail: legacy,
    });
    renderPanel();

    await waitFor(() => {
      expect(screen.getByText(/Toplam 1 rapor arşivlendi/)).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: /eski sürüm teknik görünüm/ }));

    await waitFor(() => {
      expect(screen.getByText("Eski rapor biçimi (v1.0.0)")).toBeTruthy();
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
    expect(screen.getByText(/Direnç üzerinde kalıcılık/)).toBeTruthy();
    expect(screen.getAllByText(/03\.06\.2024/).length).toBeGreaterThan(0);
  });

  it("renders model text as plain text without executing markup", async () => {
    const detail = makeDetail({ headline: "<script>alert(1)</script> başlık" }, {
      headline: "<script>alert(1)</script> başlık",
    });
    stubFetch({ postStatus: 201, detail });
    const { container } = renderPanel();

    fireEvent.click(screen.getByRole("button", { name: "AI Raporu Üret" }));

    await waitFor(() => {
      expect(screen.getByText(/alert\(1\)/)).toBeTruthy();
    });
    expect(container.querySelector("script")).toBeNull();
  });
});
