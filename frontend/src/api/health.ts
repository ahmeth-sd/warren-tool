import { useQuery } from "@tanstack/react-query";
import { apiGetRaw } from "./client";
import { getApiBaseUrl } from "./config";

export interface LivenessResponse {
  status: string;
  service: string;
  environment: string;
}

export interface DatabaseReadiness {
  connected: boolean;
  journal_mode: string;
  foreign_keys: boolean;
}

export interface ReadinessResponse {
  status: "ready" | "not_ready";
  database?: DatabaseReadiness;
  detail?: string;
}

export interface BackendHealthStatus {
  liveness: LivenessResponse;
  readiness: ReadinessResponse | null;
  apiBaseUrl: string;
}

export const HEALTH_QUERY_KEY = ["backend", "health"] as const;

async function fetchReadinessSafe(signal?: AbortSignal): Promise<ReadinessResponse> {
  try {
    const readinessResult = await apiGetRaw<ReadinessResponse>("/health/ready", {
      signal,
      acceptedStatuses: [503],
    });
    return readinessResult.data;
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw error;
    }
    return {
      status: "not_ready",
      detail: error instanceof Error ? error.message : "Veritabanı durumu alınamadı.",
    };
  }
}

/** Query both /api/health (liveness) and /api/health/ready (database readiness). */
export async function fetchBackendHealth(signal?: AbortSignal): Promise<BackendHealthStatus> {
  const livenessResult = await apiGetRaw<LivenessResponse>("/health", { signal });
  const readiness = await fetchReadinessSafe(signal);

  return {
    liveness: livenessResult.data,
    readiness,
    apiBaseUrl: getApiBaseUrl(),
  };
}

export function useBackendHealth() {
  return useQuery({
    queryKey: HEALTH_QUERY_KEY,
    queryFn: ({ signal }) => fetchBackendHealth(signal),
  });
}
