import { NextRequest, NextResponse } from "next/server";

import { shouldUseSecureCookies } from "../../../lib/auth";
import { fetchBackend } from "../../../lib/backend";

export const runtime = "nodejs";

const ACCESS_COOKIE = "tahseel_access_token";
const CSRF_COOKIE = "tahseel_csrf_token";
const DASHBOARD_PATH = "/api/v1/dashboard/executive";
const REQUIRED_DATES = ["report_date", "period_start", "period_end"] as const;

function errorResponse(message: string, status: number): NextResponse {
  return NextResponse.json(
    { detail: message },
    {
      status,
      headers: { "Cache-Control": "no-store" },
    },
  );
}

function clearSession(response: NextResponse, request: NextRequest): void {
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

function isIsoDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith("0000")) {
    return false;
  }

  const parsed = new Date(`${value}T00:00:00.000Z`);
  return (
    !Number.isNaN(parsed.getTime()) &&
    parsed.toISOString().slice(0, 10) === value
  );
}

function readDateQuery(
  request: NextRequest,
): Record<(typeof REQUIRED_DATES)[number], string> | null {
  const parameters = request.nextUrl.searchParams;

  if (parameters.has("tenant_id") || parameters.has("role")) {
    return null;
  }

  const values: Record<(typeof REQUIRED_DATES)[number], string> = {
    report_date: "",
    period_start: "",
    period_end: "",
  };

  for (const key of REQUIRED_DATES) {
    const matches = parameters.getAll(key);
    if (matches.length !== 1 || !isIsoDate(matches[0])) {
      return null;
    }
    values[key] = matches[0];
  }

  if (
    values.period_start > values.period_end ||
    values.report_date < values.period_start ||
    values.report_date > values.period_end
  ) {
    return null;
  }

  return values;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export async function GET(request: NextRequest): Promise<NextResponse> {
  const accessToken = request.cookies.get(ACCESS_COOKIE)?.value;

  if (!accessToken) {
    return errorResponse("Authentication required", 401);
  }

  const dates = readDateQuery(request);
  if (!dates) {
    return errorResponse("Invalid dashboard date query", 400);
  }

  const query = new URLSearchParams(dates);
  let upstream: Response;

  try {
    upstream = await fetchBackend(`${DASHBOARD_PATH}?${query.toString()}`, {
      method: "GET",
      headers: {
        Accept: "application/json",
        Authorization: `Bearer ${accessToken}`,
      },
    });
  } catch {
    return errorResponse("Dashboard service unavailable", 503);
  }

  if (upstream.status === 401) {
    const response = errorResponse("Session expired or invalid", 401);
    clearSession(response, request);
    return response;
  }

  if (upstream.status === 403) {
    return errorResponse("Dashboard access is forbidden", 403);
  }

  if (upstream.status >= 500) {
    return errorResponse("Dashboard service unavailable", 502);
  }

  let data: unknown;
  try {
    data = await upstream.json();
  } catch {
    return errorResponse("Invalid dashboard service response", 502);
  }

  if (!upstream.ok) {
    const detail =
      isRecord(data) && typeof data.detail === "string"
        ? data.detail
        : "Dashboard request failed";
    return errorResponse(detail, upstream.status);
  }

  if (!isRecord(data)) {
    return errorResponse("Invalid dashboard service response", 502);
  }

  return NextResponse.json(data, {
    headers: { "Cache-Control": "no-store" },
  });
}
