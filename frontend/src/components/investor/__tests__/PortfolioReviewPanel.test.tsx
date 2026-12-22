import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../../api/client";
import {
  portfolioReviewErrorMessage,
  type PortfolioReviewDetail,
  type PortfolioReviewPreview,
  type PortfolioReviewReportContent,
} from "../../../api/portfolioReviews";
import { PortfolioReviewPanel } from "../PortfolioReviewPanel";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

interface RecordedRequest {
  method: string;
  path: string;
  body: Record<string, unknown> | null;
}

interface MockState {
  reports: PortfolioReviewDetail[];
  requests: RecordedRequest[];
  nextId: number;
  staleGenerate: boolean;
}

function makeContent(overrides: Partial<PortfolioReviewReportContent> = {}): PortfolioReviewReportContent {
  return {
    schema_version: "1.0.0",
    language: "tr",
    headline: "USD portföy ve yatırımcı bağlamı değerlendirmesi",
    executive_summary:
      "Onaylanan bağlamda portföy dağılımı ve açık karar özetleri birlikte değerlendirildi. Bu metin yatırım tavsiyesi değildir.",
    portfolio_observations:
      "Portföy dağılımı yalnızca raporlama para birimi bazındaki oranlar ve getiri yüzdesiyle sınırlı olarak değerlendirildi.",
    profile_considerations:
      "Kayıtlı profilde risk toleransı orta, yatırım ufku uzun ve likidite ihtiyacı düşük düzeyinde tanımlı.",
    decision_context:
      "Açık karar kaydı bulunmuyor; bu nedenle karar gerekçeleri değerlendirmeye dahil edilmedi.",
    information_gaps: ["Mutlak portföy tutarları bağlama dahil edilmedi."],
    limitations: "Bu değerlendirme yalnızca onaylanan bağlamla sınırlıdır.",
    ...overrides,
  };
}

function makePreview(body: Record<string, unknown>): PortfolioReviewPreview {
  const currency = String(body.reporting_currency ?? "TRY");
  const includeAbsolute = Boolean(body.include_absolute_amounts);
  const optionalFields = Array.isArray(body.included_optional_fields)
    ? body.included_optional_fields.map(String)
    : [];
  return {
    reporting_currency: currency as PortfolioReviewPreview["reporting_currency"],
    include_absolute_amounts: includeAbsolute,
    included_optional_fields: optionalFields as PortfolioReviewPreview["included_optional_fields"],
    included_fields: [
      "portfolio.allocation_by_asset",
      "profile.risk_tolerance",
      ...(includeAbsolute ? ["portfolio.absolute_amounts"] : []),
      ...optionalFields,
    ],
    excluded_fields: [
      "accounts.name",
      "accounts.broker",
      ...(includeAbsolute ? [] : ["portfolio.absolute_amounts"]),
    ],
    payload_hash: "a".repeat(64),
    payload: {
      payload_version: "1.0.0",
      reporting_currency: currency,
      options: {
        include_absolute_amounts: includeAbsolute,
        included_optional_fields: optionalFields,
      },
      portfolio: { allocation_by_asset: [{ label: "AAPL", percentage: 100 }] },
      profile: { risk_tolerance: "moderate" },
      decisions: [],
      decisions_total_open: 0,
      decisions_truncated: false,
    },
    profile_revision_id: 1,
    decision_revision_ids: [],
    decisions_truncated: false,
    decisions_total_open: 0,
  };
}

function makeDetail(id: number, overrides: Partial<PortfolioReviewDetail> = {}): PortfolioReviewDetail {
  return {
    id,
    reporting_currency: "USD",
    headline: "USD portföy ve yatırımcı bağlamı değerlendirmesi",
    provider_name: "mock",
    model_name: "mock-model",
    prompt_version: "m9.2-portfolio-review-v1",
    schema_version: "1.0.0",
    consent_confirmed_at: "2026-12-21T12:00:00",
    created_at: "2026-12-21T12:00:00",
    profile_revision_id: 1,
    decision_revision_ids: [],
    included_optional_fields: [],
    include_absolute_amounts: false,
    payload_hash: "a".repeat(64),
    input_snapshot_json: { reporting_currency: "USD", portfolio: {} },
    report_json: makeContent(),
    report_markdown: "# Portföy ve Yatırımcı Profili AI Değerlendirmesi\n\nYatırım riski uyarısı",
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
    state.requests.push({ method, path, body: parsedBody });

    if (path === "/api/portfolio/reviews" && method === "GET") {
      return jsonResponse({ items: state.reports, total: state.reports.length });
    }
    if (path === "/api/portfolio/reviews/preview" && method === "POST") {
      return jsonResponse(makePreview(parsedBody ?? {}));
    }
    if (path === "/api/portfolio/reviews" && method === "POST") {
      if (state.staleGenerate) {
        return jsonResponse(
          { detail: "Önizlenen bağlam güncel değil veya payload_hash eşleşmiyor." },
          409,
        );
      }
      const body = parsedBody ?? {};
      const preview = makePreview(body);
      const id = state.nextId++;
      const created = makeDetail(id, {
        reporting_currency: preview.reporting_currency,
        included_optional_fields: preview.included_optional_fields,
        include_absolute_amounts: preview.include_absolute_amounts,
        payload_hash: preview.payload_hash,
        input_snapshot_json: preview.payload,
      });
      state.reports = [created, ...state.reports];
      return jsonResponse({ report: created, reused: false }, 201);
    }
    const detailMatch = /^\/api\/portfolio\/reviews\/(\d+)$/.exec(path);
    if (detailMatch?.[1] && method === "GET") {
      const id = Number(detailMatch[1]);
      const found = state.reports.find((item) => item.id === id);
      return found ? jsonResponse(found) : jsonResponse({ detail: "Bulunamadı" }, 404);
    }
    if (detailMatch?.[1] && method === "DELETE") {
      const id = Number(detailMatch[1]);
      state.reports = state.reports.filter((item) => item.id !== id);
      return new Response(null, { status: 204 });
    }
    return jsonResponse({ detail: "Bulunamadı" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderPanel() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <PortfolioReviewPanel />
    </QueryClientProvider>,
  );
}

describe("PortfolioReviewPanel", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("previews minimized payload, requires explicit consent and generates a review", async () => {
    const state: MockState = { reports: [], requests: [], nextId: 10, staleGenerate: false };
    installFetch(state);
    renderPanel();

    expect(await screen.findByTestId("portfolio-review-empty-state")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Değerlendirme Para Birimi"), {
      target: { value: "USD" },
    });
    fireEvent.click(screen.getByLabelText("Mutlak portföy tutarlarını dahil et"));
    fireEvent.click(screen.getByLabelText("Karar gerekçelerini dahil et"));
    fireEvent.click(screen.getByRole("button", { name: "Önizlemeyi Getir" }));

    const previewCard = await screen.findByTestId("portfolio-review-preview");
    expect(previewCard).toHaveTextContent("Payload hash:");
    expect(previewCard).toHaveTextContent("USD");
    expect(previewCard).toHaveTextContent("Mutlak tutarlar: dahil");
    expect(screen.getByTestId("portfolio-review-payload")).toHaveTextContent(
      '"include_absolute_amounts": true',
    );
    expect(screen.getByTestId("portfolio-review-payload")).toHaveTextContent('"thesis"');
    expect(
      screen.getByRole("button", { name: "Onayla ve Değerlendirmeyi Üret" }),
    ).toBeDisabled();

    const previewRequest = state.requests.find(
      (request) =>
        request.method === "POST" && request.path === "/api/portfolio/reviews/preview",
    );
    expect(previewRequest?.body).toEqual({
      reporting_currency: "USD",
      include_absolute_amounts: true,
      included_optional_fields: ["thesis"],
    });

    fireEvent.click(
      screen.getByLabelText("Bu bağlamın yapay zeka sağlayıcısına gönderilmesini onaylıyorum"),
    );
    const generateButton = screen.getByRole("button", {
      name: "Onayla ve Değerlendirmeyi Üret",
    });
    expect(generateButton).toBeEnabled();
    fireEvent.click(generateButton);

    expect(
      await screen.findByText("Değerlendirme oluşturuldu ve onaylanan bağlam arşivlendi."),
    ).toBeInTheDocument();
    const generateRequest = state.requests.find(
      (request) => request.method === "POST" && request.path === "/api/portfolio/reviews",
    );
    expect(generateRequest?.body).toEqual({
      reporting_currency: "USD",
      include_absolute_amounts: true,
      included_optional_fields: ["thesis"],
      consent: true,
      payload_hash: "a".repeat(64),
      force: false,
    });

    const row = await screen.findByTestId("portfolio-review-row-10");
    expect(row).toHaveTextContent("USD portföy ve yatırımcı bağlamı değerlendirmesi");
    expect(await screen.findByTestId("portfolio-review-detail")).toHaveTextContent(
      "Onaylanan bağlam (JSON)",
    );
    expect(screen.getByTestId("portfolio-review-approved-payload")).toHaveTextContent(
      '"reporting_currency": "USD"',
    );
  });

  it("clears a prepared preview when privacy selections change", async () => {
    const state: MockState = { reports: [], requests: [], nextId: 20, staleGenerate: false };
    installFetch(state);
    renderPanel();

    await screen.findByTestId("portfolio-review-empty-state");
    fireEvent.click(screen.getByRole("button", { name: "Önizlemeyi Getir" }));
    expect(await screen.findByTestId("portfolio-review-preview")).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText("Profil hedeflerini dahil et"));
    await waitFor(() => {
      expect(screen.queryByTestId("portfolio-review-preview")).not.toBeInTheDocument();
    });
  });

  it("shows archive detail and permanently deletes after confirmation", async () => {
    const existing = makeDetail(5, {
      report_json: makeContent({ headline: "Mevcut portföy değerlendirmesi" }),
    });
    const state: MockState = {
      reports: [existing],
      requests: [],
      nextId: 30,
      staleGenerate: false,
    };
    installFetch(state);
    renderPanel();

    const row = await screen.findByTestId("portfolio-review-row-5");
    fireEvent.click(within(row).getByRole("button", { name: "Değerlendirmeyi Görüntüle" }));
    const detail = await screen.findByTestId("portfolio-review-detail");
    expect(detail).toHaveTextContent("Mevcut portföy değerlendirmesi");
    expect(detail).toHaveTextContent("Onay: 21.12.2026 12:00 (UTC)");

    fireEvent.click(within(detail).getByRole("button", { name: "Değerlendirmeyi Sil" }));
    expect(screen.getByRole("alertdialog")).toHaveTextContent("kalıcı olarak silinecek");
    fireEvent.click(screen.getByRole("button", { name: "Silmeyi Onayla" }));

    expect(
      await screen.findByText(
        "Değerlendirme, onaylanan bağlam ve rapor kalıcı olarak silindi.",
      ),
    ).toBeInTheDocument();
    expect(
      state.requests.some(
        (request) =>
          request.method === "DELETE" && request.path === "/api/portfolio/reviews/5",
      ),
    ).toBe(true);
    await waitFor(() => {
      expect(screen.getByTestId("portfolio-review-empty-state")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("portfolio-review-detail")).not.toBeInTheDocument();
  });

  it("shows a conflict error and invalidates consent when the preview hash is stale", async () => {
    const state: MockState = { reports: [], requests: [], nextId: 40, staleGenerate: true };
    installFetch(state);
    renderPanel();

    await screen.findByTestId("portfolio-review-empty-state");
    fireEvent.click(screen.getByRole("button", { name: "Önizlemeyi Getir" }));
    await screen.findByTestId("portfolio-review-preview");
    fireEvent.click(
      screen.getByLabelText("Bu bağlamın yapay zeka sağlayıcısına gönderilmesini onaylıyorum"),
    );
    fireEvent.click(screen.getByRole("button", { name: "Onayla ve Değerlendirmeyi Üret" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Önizlenen bağlam güncel değil veya payload_hash eşleşmiyor.",
    );
    expect(screen.queryByTestId("portfolio-review-preview")).not.toBeInTheDocument();
    expect(state.reports).toHaveLength(0);
  });

  it("surfaces backend error categories without losing the detail", () => {
    expect(
      portfolioReviewErrorMessage(
        new ApiError(
          "hata",
          503,
          "AI sağlayıcı istek limiti aşıldı; lütfen biraz sonra tekrar deneyin.",
        ),
      ),
    ).toContain("istek limiti aşıldı");
    expect(
      portfolioReviewErrorMessage(
        new ApiError("hata", 504, "AI sağlayıcı zaman aşımına uğradı."),
      ),
    ).toContain("zaman aşımı");
    expect(
      portfolioReviewErrorMessage(
        new ApiError("hata", 502, "AI sağlayıcısı geçici olarak kullanılamıyor (HTTP 503)."),
      ),
    ).toContain("geçici olarak kullanılamıyor");
    expect(
      portfolioReviewErrorMessage(new ApiError("hata", 500, "Portföy değerlendirmesi kaydedilemedi.")),
    ).toContain("kaydedilemedi");
  });
});
