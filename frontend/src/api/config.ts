const DEFAULT_API_BASE_URL = "/api";

/**
 * Resolve API base URL from Vite environment variables.
 * Defaults to "/api" so Vite dev proxy forwards requests without CORS issues.
 */
export function getApiBaseUrl(rawOverride?: string): string {
  const raw = rawOverride ?? import.meta.env.VITE_API_BASE_URL ?? DEFAULT_API_BASE_URL;
  const trimmed = raw.trim();
  if (!trimmed) {
    return DEFAULT_API_BASE_URL;
  }
  return trimmed.length > 1 ? trimmed.replace(/\/+$/, "") : trimmed;
}

/** Build a full request URL from a relative API endpoint path. */
export function buildApiUrl(path: string, baseOverride?: string): string {
  const base = getApiBaseUrl(baseOverride);
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return base === "/" ? normalizedPath : `${base}${normalizedPath}`;
}
