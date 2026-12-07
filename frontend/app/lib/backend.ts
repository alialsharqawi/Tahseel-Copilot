const DEFAULT_BACKEND_TIMEOUT_MS = 30_000;

export function getBackendTimeoutMs(): number {
  const configured = process.env.BACKEND_FETCH_TIMEOUT_MS?.trim();
  if (!configured) {
    return DEFAULT_BACKEND_TIMEOUT_MS;
  }

  const parsed = Number(configured);
  if (!Number.isFinite(parsed) || parsed <= 0) {
    return DEFAULT_BACKEND_TIMEOUT_MS;
  }

  return Math.floor(parsed);
}

export function getBackendUrl(path: string): URL {
  const baseUrl = process.env.BACKEND_INTERNAL_URL;

  if (!baseUrl) {
    throw new Error("BACKEND_INTERNAL_URL is not configured");
  }

  if (!path.startsWith("/") || path.startsWith("//")) {
    throw new Error("Backend API path must be an absolute path");
  }

  return new URL(path, baseUrl);
}

export type BackendFetchInit = RequestInit & {
  timeoutMs?: number;
};

export async function fetchBackend(
  path: string,
  init: BackendFetchInit = {},
): Promise<Response> {
  const { timeoutMs, ...restInit } = init;
  const effectiveTimeout =
    typeof timeoutMs === "number" && Number.isFinite(timeoutMs) && timeoutMs > 0
      ? Math.floor(timeoutMs)
      : getBackendTimeoutMs();
  const timeoutSignal = AbortSignal.timeout(effectiveTimeout);
  const signal = restInit.signal
    ? AbortSignal.any([restInit.signal, timeoutSignal])
    : timeoutSignal;

  return fetch(getBackendUrl(path), {
    ...restInit,
    cache: "no-store",
    signal,
  });
}
