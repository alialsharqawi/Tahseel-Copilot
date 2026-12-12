import { NextRequest, NextResponse } from "next/server";

import { shouldUseSecureCookies } from "../../../../../lib/auth";
import { fetchBackend } from "../../../../../lib/backend";
import { hasValidCsrfToken } from "../../../../../lib/csrf";
import { isCustomerId } from "../../../proxy";

export const runtime = "nodejs";

const ACCESS_COOKIE = "tahseel_access_token";
const CSRF_COOKIE = "tahseel_csrf_token";

function errorResponse(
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

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ customerId: string }> },
): Promise<NextResponse> {
  if (!hasValidCsrfToken(request)) {
    return errorResponse(
      "Invalid CSRF token or request origin",
      403,
      "csrf_invalid",
    );
  }

  const token = request.cookies.get(ACCESS_COOKIE)?.value;
  const { customerId } = await context.params;
  if (!token) {
    return errorResponse("Authentication required", 401);
  }
  if (!isCustomerId(customerId)) {
    return errorResponse("Invalid customer ID", 400);
  }

  let payload: unknown;
  try {
    payload = await request.json();
  } catch {
    return errorResponse("Invalid request body", 400);
  }
  if (
    typeof payload !== "object" ||
    payload === null ||
    Array.isArray(payload) ||
    Object.keys(payload).some((key) => !["query", "language"].includes(key)) ||
    typeof (payload as Record<string, unknown>).query !== "string" ||
    !["English", "Arabic"].includes(
      String((payload as Record<string, unknown>).language),
    )
  ) {
    return errorResponse("Invalid request body", 400);
  }

  let upstream: Response;
  try {
    upstream = await fetchBackend(`/api/v1/customers/${customerId}/agent/ask`, {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify(payload),
      timeoutMs: 60_000,
    });
  } catch {
    return errorResponse("Customer memory service unavailable", 503);
  }

  if (upstream.status === 401) {
    const response = errorResponse("Session expired or invalid", 401);
    clearSession(response, request);
    return response;
  }

  if (upstream.status >= 500) {
    return errorResponse("Customer memory service unavailable", 502);
  }

  let content: unknown;
  try {
    content = await upstream.json();
  } catch {
    return errorResponse("Invalid customer memory service response", 502);
  }

  return NextResponse.json(content, {
    status: upstream.status,
    headers: { "Cache-Control": "no-store" },
  });
}
