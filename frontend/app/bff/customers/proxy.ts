import { NextRequest, NextResponse } from "next/server";

import { shouldUseSecureCookies } from "../../lib/auth";
import { fetchBackend } from "../../lib/backend";
import { hasValidCsrfToken } from "../../lib/csrf";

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

export function csrfInvalidResponse(): NextResponse {
  return errorResponse(
    "Invalid CSRF token or request origin",
    403,
    "csrf_invalid",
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

export function isCustomerId(value: string): boolean {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(
    value,
  );
}

export async function proxyCustomerRequest(
  request: NextRequest,
  path: string,
  method: "GET" | "POST" | "DELETE" | "PATCH",
  body?: string,
  options: { csrfValidated?: boolean; timeoutMs?: number } = {},
): Promise<NextResponse> {
  if (method !== "GET" && !options.csrfValidated && !hasValidCsrfToken(request)) {
    return csrfInvalidResponse();
  }

  const accessToken = request.cookies.get(ACCESS_COOKIE)?.value;
  if (!accessToken) {
    return errorResponse("Authentication required", 401);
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
      ...(options.timeoutMs === undefined ? {} : { timeoutMs: options.timeoutMs }),
    });
  } catch {
    return errorResponse("Customer service unavailable", 503);
  }

  if (upstream.status === 401) {
    const response = errorResponse("Session expired or invalid", 401);
    clearSession(response, request);
    return response;
  }

  if (upstream.status >= 500) {
    return errorResponse("Customer service unavailable", 502);
  }

  if (upstream.status === 204) {
    return NextResponse.json(
      { deleted: true },
      {
        status: 200,
        headers: { "Cache-Control": "no-store" },
      },
    );
  }

  let data: unknown;
  try {
    data = await upstream.json();
  } catch {
    return errorResponse("Invalid customer service response", 502);
  }

  return NextResponse.json(data, {
    status: upstream.status,
    headers: { "Cache-Control": "no-store" },
  });
}
