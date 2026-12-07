import { NextRequest, NextResponse } from "next/server";

import { shouldUseSecureCookies } from "./auth";
import { fetchBackend } from "./backend";
import { hasValidCsrfToken } from "./csrf";

export const ACCESS_COOKIE = "tahseel_access_token";
export const CSRF_COOKIE = "tahseel_csrf_token";

const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function isUuid(value: string): boolean {
  return UUID_PATTERN.test(value);
}

export function isIsoDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith("0000")) {
    return false;
  }

  const parsed = new Date(`${value}T00:00:00.000Z`);
  return (
    !Number.isNaN(parsed.getTime()) &&
    parsed.toISOString().slice(0, 10) === value
  );
}

export function isPlainObject(
  value: unknown,
): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function bffErrorResponse(
  detail: string,
  status: number,
  code?: string,
): NextResponse {
  return NextResponse.json(
    { detail },
    {
      status,
      headers: {
        "Cache-Control": "no-store",
        ...(code ? { "X-Tahseel-Error-Code": code } : {}),
      },
    },
  );
}

export function csrfInvalidResponse(): NextResponse {
  return bffErrorResponse(
    "Invalid CSRF token or request origin",
    403,
    "csrf_invalid",
  );
}

export function clearSessionCookies(
  response: NextResponse,
  request: NextRequest,
): void {
  const secure = shouldUseSecureCookies(request);

  response.cookies.set(ACCESS_COOKIE, "", {
    httpOnly: true,
    secure,
    sameSite: "lax",
    path: "/",
    maxAge: 0,
  });
  response.cookies.set(CSRF_COOKIE, "", {
    httpOnly: false,
    secure,
    sameSite: "lax",
    path: "/",
    maxAge: 0,
  });
}

export function requireCsrf(request: NextRequest): NextResponse | null {
  if (!hasValidCsrfToken(request)) {
    return csrfInvalidResponse();
  }
  return null;
}

export function readAccessToken(request: NextRequest): string | null {
  return request.cookies.get(ACCESS_COOKIE)?.value ?? null;
}

export async function proxyJsonBackendRequest(
  request: NextRequest,
  options: {
    path: string;
    method: "GET" | "POST" | "PUT" | "PATCH";
    serviceLabel: string;
    body?: string;
    csrfValidated?: boolean;
    timeoutMs?: number;
  },
): Promise<NextResponse> {
  const { path, method, serviceLabel, body, csrfValidated, timeoutMs } = options;

  if (method !== "GET" && !csrfValidated && !hasValidCsrfToken(request)) {
    return csrfInvalidResponse();
  }

  const accessToken = readAccessToken(request);
  if (!accessToken) {
    return bffErrorResponse("Authentication required", 401);
  }

  let upstream: Response;
  try {
    upstream = await fetchBackend(path, {
      method,
      headers: {
        Accept: "application/json",
        Authorization: `Bearer ${accessToken}`,
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      },
      ...(body === undefined ? {} : { body }),
      ...(timeoutMs === undefined ? {} : { timeoutMs }),
    });
  } catch {
    return bffErrorResponse(`${serviceLabel} unavailable`, 503);
  }

  if (upstream.status === 401) {
    const response = bffErrorResponse("Session expired or invalid", 401);
    clearSessionCookies(response, request);
    return response;
  }

  if (upstream.status >= 500) {
    return bffErrorResponse(
      `${serviceLabel} unavailable`,
      upstream.status === 503 ? 503 : 502,
    );
  }

  let data: unknown;
  try {
    data = await upstream.json();
  } catch {
    return bffErrorResponse(`Invalid ${serviceLabel.toLowerCase()} response`, 502);
  }

  return NextResponse.json(data, {
    status: upstream.status,
    headers: { "Cache-Control": "no-store" },
  });
}
