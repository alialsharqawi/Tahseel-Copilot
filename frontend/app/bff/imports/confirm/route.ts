import { NextRequest, NextResponse } from "next/server";

import { shouldUseSecureCookies } from "../../../lib/auth";
import { hasValidCsrfToken } from "../../../lib/csrf";
import { fetchBackend } from "../../../lib/backend";

export const runtime = "nodejs";

const ACCESS_COOKIE = "tahseel_access_token";
const ACCESS_PATH = "/api/v1/imports/confirm";
const CSRF_COOKIE = "tahseel_csrf_token";
const CONFIRM_FIELDS = new Set([
  "preview_token",
  "skip_rows",
  "skip_payment_rows",
]);

type ConfirmRequest = {
  preview_token: string;
  skip_rows: number[];
  skip_payment_rows?: number[];
};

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

function isConfirmRequest(value: unknown): value is ConfirmRequest {
  if (
    typeof value !== "object" ||
    value === null ||
    Array.isArray(value) ||
    Object.keys(value).some((key) => !CONFIRM_FIELDS.has(key))
  ) {
    return false;
  }

  const payload = value as Record<string, unknown>;
  return (
    typeof payload.preview_token === "string" &&
    payload.preview_token.length > 0 &&
    isSourceRowNumbers(payload.skip_rows) &&
    (payload.skip_payment_rows === undefined ||
      isSourceRowNumbers(payload.skip_payment_rows))
  );
}

function isSourceRowNumbers(value: unknown): value is number[] {
  return (
    Array.isArray(value) &&
    value.every(
      (row) => typeof row === "number" && Number.isSafeInteger(row) && row >= 2,
    )
  );
}

export async function POST(request: NextRequest): Promise<NextResponse> {
  if (!hasValidCsrfToken(request)) {
    return errorResponse(
      "Invalid CSRF token or request origin",
      403,
      "csrf_invalid",
    );
  }

  const accessToken = request.cookies.get(ACCESS_COOKIE)?.value;
  if (!accessToken) {
    return errorResponse("Authentication required", 401);
  }

  let payload: unknown;
  try {
    payload = await request.json();
  } catch {
    return errorResponse("Invalid import confirmation request", 400);
  }

  if (!isConfirmRequest(payload)) {
    return errorResponse("Invalid import confirmation request", 400);
  }

  const body = new FormData();
  body.append("preview_token", payload.preview_token);
  body.append("skip_rows", JSON.stringify(payload.skip_rows));
  body.append(
    "skip_payment_rows",
    JSON.stringify(payload.skip_payment_rows ?? []),
  );

  let upstream: Response;
  try {
    upstream = await fetchBackend(ACCESS_PATH, {
      method: "POST",
      headers: {
        Accept: "application/json",
        Authorization: `Bearer ${accessToken}`,
      },
      body,
      timeoutMs: 60_000,
    });
  } catch {
    return errorResponse("Import service unavailable", 503);
  }

  if (upstream.status === 401) {
    const response = errorResponse("Session expired or invalid", 401);
    clearSession(response, request);
    return response;
  }

  if (upstream.status >= 500) {
    return errorResponse("Import service unavailable", 502);
  }

  let data: unknown;
  try {
    data = await upstream.json();
  } catch {
    return errorResponse("Invalid import service response", 502);
  }

  return NextResponse.json(data, {
    status: upstream.status,
    headers: { "Cache-Control": "no-store" },
  });
}
