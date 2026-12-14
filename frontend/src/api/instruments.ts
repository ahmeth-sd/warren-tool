import { useQuery } from "@tanstack/react-query";
import { apiGetRaw } from "./client";

export interface ProviderMappingSummary {
  provider_name: string;
  provider_symbol: string;
  is_verified: boolean;
  verified_at: string | null;
  is_sync_eligible: boolean;
}

export interface InstrumentSummary {
  id: number;
  symbol: string;
  exchange: string;
  currency: string;
  asset_type: string;
  name: string;
  timezone: string;
  is_active: boolean;
  provider_mappings: ProviderMappingSummary[];
}

export const INSTRUMENTS_QUERY_KEY = ["instruments"] as const;

/** Fetch all seeded instruments with their provider mapping status. */
export async function fetchInstruments(signal?: AbortSignal): Promise<InstrumentSummary[]> {
  const result = await apiGetRaw<InstrumentSummary[]>("/instruments", { signal });
  return result.data;
}

export function useInstruments() {
  return useQuery({
    queryKey: INSTRUMENTS_QUERY_KEY,
    queryFn: ({ signal }) => fetchInstruments(signal),
  });
}
