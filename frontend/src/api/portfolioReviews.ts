import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, apiDelete, apiGetRaw, apiPostRaw } from "./client";

export const PORTFOLIO_REVIEW_CURRENCIES = ["TRY", "USD", "EUR"] as const;
export type PortfolioReviewCurrency = (typeof PORTFOLIO_REVIEW_CURRENCIES)[number];

export const PORTFOLIO_REVIEW_OPTIONAL_FIELDS = [
  "objectives",
  "constraints",
  "thesis",
  "expectation",
  "change_reason",
] as const;
export type PortfolioReviewOptionalField = (typeof PORTFOLIO_REVIEW_OPTIONAL_FIELDS)[number];

export interface PortfolioReviewSelections {
  reporting_currency: PortfolioReviewCurrency;
  include_absolute_amounts: boolean;
  included_optional_fields: PortfolioReviewOptionalField[];
}

export interface PortfolioReviewPreview extends PortfolioReviewSelections {
  included_fields: string[];
  excluded_fields: string[];
  payload_hash: string;
  payload: Record<string, unknown>;
  profile_revision_id: number | null;
  decision_revision_ids: number[];
  decisions_truncated: boolean;
  decisions_total_open: number;
}

export interface PortfolioReviewSummary {
  id: number;
  reporting_currency: string;
  headline: string;
  provider_name: string;
  model_name: string;
  prompt_version: string;
  schema_version: string;
  consent_confirmed_at: string;
  created_at: string;
}

export interface PortfolioReviewReportContent {
  schema_version: string;
  language: string;
  headline: string;
  executive_summary: string;
  portfolio_observations: string;
  profile_considerations: string;
  decision_context: string;
  information_gaps: string[];
  limitations: string | null;
}

export interface PortfolioReviewDetail extends PortfolioReviewSummary {
  profile_revision_id: number | null;
  decision_revision_ids: number[];
  included_optional_fields: string[];
  include_absolute_amounts: boolean;
  payload_hash: string;
  input_snapshot_json: Record<string, unknown>;
  report_json: PortfolioReviewReportContent;
  report_markdown: string;
}

export interface PortfolioReviewList {
  items: PortfolioReviewSummary[];
  total: number;
}

export interface PortfolioReviewCreatePayload extends PortfolioReviewSelections {
  consent: true;
  payload_hash: string;
  force?: boolean;
}

export interface PortfolioReviewCreateResponse {
  report: PortfolioReviewDetail;
  reused: boolean;
}

export const PORTFOLIO_REVIEW_QUERY_KEY = ["portfolio-reviews"] as const;

export function portfolioReviewErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.status) {
      case 0:
        return "Backend sunucusuna bağlanılamadı. Sunucunun çalıştığından emin olun.";
      case 404:
        return error.detail ?? "Değerlendirme kaydı bulunamadı.";
      case 409:
        return (
          error.detail ??
          "Önizlenen bağlam güncel değil. Lütfen yeni bir önizleme alıp tekrar onaylayın."
        );
      case 422:
        return error.detail ?? "Seçimler veya onay bilgisi doğrulanamadı.";
      case 502:
        return error.detail ?? "AI yanıtı doğrulanamadı veya sağlayıcı isteği tamamlanamadı; lütfen yeniden deneyin.";
      case 503:
        return error.detail ?? "AI sağlayıcısı yapılandırılmamış veya geçici olarak kullanılamıyor.";
      case 504:
        return error.detail ?? "AI sağlayıcı zaman aşımına uğradı; lütfen tekrar deneyin.";
      case 500:
        return error.detail ?? "Portföy değerlendirmesi kaydedilemedi veya sunucuda beklenmedik bir hata oluştu.";
      default:
        return error.detail ?? `Sunucu ${error.status} hata kodu döndürdü.`;
    }
  }
  return error instanceof Error ? error.message : "Beklenmedik bir hata oluştu.";
}

export async function previewPortfolioReview(
  selections: PortfolioReviewSelections,
): Promise<PortfolioReviewPreview> {
  const result = await apiPostRaw<PortfolioReviewPreview>(
    "/portfolio/reviews/preview",
    selections,
  );
  return result.data;
}

export async function generatePortfolioReview(
  payload: PortfolioReviewCreatePayload,
): Promise<PortfolioReviewCreateResponse> {
  const result = await apiPostRaw<PortfolioReviewCreateResponse>(
    "/portfolio/reviews",
    payload,
  );
  return result.data;
}

export async function fetchPortfolioReviews(
  signal?: AbortSignal,
): Promise<PortfolioReviewList> {
  const result = await apiGetRaw<PortfolioReviewList>("/portfolio/reviews?limit=50", {
    signal,
  });
  return result.data;
}

export async function fetchPortfolioReviewDetail(
  reportId: number,
  signal?: AbortSignal,
): Promise<PortfolioReviewDetail> {
  const result = await apiGetRaw<PortfolioReviewDetail>(`/portfolio/reviews/${reportId}`, {
    signal,
  });
  return result.data;
}

export async function deletePortfolioReview(reportId: number): Promise<void> {
  await apiDelete(`/portfolio/reviews/${reportId}`);
}

export function usePortfolioReviewList() {
  return useQuery({
    queryKey: [...PORTFOLIO_REVIEW_QUERY_KEY, "list"] as const,
    queryFn: ({ signal }) => fetchPortfolioReviews(signal),
  });
}

export function usePortfolioReviewDetail(reportId: number | null) {
  return useQuery({
    queryKey: [...PORTFOLIO_REVIEW_QUERY_KEY, "detail", reportId] as const,
    queryFn: ({ signal }) => fetchPortfolioReviewDetail(reportId ?? 0, signal),
    enabled: reportId !== null,
  });
}

export function usePreviewPortfolioReview() {
  return useMutation({
    mutationFn: (selections: PortfolioReviewSelections) => previewPortfolioReview(selections),
  });
}

export function useGeneratePortfolioReview() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: PortfolioReviewCreatePayload) => generatePortfolioReview(payload),
    onSuccess: (result) => {
      queryClient.setQueryData(
        [...PORTFOLIO_REVIEW_QUERY_KEY, "detail", result.report.id] as const,
        result.report,
      );
      void queryClient.invalidateQueries({ queryKey: PORTFOLIO_REVIEW_QUERY_KEY });
    },
  });
}

export function useDeletePortfolioReview() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (reportId: number) => deletePortfolioReview(reportId),
    onSuccess: (_data, reportId) => {
      queryClient.removeQueries({
        queryKey: [...PORTFOLIO_REVIEW_QUERY_KEY, "detail", reportId] as const,
      });
      void queryClient.invalidateQueries({ queryKey: PORTFOLIO_REVIEW_QUERY_KEY });
    },
  });
}
