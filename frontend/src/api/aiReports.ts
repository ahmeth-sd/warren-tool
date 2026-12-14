import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, apiGetRaw, apiPostRaw } from "./client";

/** Structured report content exactly as stored in backend `report_json`. */
export interface EvidenceItem {
  title: string;
  detail: string;
}

export interface PriceReference {
  level: number;
  kind: "support" | "resistance" | "last_close" | "indicator";
  label: string;
}

export interface AssessmentSection {
  direction?: string;
  regime?: string;
  summary: string;
  evidence: EvidenceItem[];
}

export interface Scenario {
  name: string;
  condition: string;
  expected_behavior: string;
  invalidation: string | null;
}

export interface AIReportContent {
  schema_version: string;
  language: string;
  as_of_bar_date: string;
  headline: string;
  overall_view: string;
  trend: AssessmentSection;
  momentum: AssessmentSection;
  volatility: AssessmentSection;
  support_resistance: {
    summary: string;
    key_supports: PriceReference[];
    key_resistances: PriceReference[];
  };
  positive_signals: EvidenceItem[];
  risks: EvidenceItem[];
  conflicting_signals: EvidenceItem[];
  scenarios: Scenario[];
  conclusion: string;
  data_limitations: string | null;
}

export interface AIReportSummary {
  id: number;
  instrument_id: number;
  timeframe: string;
  as_of_bar_date: string;
  currency: string;
  headline: string;
  model_name: string;
  provider_name: string;
  prompt_version: string;
  schema_version: string;
  created_at: string;
}

export interface AIReportDetail extends AIReportSummary {
  data_source: string;
  data_delay_note: string | null;
  report_json: AIReportContent;
  report_markdown: string;
  input_snapshot_json: Record<string, unknown>;
}

export interface AIReportList {
  items: AIReportSummary[];
  total: number;
}

export interface AIReportCreateResponse {
  report: AIReportDetail;
  reused: boolean;
}

/** Map backend/AI errors to understandable Turkish messages for the panel. */
export function aiReportErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.status) {
      case 404:
        return "Enstrüman veya rapor bulunamadı. Seçimi ve sayfayı yenileyip tekrar deneyin.";
      case 409:
        return "Bu enstrüman için rapor üretimi zaten devam ediyor. Biraz sonra tekrar deneyin.";
      case 422:
        return (
          error.detail ??
          "Rapor üretmek için yeterli saklı günlük veri yok. Önce verilerin senkronize edildiğinden emin olun."
        );
      case 502:
        return "AI yanıtı doğrulanamadı veya sağlayıcı isteği tamamlayamadı. Lütfen raporu yeniden üretin.";
      case 503:
        return "AI raporu şu anda kullanılamıyor (yapılandırma veya sağlayıcı limiti). Biraz sonra tekrar deneyin.";
      case 504:
        return "AI sağlayıcı zaman aşımına uğradı. Lütfen tekrar deneyin.";
      case 0:
        return "Backend sunucusuna bağlanılamadı. Sunucunun çalıştığından emin olun.";
      default:
        return error.detail ?? "Rapor alınırken beklenmedik bir hata oluştu.";
    }
  }
  return error instanceof Error ? error.message : "Beklenmedik bir hata oluştu.";
}

export function aiReportListQueryKey(instrumentId: number | null, timeframe: string, limit: number) {
  return ["ai-reports", instrumentId, timeframe, limit] as const;
}

export function aiReportDetailQueryKey(reportId: number | null) {
  return ["ai-report", reportId] as const;
}

/** Fetch archived report summaries for one instrument (newest first). */
export async function fetchAIReports(
  instrumentId: number,
  timeframe: string,
  limit: number,
  signal?: AbortSignal,
): Promise<AIReportList> {
  const params = new URLSearchParams({ timeframe, limit: String(limit) });
  const result = await apiGetRaw<AIReportList>(
    `/instruments/${instrumentId}/ai-reports?${params.toString()}`,
    { signal },
  );
  return result.data;
}

export function useAIReportList(instrumentId: number | null, timeframe = "1d", limit = 20) {
  return useQuery({
    queryKey: aiReportListQueryKey(instrumentId, timeframe, limit),
    queryFn: ({ signal }) => fetchAIReports(instrumentId as number, timeframe, limit, signal),
    enabled: instrumentId != null,
  });
}

/** Fetch one archived report with its full structured content. */
export async function fetchAIReport(reportId: number, signal?: AbortSignal): Promise<AIReportDetail> {
  const result = await apiGetRaw<AIReportDetail>(`/ai-reports/${reportId}`, { signal });
  return result.data;
}

export function useAIReportDetail(reportId: number | null) {
  return useQuery({
    queryKey: aiReportDetailQueryKey(reportId),
    queryFn: ({ signal }) => fetchAIReport(reportId as number, signal),
    enabled: reportId != null,
  });
}

/** Generate a report, or reuse the existing one for the same snapshot. */
export async function createAIReport(
  instrumentId: number,
  options: { timeframe?: string; force?: boolean } = {},
): Promise<{ response: AIReportCreateResponse; status: number }> {
  const result = await apiPostRaw<AIReportCreateResponse>(
    `/instruments/${instrumentId}/ai-reports`,
    { timeframe: options.timeframe ?? "1d", force: options.force ?? false },
    { acceptedStatuses: [200, 201] },
  );
  return { response: result.data, status: result.status };
}

export function useCreateAIReport() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables: { instrumentId: number; force?: boolean }) =>
      createAIReport(variables.instrumentId, { timeframe: "1d", force: variables.force }),
    // Never auto-retry a paid generation call.
    retry: false,
    onSuccess: (_data, variables) => {
      void queryClient.invalidateQueries({
        queryKey: ["ai-reports", variables.instrumentId],
      });
    },
  });
}
