import { buildApiUrl } from "./config";

export class ApiError extends Error {
  readonly status: number;
  readonly detail?: string;

  constructor(message: string, status = 0, detail?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

export interface ApiJsonResult<T> {
  status: number;
  data: T;
}

async function parseJsonSafe(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

function extractDetail(payload: unknown): string | undefined {
  if (payload && typeof payload === "object" && "detail" in payload) {
    const detail = (payload as { detail?: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) {
      return detail;
    }
  }
  return undefined;
}

/**
 * Perform a GET request and return parsed JSON with HTTP status.
 * Throws ApiError on network failures or unexpected HTTP errors.
 */
export async function apiGetRaw<T>(
  path: string,
  options?: { signal?: AbortSignal; acceptedStatuses?: readonly number[]; allowNull?: boolean },
): Promise<ApiJsonResult<T>> {
  const url = buildApiUrl(path);
  let response: Response;

  try {
    response = await fetch(url, {
      method: "GET",
      headers: { Accept: "application/json" },
      signal: options?.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw error;
    }
    throw new ApiError(
      "Backend sunucusuna bağlanılamadı. Sunucunun çalıştığından emin olun.",
      0,
      error instanceof Error ? error.message : undefined,
    );
  }

  const payload = await parseJsonSafe(response);
  const isAccepted =
    response.ok || (options?.acceptedStatuses?.includes(response.status) ?? false);

  if (!isAccepted) {
    const detail = extractDetail(payload);
    throw new ApiError(
      detail ?? `Sunucu ${response.status} hata kodu döndürdü.`,
      response.status,
      detail,
    );
  }

  if (payload === null && !options?.allowNull) {
    throw new ApiError("Sunucudan geçerli JSON yanıtı alınamadı.", response.status);
  }

  return {
    status: response.status,
    data: payload as T,
  };
}

/**
 * Perform a POST request with a JSON body and return parsed JSON with HTTP
 * status (201 for created resources, 200 for reused ones).  Throws ApiError
 * on network failures or unexpected HTTP errors; callers must not retry
 * blindly, especially for paid provider calls.
 */
export async function apiPostRaw<T>(
  path: string,
  body?: unknown,
  options?: { acceptedStatuses?: readonly number[] },
): Promise<ApiJsonResult<T>> {
  const url = buildApiUrl(path);
  let response: Response;

  try {
    response = await fetch(url, {
      method: "POST",
      headers: { Accept: "application/json", "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    throw new ApiError(
      "Backend sunucusuna bağlanılamadı. Sunucunun çalıştığından emin olun.",
      0,
      error instanceof Error ? error.message : undefined,
    );
  }

  const payload = await parseJsonSafe(response);
  const isAccepted =
    response.ok || (options?.acceptedStatuses?.includes(response.status) ?? false);

  if (!isAccepted) {
    const detail = extractDetail(payload);
    throw new ApiError(
      detail ?? `Sunucu ${response.status} hata kodu döndürdü.`,
      response.status,
      detail,
    );
  }

  if (payload === null) {
    throw new ApiError("Sunucudan geçerli JSON yanıtı alınamadı.", response.status);
  }

  return {
    status: response.status,
    data: payload as T,
  };
}

/**
 * Perform a PATCH request with a JSON body and return parsed JSON with HTTP
 * status.  Throws ApiError on network failures or unexpected HTTP errors.
 */
export async function apiPatchRaw<T>(
  path: string,
  body?: unknown,
  options?: { acceptedStatuses?: readonly number[] },
): Promise<ApiJsonResult<T>> {
  const url = buildApiUrl(path);
  let response: Response;

  try {
    response = await fetch(url, {
      method: "PATCH",
      headers: { Accept: "application/json", "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    throw new ApiError(
      "Backend sunucusuna bağlanılamadı. Sunucunun çalıştığından emin olun.",
      0,
      error instanceof Error ? error.message : undefined,
    );
  }

  const payload = await parseJsonSafe(response);
  const isAccepted =
    response.ok || (options?.acceptedStatuses?.includes(response.status) ?? false);

  if (!isAccepted) {
    const detail = extractDetail(payload);
    throw new ApiError(
      detail ?? `Sunucu ${response.status} hata kodu döndürdü.`,
      response.status,
      detail,
    );
  }

  if (payload === null) {
    throw new ApiError("Sunucudan geçerli JSON yanıtı alınamadı.", response.status);
  }

  return {
    status: response.status,
    data: payload as T,
  };
}

/**
 * Perform a PUT request with a JSON body and return parsed JSON with HTTP
 * status.  Throws ApiError on network failures or unexpected HTTP errors.
 */
export async function apiPutRaw<T>(
  path: string,
  body?: unknown,
  options?: { acceptedStatuses?: readonly number[] },
): Promise<ApiJsonResult<T>> {
  const url = buildApiUrl(path);
  let response: Response;

  try {
    response = await fetch(url, {
      method: "PUT",
      headers: { Accept: "application/json", "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    throw new ApiError(
      "Backend sunucusuna bağlanılamadı. Sunucunun çalıştığından emin olun.",
      0,
      error instanceof Error ? error.message : undefined,
    );
  }

  const payload = await parseJsonSafe(response);
  const isAccepted =
    response.ok || (options?.acceptedStatuses?.includes(response.status) ?? false);

  if (!isAccepted) {
    const detail = extractDetail(payload);
    throw new ApiError(
      detail ?? `Sunucu ${response.status} hata kodu döndürdü.`,
      response.status,
      detail,
    );
  }

  if (payload === null) {
    throw new ApiError("Sunucudan geçerli JSON yanıtı alınamadı.", response.status);
  }

  return {
    status: response.status,
    data: payload as T,
  };
}

/** Perform a DELETE request; treats 204 No Content as success. */
export async function apiDelete(path: string): Promise<void> {
  const url = buildApiUrl(path);
  let response: Response;

  try {
    response = await fetch(url, {
      method: "DELETE",
      headers: { Accept: "application/json" },
    });
  } catch (error) {
    throw new ApiError(
      "Backend sunucusuna bağlanılamadı. Sunucunun çalıştığından emin olun.",
      0,
      error instanceof Error ? error.message : undefined,
    );
  }

  if (response.status === 204) {
    return;
  }

  const payload = await parseJsonSafe(response);
  if (!response.ok) {
    const detail = extractDetail(payload);
    throw new ApiError(
      detail ?? `Sunucu ${response.status} hata kodu döndürdü.`,
      response.status,
      detail,
    );
  }
}
