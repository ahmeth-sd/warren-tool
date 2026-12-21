import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, apiGetRaw, apiPatchRaw, apiPostRaw, apiPutRaw } from "./client";

export const RISK_TOLERANCES = ["low", "moderate", "high"] as const;
export type RiskTolerance = (typeof RISK_TOLERANCES)[number];

export const INVESTMENT_HORIZONS = ["short", "medium", "long"] as const;
export type InvestmentHorizon = (typeof INVESTMENT_HORIZONS)[number];

export const LIQUIDITY_NEEDS = ["low", "medium", "high"] as const;
export type LiquidityNeed = (typeof LIQUIDITY_NEEDS)[number];

export type ProfileChangeSource = "manual_edit" | "self_assessment";
export type DecisionStatus = "open" | "closed";
export type DecisionChangeType = "updated" | "view_changed";

export interface InvestorProfile {
  id: number;
  version_no: number;
  risk_tolerance: RiskTolerance;
  investment_horizon: InvestmentHorizon;
  liquidity_need: LiquidityNeed;
  objectives: string | null;
  constraints: string | null;
  change_source: ProfileChangeSource;
  change_note: string | null;
  created_at: string;
}

export interface ProfilePayload {
  risk_tolerance: RiskTolerance;
  investment_horizon: InvestmentHorizon;
  liquidity_need: LiquidityNeed;
  objectives: string | null;
  constraints: string | null;
  change_source: ProfileChangeSource;
  change_note?: string | null;
}

export interface DecisionRevision {
  id: number;
  decision_id: number;
  version_no: number;
  thesis: string;
  expectation: string | null;
  review_date: string | null;
  change_type: "initial" | "updated" | "view_changed" | "closed";
  change_reason: string | null;
  created_at: string;
}

export interface DecisionRecord {
  id: number;
  instrument_id: number | null;
  manual_asset_id: number | null;
  target_kind: "instrument" | "manual_asset" | "portfolio";
  target_label: string;
  status: DecisionStatus;
  thesis: string;
  expectation: string | null;
  review_date: string | null;
  version_no: number;
  change_type: string;
  change_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface DecisionDetail extends DecisionRecord {
  revisions: DecisionRevision[];
}

export interface DecisionCreatePayload {
  instrument_id: number | null;
  manual_asset_id: number | null;
  thesis: string;
  expectation: string | null;
  review_date: string | null;
}

export interface DecisionUpdatePayload {
  thesis?: string;
  expectation?: string | null;
  review_date?: string | null;
  change_type: DecisionChangeType;
  change_reason: string;
}

export interface PromptDecision {
  id: number;
  thesis: string;
  expectation: string | null;
  review_date: string | null;
  target_label: string;
}

export interface ContextualPrompt {
  prompt_type: "decision_review_due" | "new_position_rationale";
  target_key: string;
  condition_fingerprint: string;
  title: string;
  message: string;
  target_kind: string;
  target_label: string;
  decision: PromptDecision | null;
}

export interface PromptActionPayload {
  prompt_type: ContextualPrompt["prompt_type"];
  target_key: string;
  condition_fingerprint: string;
}

export interface PromptAction {
  prompt_type: ContextualPrompt["prompt_type"];
  target_key: string;
  condition_fingerprint: string;
  action: "snoozed" | "dismissed";
  snoozed_until: string | null;
}

export interface InvestorPreferences {
  contextual_prompts_enabled: boolean;
}

export const INVESTOR_QUERY_KEY = ["investor"] as const;

export function investorErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.status) {
      case 0:
        return "Backend sunucusuna bağlanılamadı. Sunucunun çalıştığından emin olun.";
      case 404:
        return error.detail ?? "Kayıt bulunamadı.";
      case 409:
        return error.detail ?? "Bu işlem mevcut kayıtlarla çakışıyor.";
      case 422:
        return error.detail ?? "Girilen bilgiler doğrulanamadı.";
      default:
        return error.detail ?? `Sunucu ${error.status} hata kodu döndürdü.`;
    }
  }
  return error instanceof Error ? error.message : "Beklenmedik bir hata oluştu.";
}

export async function fetchInvestorProfile(signal?: AbortSignal): Promise<InvestorProfile | null> {
  const result = await apiGetRaw<InvestorProfile | null>("/investor/profile", {
    signal,
    allowNull: true,
  });
  return result.data;
}

export async function fetchProfileRevisions(
  signal?: AbortSignal,
): Promise<InvestorProfile[]> {
  const result = await apiGetRaw<InvestorProfile[]>("/investor/profile/revisions", { signal });
  return result.data;
}

export async function saveInvestorProfile(
  payload: ProfilePayload,
): Promise<InvestorProfile> {
  const result = await apiPutRaw<InvestorProfile>("/investor/profile", payload);
  return result.data;
}

export async function fetchDecisions(signal?: AbortSignal): Promise<DecisionRecord[]> {
  const result = await apiGetRaw<DecisionRecord[]>("/investor/decisions", { signal });
  return result.data;
}

export async function fetchDecisionDetail(
  decisionId: number,
  signal?: AbortSignal,
): Promise<DecisionDetail> {
  const result = await apiGetRaw<DecisionDetail>(`/investor/decisions/${decisionId}`, {
    signal,
  });
  return result.data;
}

export async function createDecision(
  payload: DecisionCreatePayload,
): Promise<DecisionDetail> {
  const result = await apiPostRaw<DecisionDetail>("/investor/decisions", payload);
  return result.data;
}

export async function updateDecision(
  decisionId: number,
  payload: DecisionUpdatePayload,
): Promise<DecisionDetail> {
  const result = await apiPatchRaw<DecisionDetail>(
    `/investor/decisions/${decisionId}`,
    payload,
  );
  return result.data;
}

export async function closeDecision(
  decisionId: number,
  changeReason: string | null,
): Promise<DecisionDetail> {
  const result = await apiPostRaw<DecisionDetail>(
    `/investor/decisions/${decisionId}/close`,
    { change_reason: changeReason },
  );
  return result.data;
}

export async function fetchActivePrompt(
  signal?: AbortSignal,
): Promise<ContextualPrompt | null> {
  const result = await apiGetRaw<ContextualPrompt | null>("/investor/prompts", {
    signal,
    allowNull: true,
  });
  return result.data;
}

export async function snoozePrompt(payload: PromptActionPayload): Promise<PromptAction> {
  const result = await apiPostRaw<PromptAction>("/investor/prompts/snooze", payload);
  return result.data;
}

export async function dismissPrompt(payload: PromptActionPayload): Promise<PromptAction> {
  const result = await apiPostRaw<PromptAction>("/investor/prompts/dismiss", payload);
  return result.data;
}

export async function fetchPreferences(signal?: AbortSignal): Promise<InvestorPreferences> {
  const result = await apiGetRaw<InvestorPreferences>("/investor/preferences", { signal });
  return result.data;
}

export async function updatePreferences(
  contextualPromptsEnabled: boolean,
): Promise<InvestorPreferences> {
  const result = await apiPutRaw<InvestorPreferences>("/investor/preferences", {
    contextual_prompts_enabled: contextualPromptsEnabled,
  });
  return result.data;
}

export function useInvestorProfile() {
  return useQuery({
    queryKey: [...INVESTOR_QUERY_KEY, "profile"] as const,
    queryFn: ({ signal }) => fetchInvestorProfile(signal),
  });
}

export function useProfileRevisions() {
  return useQuery({
    queryKey: [...INVESTOR_QUERY_KEY, "profile", "revisions"] as const,
    queryFn: ({ signal }) => fetchProfileRevisions(signal),
  });
}

export function useDecisions() {
  return useQuery({
    queryKey: [...INVESTOR_QUERY_KEY, "decisions"] as const,
    queryFn: ({ signal }) => fetchDecisions(signal),
  });
}

export function useDecisionDetail(decisionId: number | null) {
  return useQuery({
    queryKey: [...INVESTOR_QUERY_KEY, "decisions", decisionId] as const,
    queryFn: ({ signal }) => fetchDecisionDetail(decisionId ?? 0, signal),
    enabled: decisionId !== null,
  });
}

export function useActivePrompt() {
  return useQuery({
    queryKey: [...INVESTOR_QUERY_KEY, "prompts"] as const,
    queryFn: ({ signal }) => fetchActivePrompt(signal),
  });
}

export function usePreferences() {
  return useQuery({
    queryKey: [...INVESTOR_QUERY_KEY, "preferences"] as const,
    queryFn: ({ signal }) => fetchPreferences(signal),
  });
}

function useInvalidateInvestor() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: INVESTOR_QUERY_KEY });
}

export function useSaveProfile() {
  const invalidate = useInvalidateInvestor();
  return useMutation({
    mutationFn: (payload: ProfilePayload) => saveInvestorProfile(payload),
    onSuccess: () => invalidate(),
  });
}

export function useCreateDecision() {
  const invalidate = useInvalidateInvestor();
  return useMutation({
    mutationFn: (payload: DecisionCreatePayload) => createDecision(payload),
    onSuccess: () => invalidate(),
  });
}

export function useUpdateDecision() {
  const invalidate = useInvalidateInvestor();
  return useMutation({
    mutationFn: ({
      decisionId,
      payload,
    }: {
      decisionId: number;
      payload: DecisionUpdatePayload;
    }) => updateDecision(decisionId, payload),
    onSuccess: () => invalidate(),
  });
}

export function useCloseDecision() {
  const invalidate = useInvalidateInvestor();
  return useMutation({
    mutationFn: ({
      decisionId,
      changeReason,
    }: {
      decisionId: number;
      changeReason: string | null;
    }) => closeDecision(decisionId, changeReason),
    onSuccess: () => invalidate(),
  });
}

export function useSnoozePrompt() {
  const invalidate = useInvalidateInvestor();
  return useMutation({
    mutationFn: (payload: PromptActionPayload) => snoozePrompt(payload),
    onSuccess: () => invalidate(),
  });
}

export function useDismissPrompt() {
  const invalidate = useInvalidateInvestor();
  return useMutation({
    mutationFn: (payload: PromptActionPayload) => dismissPrompt(payload),
    onSuccess: () => invalidate(),
  });
}

export function useUpdatePreferences() {
  const invalidate = useInvalidateInvestor();
  return useMutation({
    mutationFn: (enabled: boolean) => updatePreferences(enabled),
    onSuccess: () => invalidate(),
  });
}
