export class BffApiError extends Error {
  constructor(
    readonly status: number | null,
    readonly detail: string | null = null,
    readonly code: "csrf_invalid" | null = null,
  ) {
    super(detail ?? "API request failed");
    this.name = "BffApiError";
  }
}

export function readCsrfToken(): string | null {
  const cookie = document.cookie
    .split("; ")
    .find((item) => item.startsWith("tahseel_csrf_token="));
  const token = cookie?.slice("tahseel_csrf_token=".length);

  return token && /^[a-f0-9]{64}$/.test(token) ? token : null;
}

async function readSafeJson(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

function extractDetail(payload: unknown): string | null {
  if (
    typeof payload === "object" &&
    payload !== null &&
    !Array.isArray(payload) &&
    "detail" in payload &&
    typeof (payload as Record<string, unknown>).detail === "string"
  ) {
    return (payload as Record<string, string>).detail;
  }
  return null;
}

export async function requestBffJson(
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
    throw new BffApiError(null);
  }

  const data = await readSafeJson(response);

  if (!response.ok) {
    const code =
      response.headers.get("x-tahseel-error-code") === "csrf_invalid"
        ? "csrf_invalid"
        : null;
    throw new BffApiError(response.status, extractDetail(data), code);
  }

  if (data === null) {
    throw new BffApiError(null);
  }

  return data;
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function parseIsoDateForDisplay(value: string): Date | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    return null;
  }
  const parsed = new Date(`${value}T00:00:00.000Z`);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

export function parseDateTimeForDisplay(value: string): Date | null {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

/** Exact decimal-string subtraction (up to 2 decimal places) without floating-point drift. */
export function subtractDecimalStrings(
  total: string,
  subtract: string,
): string {
  const zero = BigInt(0);
  const hundred = BigInt(100);
  const one = BigInt(1);
  const negOne = BigInt(-1);

  const toCents = (raw: string): bigint | null => {
    const match = /^(-?)(\d+)(?:\.(\d{1,2})\d*)?$/.exec(raw.trim());
    if (!match) {
      return null;
    }
    const sign = match[1] === "-" ? negOne : one;
    const whole = BigInt(match[2]);
    const frac = BigInt((match[3] ?? "").padEnd(2, "0"));
    return sign * (whole * hundred + frac);
  };

  const a = toCents(total);
  const b = toCents(subtract);
  if (a === null || b === null) {
    return total;
  }
  const diff = a - b;
  const clamped = diff < zero ? zero : diff;
  const whole = clamped / hundred;
  const cents = clamped % hundred;
  return `${whole.toString()}.${cents.toString().padStart(2, "0")}`;
}
