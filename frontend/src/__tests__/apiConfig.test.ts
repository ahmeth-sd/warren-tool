import { afterEach, describe, expect, it, vi } from "vitest";
import { buildApiUrl, getApiBaseUrl } from "../api/config";
import { fetchBackendHealth } from "../api/health";

describe("API environment configuration", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it("defaults API base URL to /api when env is unset or blank", () => {
    vi.stubEnv("VITE_API_BASE_URL", "");
    expect(getApiBaseUrl()).toBe("/api");
    expect(buildApiUrl("/health")).toBe("/api/health");
  });

  it("reads VITE_API_BASE_URL from environment and trims trailing slash", () => {
    vi.stubEnv("VITE_API_BASE_URL", "http://127.0.0.1:9000/api/");
    expect(getApiBaseUrl()).toBe("http://127.0.0.1:9000/api");
    expect(buildApiUrl("/health")).toBe("http://127.0.0.1:9000/api/health");
  });

  it("uses configured VITE_API_BASE_URL when calling backend health endpoints", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "http://127.0.0.1:9000/api");

    const fetchMock = vi.fn().mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/health")) {
        return new Response(
          JSON.stringify({
            status: "ok",
            service: "marketscope-backend",
            environment: "development",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(
        JSON.stringify({
          status: "ready",
          database: { connected: true, journal_mode: "wal", foreign_keys: true },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });

    vi.stubGlobal("fetch", fetchMock);

    const result = await fetchBackendHealth();

    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      "http://127.0.0.1:9000/api/health",
      expect.objectContaining({ method: "GET" }),
    );
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      "http://127.0.0.1:9000/api/health/ready",
      expect.objectContaining({ method: "GET" }),
    );
    expect(result.apiBaseUrl).toBe("http://127.0.0.1:9000/api");
  });
});
