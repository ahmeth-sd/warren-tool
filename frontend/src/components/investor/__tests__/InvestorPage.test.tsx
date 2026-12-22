import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { InstrumentSummary } from "../../../api/instruments";
import type {
  ContextualPrompt,
  DecisionDetail,
  DecisionRevision,
  InvestorProfile,
} from "../../../api/investor";
import { makeInstrumentSummary } from "../../../test/portfolioFixtures";
import { InvestorPage } from "../InvestorPage";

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
  profile: InvestorProfile | null;
  revisions: InvestorProfile[];
  decisions: DecisionDetail[];
  prompt: ContextualPrompt | null;
  promptsEnabled: boolean;
  instruments: InstrumentSummary[];
  requests: RecordedRequest[];
  nextId: number;
}

function makeProfile(overrides: Partial<InvestorProfile> = {}): InvestorProfile {
  return {
    id: 1,
    version_no: 1,
    risk_tolerance: "moderate",
    investment_horizon: "long",
    liquidity_need: "low",
    objectives: "Uzun vadeli reel getiri",
    constraints: "Kısa vadede nakde ihtiyaç yok",
    change_source: "manual_edit",
    change_note: null,
    created_at: "2026-12-21T10:00:00",
    ...overrides,
  };
}

function makeDecisionRevision(
  decisionId: number,
  overrides: Partial<DecisionRevision> = {},
): DecisionRevision {
  return {
    id: 1,
    decision_id: decisionId,
    version_no: 1,
    thesis: "İlk gerekçe",
    expectation: "Beklenti",
    review_date: "2026-12-20",
    change_type: "initial",
    change_reason: null,
    created_at: "2026-12-21T10:00:00",
    ...overrides,
  };
}

function makeDecision(overrides: Partial<DecisionDetail> = {}): DecisionDetail {
  const id = overrides.id ?? 10;
  const revision = makeDecisionRevision(id);
  return {
    id,
    instrument_id: 1,
    manual_asset_id: null,
    target_kind: "instrument",
    target_label: "AAPL (Apple Inc.)",
    status: "open",
    thesis: revision.thesis,
    expectation: revision.expectation,
    review_date: revision.review_date,
    version_no: 1,
    change_type: "initial",
    change_reason: null,
    created_at: "2026-12-21T10:00:00",
    updated_at: "2026-12-21T10:00:00",
    revisions: [revision],
    ...overrides,
  };
}

function makePrompt(overrides: Partial<ContextualPrompt> = {}): ContextualPrompt {
  return {
    prompt_type: "new_position_rationale",
    target_key: "instrument:1",
    condition_fingerprint: "a".repeat(64),
    title: "Karar gerekçesi eklemek ister misiniz?",
    message: "'AAPL (Apple Inc.)' pozisyonunuz için açık bir karar kaydı yok.",
    target_kind: "instrument",
    target_label: "AAPL (Apple Inc.)",
    decision: null,
    ...overrides,
  };
}

function createState(overrides: Partial<MockState> = {}): MockState {
  const profile = makeProfile();
  return {
    profile,
    revisions: [profile],
    decisions: [],
    prompt: null,
    promptsEnabled: true,
    instruments: [makeInstrumentSummary()],
    requests: [],
    nextId: 50,
    ...overrides,
  };
}

function stripRevisions(decision: DecisionDetail): Omit<DecisionDetail, "revisions"> {
  const copy: Partial<DecisionDetail> = { ...decision };
  delete copy.revisions;
  return copy as Omit<DecisionDetail, "revisions">;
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

    if (path === "/api/instruments" && method === "GET") {
      return jsonResponse(state.instruments);
    }
    if (path === "/api/portfolio/manual-assets" && method === "GET") {
      return jsonResponse([]);
    }
    if (path === "/api/investor/profile" && method === "GET") {
      return jsonResponse(state.profile);
    }
    if (path === "/api/investor/profile" && method === "PUT") {
      const body = parsedBody ?? {};
      const versionNo = (state.revisions[0]?.version_no ?? 0) + 1;
      const created = makeProfile({
        id: versionNo,
        version_no: versionNo,
        risk_tolerance: body.risk_tolerance as InvestorProfile["risk_tolerance"],
        investment_horizon: body.investment_horizon as InvestorProfile["investment_horizon"],
        liquidity_need: body.liquidity_need as InvestorProfile["liquidity_need"],
        objectives: (body.objectives as string | null) ?? null,
        constraints: (body.constraints as string | null) ?? null,
        change_source: body.change_source as InvestorProfile["change_source"],
        change_note: (body.change_note as string | null) ?? null,
      });
      state.profile = created;
      state.revisions = [created, ...state.revisions];
      return jsonResponse(created);
    }
    if (path === "/api/investor/profile/revisions" && method === "GET") {
      return jsonResponse(state.revisions);
    }
    if (path === "/api/investor/decisions" && method === "GET") {
      return jsonResponse(state.decisions.map(stripRevisions));
    }
    if (path === "/api/investor/decisions" && method === "POST") {
      const body = parsedBody ?? {};
      const id = state.nextId++;
      const instrumentId = body.instrument_id == null ? null : Number(body.instrument_id);
      const revision = makeDecisionRevision(id, {
        thesis: String(body.thesis),
        expectation: body.expectation == null ? null : String(body.expectation),
        review_date: body.review_date == null ? null : String(body.review_date),
      });
      const created: DecisionDetail = makeDecision({
        id,
        instrument_id: instrumentId,
        manual_asset_id:
          body.manual_asset_id == null ? null : Number(body.manual_asset_id),
        target_kind: instrumentId != null ? "instrument" : "portfolio",
        target_label:
          instrumentId != null ? "AAPL (Apple Inc.)" : "Portföy düzeyi",
        thesis: revision.thesis,
        expectation: revision.expectation,
        review_date: revision.review_date,
        version_no: 1,
        change_type: "initial",
        revisions: [revision],
      });
      state.decisions = [created, ...state.decisions];
      return jsonResponse(created, 201);
    }
    const decisionMatch = /^\/api\/investor\/decisions\/(\d+)$/.exec(path);
    if (decisionMatch?.[1] && method === "GET") {
      const id = Number(decisionMatch[1]);
      const found = state.decisions.find((item) => item.id === id);
      return found ? jsonResponse(found) : jsonResponse({ detail: "Bulunamadı" }, 404);
    }
    if (decisionMatch?.[1] && method === "PATCH") {
      const id = Number(decisionMatch[1]);
      const existing = state.decisions.find((item) => item.id === id);
      if (!existing) {
        return jsonResponse({ detail: "Bulunamadı" }, 404);
      }
      if (existing.status === "closed") {
        return jsonResponse({ detail: "Kapalı karar güncellenemez." }, 409);
      }
      const body = parsedBody ?? {};
      const revision = makeDecisionRevision(id, {
        id: existing.revisions.length + 1,
        version_no: existing.version_no + 1,
        thesis: String(body.thesis ?? existing.thesis),
        expectation:
          body.expectation === undefined
            ? existing.expectation
            : body.expectation == null
              ? null
              : String(body.expectation),
        review_date:
          body.review_date === undefined
            ? existing.review_date
            : body.review_date == null
              ? null
              : String(body.review_date),
        change_type: body.change_type as DecisionRevision["change_type"],
        change_reason: String(body.change_reason),
      });
      const updated: DecisionDetail = {
        ...existing,
        thesis: revision.thesis,
        expectation: revision.expectation,
        review_date: revision.review_date,
        version_no: revision.version_no,
        change_type: revision.change_type,
        change_reason: revision.change_reason,
        revisions: [...existing.revisions, revision],
      };
      state.decisions = state.decisions.map((item) => (item.id === id ? updated : item));
      return jsonResponse(updated);
    }
    const closeMatch = /^\/api\/investor\/decisions\/(\d+)\/close$/.exec(path);
    if (closeMatch?.[1] && method === "POST") {
      const id = Number(closeMatch[1]);
      const existing = state.decisions.find((item) => item.id === id);
      if (!existing) {
        return jsonResponse({ detail: "Bulunamadı" }, 404);
      }
      if (existing.status === "closed") {
        return jsonResponse({ detail: "Karar kaydı zaten kapalı." }, 409);
      }
      const body = parsedBody ?? {};
      const revision = makeDecisionRevision(id, {
        id: existing.revisions.length + 1,
        version_no: existing.version_no + 1,
        thesis: existing.thesis,
        expectation: existing.expectation,
        review_date: existing.review_date,
        change_type: "closed",
        change_reason:
          body.change_reason == null ? null : String(body.change_reason),
      });
      const updated: DecisionDetail = {
        ...existing,
        status: "closed",
        version_no: revision.version_no,
        change_type: "closed",
        change_reason: revision.change_reason,
        revisions: [...existing.revisions, revision],
      };
      state.decisions = state.decisions.map((item) => (item.id === id ? updated : item));
      return jsonResponse(updated);
    }
    if (path === "/api/investor/prompts" && method === "GET") {
      return jsonResponse(state.promptsEnabled ? state.prompt : null);
    }
    if (path === "/api/investor/prompts/snooze" && method === "POST") {
      const body = parsedBody ?? {};
      if (body.condition_fingerprint !== state.prompt?.condition_fingerprint) {
        return jsonResponse({ detail: "Koşul değişti." }, 409);
      }
      state.prompt = null;
      return jsonResponse({
        prompt_type: body.prompt_type,
        target_key: body.target_key,
        condition_fingerprint: body.condition_fingerprint,
        action: "snoozed",
        snoozed_until: "2026-12-28T10:00:00",
      });
    }
    if (path === "/api/investor/prompts/dismiss" && method === "POST") {
      const body = parsedBody ?? {};
      if (body.condition_fingerprint !== state.prompt?.condition_fingerprint) {
        return jsonResponse({ detail: "Koşul değişti." }, 409);
      }
      state.prompt = null;
      return jsonResponse({
        prompt_type: body.prompt_type,
        target_key: body.target_key,
        condition_fingerprint: body.condition_fingerprint,
        action: "dismissed",
        snoozed_until: null,
      });
    }
    if (path === "/api/investor/preferences" && method === "GET") {
      return jsonResponse({ contextual_prompts_enabled: state.promptsEnabled });
    }
    if (path === "/api/investor/preferences" && method === "PUT") {
      const body = parsedBody ?? {};
      state.promptsEnabled = Boolean(body.contextual_prompts_enabled);
      return jsonResponse({ contextual_prompts_enabled: state.promptsEnabled });
    }
    if (path === "/api/portfolio/reviews" && method === "GET") {
      return jsonResponse({ items: [], total: 0 });
    }
    return jsonResponse({ detail: "Bulunamadı" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderInvestorPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <InvestorPage />
    </QueryClientProvider>,
  );
}

describe("InvestorPage", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows loading and then empty states without a profile or decisions", async () => {
    const state = createState({ profile: null, revisions: [], decisions: [], prompt: null });
    installFetch(state);

    renderInvestorPage();

    expect(await screen.findByTestId("investor-page")).toBeInTheDocument();
    expect(await screen.findByTestId("profile-empty-state")).toHaveTextContent(
      "Henüz yatırımcı profili kaydedilmedi",
    );
    expect(await screen.findByTestId("decisions-empty-state")).toHaveTextContent(
      "Henüz karar kaydı yok",
    );
    expect(await screen.findByTestId("portfolio-review-panel")).toBeInTheDocument();
    expect(await screen.findByTestId("portfolio-review-empty-state")).toHaveTextContent(
      "Henüz onaylı bir AI değerlendirmesi yok",
    );
    expect(screen.queryByTestId("contextual-prompt-card")).not.toBeInTheDocument();
  });

  it("saves manual and self-assessment profile revisions and shows history", async () => {
    const state = createState();
    installFetch(state);
    renderInvestorPage();

    await screen.findByText("Uzun vadeli reel getiri");
    fireEvent.click(screen.getByRole("button", { name: "Profili Düzenle" }));
    fireEvent.change(screen.getByLabelText("Risk Toleransı"), {
      target: { value: "high" },
    });
    fireEvent.change(screen.getByLabelText("Hedefler"), {
      target: { value: "Emeklilik birikimi" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Profili Kaydet" }));

    expect(await screen.findByText("Profil güncellendi (sürüm 2).")).toBeInTheDocument();
    const profilePuts = state.requests.filter(
      (request) => request.method === "PUT" && request.path === "/api/investor/profile",
    );
    expect(profilePuts).toHaveLength(1);
    expect(profilePuts[0]?.body).toMatchObject({
      risk_tolerance: "high",
      investment_horizon: "long",
      liquidity_need: "low",
      objectives: "Emeklilik birikimi",
      change_source: "manual_edit",
    });
    expect(screen.getByTestId("profile-history")).toHaveTextContent("Profil Geçmişi (2)");
    expect(screen.getByTestId("profile-revision-1")).toHaveTextContent("Sürüm 1");

    fireEvent.click(
      screen.getByRole("button", { name: "Kısa Değerlendirmeyle Güncelle" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Profili Kaydet" }));
    expect(await screen.findByText("Profil güncellendi (sürüm 3).")).toBeInTheDocument();
    const secondPut = state.requests.filter(
      (request) => request.method === "PUT" && request.path === "/api/investor/profile",
    )[1];
    expect(secondPut?.body).toMatchObject({ change_source: "self_assessment" });
  });

  it("snoozes and dismisses the contextual prompt and toggles preferences", async () => {
    const state = createState({ prompt: makePrompt() });
    installFetch(state);
    renderInvestorPage();

    const card = await screen.findByTestId("contextual-prompt-card");
    expect(card).toHaveTextContent("Karar gerekçesi eklemek ister misiniz?");
    fireEvent.click(within(card).getByRole("button", { name: "Şimdi değil" }));
    await waitFor(() => {
      expect(screen.queryByTestId("contextual-prompt-card")).not.toBeInTheDocument();
    });
    expect(
      state.requests.some(
        (request) =>
          request.method === "POST" &&
          request.path === "/api/investor/prompts/snooze" &&
          request.body?.condition_fingerprint === "a".repeat(64),
      ),
    ).toBe(true);

    fireEvent.click(screen.getByRole("checkbox", { name: "Bağlamsal soruları göster" }));
    expect(await screen.findByTestId("decisions-empty-state")).toBeInTheDocument();
    const preferencePut = state.requests.find(
      (request) =>
        request.method === "PUT" && request.path === "/api/investor/preferences",
    );
    expect(preferencePut?.body).toEqual({ contextual_prompts_enabled: false });
  });

  it("dismisses a visible prompt", async () => {
    const state = createState({ prompt: makePrompt() });
    installFetch(state);
    renderInvestorPage();

    const card = await screen.findByTestId("contextual-prompt-card");
    fireEvent.click(within(card).getByRole("button", { name: "Gerek yok" }));
    await waitFor(() => {
      expect(screen.queryByTestId("contextual-prompt-card")).not.toBeInTheDocument();
    });
    expect(
      state.requests.some(
        (request) =>
          request.method === "POST" && request.path === "/api/investor/prompts/dismiss",
      ),
    ).toBe(true);
  });

  it("creates, updates, shows history and closes a decision", async () => {
    const state = createState();
    installFetch(state);
    renderInvestorPage();

    await screen.findByTestId("decisions-empty-state");
    fireEvent.click(screen.getByRole("button", { name: "Yeni Karar Kaydı" }));
    fireEvent.change(screen.getByLabelText("Hedef"), { target: { value: "instrument:1" } });
    fireEvent.change(screen.getByLabelText("Gerekçe"), {
      target: { value: "İlk gerekçe" },
    });
    fireEvent.change(screen.getByLabelText("Beklenti (opsiyonel)"), {
      target: { value: "Beklenti" },
    });
    fireEvent.change(screen.getByLabelText("Gözden Geçirme Tarihi (opsiyonel)"), {
      target: { value: "2026-12-20" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Kararı Kaydet" }));

    expect(await screen.findByText(/Karar kaydı oluşturuldu/)).toBeInTheDocument();
    const createdRequest = state.requests.find(
      (request) => request.method === "POST" && request.path === "/api/investor/decisions",
    );
    expect(createdRequest?.body).toMatchObject({
      instrument_id: 1,
      manual_asset_id: null,
      thesis: "İlk gerekçe",
      review_date: "2026-12-20",
    });
    const row = await screen.findByTestId("decision-row-50");
    expect(row).toHaveTextContent("AAPL (Apple Inc.)");

    fireEvent.click(within(row).getByRole("button", { name: "Görüşü Güncelle" }));
    fireEvent.change(within(row).getByLabelText("Gerekçe"), {
      target: { value: "Güncel gerekçe" },
    });
    fireEvent.change(within(row).getByLabelText("Değişiklik Nedeni (zorunlu)"), {
      target: { value: "Yeni bilgi" },
    });
    fireEvent.change(within(row).getByLabelText("Değişiklik Türü"), {
      target: { value: "view_changed" },
    });
    fireEvent.click(within(row).getByRole("button", { name: "Değişikliği Kaydet" }));
    expect(await screen.findByText(/Karar güncellendi \(sürüm 2\)/)).toBeInTheDocument();
    const patchRequest = state.requests.find(
      (request) =>
        request.method === "PATCH" && request.path === "/api/investor/decisions/50",
    );
    expect(patchRequest?.body).toMatchObject({
      thesis: "Güncel gerekçe",
      change_type: "view_changed",
      change_reason: "Yeni bilgi",
    });

    const updatedRow = await screen.findByTestId("decision-row-50");
    fireEvent.click(within(updatedRow).getByRole("button", { name: "Geçmişi Göster" }));
    await waitFor(() => {
      expect(screen.getByTestId("decision-revision-1")).toHaveTextContent("İlk gerekçe");
    });
    expect(screen.getByTestId("decision-revision-2")).toHaveTextContent(
      "Değişiklik nedeni: Yeni bilgi",
    );

    fireEvent.click(within(updatedRow).getByRole("button", { name: "Kapat" }));
    fireEvent.change(within(updatedRow).getByLabelText("Kapatma Nedeni (opsiyonel)"), {
      target: { value: "Hedefe ulaşıldı" },
    });
    fireEvent.click(within(updatedRow).getByRole("button", { name: "Kapatmayı Onayla" }));
    expect(await screen.findByText(/Karar kaydı kapatıldı/)).toBeInTheDocument();
    const closedRow = await screen.findByTestId("decision-row-50");
    expect(closedRow).toHaveTextContent("Kapalı");
    expect(within(closedRow).queryByRole("button", { name: "Görüşü Güncelle" })).toBeNull();
    expect(within(closedRow).queryByRole("button", { name: "Kapat" })).toBeNull();
  });
});
