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

export async function fetchBackend(
  path: string,
  init: RequestInit = {},
): Promise<Response> {
  return fetch(getBackendUrl(path), {
    ...init,
    cache: "no-store",
  });
}
