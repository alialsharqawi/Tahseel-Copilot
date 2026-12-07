import type { TranslationKey } from "../i18n/dictionaries";

export class CustomerApiError extends Error {
  constructor(
    readonly status: number | null,
    readonly code: "csrf_invalid" | null = null,
    readonly detail: string | null = null,
  ) {
    super(detail ?? "Customer API request failed");
    this.name = "CustomerApiError";
  }
}

export async function requestCustomerJson(
  path: string,
  init: RequestInit = {},
): Promise<unknown> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      cache: "no-store",
      credentials: "same-origin",
    });
  } catch {
    throw new CustomerApiError(null);
  }

  if (!response.ok) {
    const code =
      response.headers.get("x-tahseel-error-code") === "csrf_invalid"
        ? "csrf_invalid"
        : null;
    let detail: string | null = null;
    try {
      const payload: unknown = await response.json();
      if (
        typeof payload === "object" &&
        payload !== null &&
        !Array.isArray(payload) &&
        typeof (payload as Record<string, unknown>).detail === "string"
      ) {
        detail = (payload as Record<string, string>).detail;
      }
    } catch {
      detail = null;
    }
    throw new CustomerApiError(response.status, code, detail);
  }

  try {
    return await response.json();
  } catch {
    throw new CustomerApiError(null);
  }
}

export function readCsrfToken(): string | null {
  const cookie = document.cookie
    .split("; ")
    .find((item) => item.startsWith("tahseel_csrf_token="));
  const token = cookie?.slice("tahseel_csrf_token=".length);

  return token && /^[a-f0-9]{64}$/.test(token) ? token : null;
}

export function customerErrorCode(error: unknown): number | null {
  return error instanceof CustomerApiError ? error.status : null;
}

export function customerErrorKey(
  status: number | null,
  code: CustomerApiError["code"] = null,
): TranslationKey {
  if (code === "csrf_invalid") {
    return "customers.form.error.csrf";
  }
  if (status === 401) {
    return "customers.error.unauthorized";
  }
  if (status === 403) {
    return "customers.error.forbidden";
  }
  if (status === 404) {
    return "customers.error.notFound";
  }
  if (status === 409) {
    return "customers.error.conflict";
  }
  if (status === 413) {
    return "customers.error.tooLarge";
  }
  if (status === 400 || status === 422) {
    return "customers.error.invalid";
  }
  if (status === 500) {
    return "customers.error.serverError";
  }
  if (status === 502 || status === 503 || status === null) {
    return "customers.error.unavailable";
  }
  return "customers.error.generic";
}
