import { randomBytes } from "node:crypto";
import { NextRequest, NextResponse } from "next/server";

import { shouldUseSecureCookies } from "../../../lib/auth";
import { fetchBackend } from "../../../lib/backend";
import { isAllowedOrigin } from "../../../lib/origins";

export const runtime = "nodejs";

const ACCESS_COOKIE = "tahseel_access_token";
const CSRF_COOKIE = "tahseel_csrf_token";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function errorResponse(message: string, status: number): NextResponse {
  return NextResponse.json(
    { detail: message },
    {
      status,
      headers: { "Cache-Control": "no-store" },
    },
  );
}

export async function POST(request: NextRequest): Promise<NextResponse> {
  const origin = request.headers.get("origin");

  if (!isAllowedOrigin(origin)) {
    return errorResponse("Invalid request origin", 403);
  }

  let body: unknown;

  try {
    body = await request.json();
  } catch {
    return errorResponse("Invalid JSON body", 400);
  }

  if (!isRecord(body)) {
    return errorResponse("Invalid login payload", 400);
  }

  const { email, password, tenant_id } = body;

  if (
    typeof email !== "string" ||
    !email.trim() ||
    typeof password !== "string" ||
    !password ||
    (tenant_id !== undefined &&
      tenant_id !== null &&
      typeof tenant_id !== "string")
  ) {
    return errorResponse("Email and password are required", 400);
  }

  let upstream: Response;

  try {
    upstream = await fetchBackend("/api/v1/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password, tenant_id }),
    });
  } catch {
    return errorResponse("Authentication service unavailable", 503);
  }

  let data: unknown;

  try {
    data = await upstream.json();
  } catch {
    return errorResponse("Invalid authentication service response", 502);
  }

  if (!upstream.ok) {
    const detail =
      isRecord(data) && typeof data.detail === "string"
        ? data.detail
        : "Authentication failed";

    return errorResponse(
      detail,
      upstream.status >= 500 ? 502 : upstream.status,
    );
  }

  if (
    !isRecord(data) ||
    typeof data.access_token !== "string" ||
    !data.access_token ||
    typeof data.expires_in !== "number" ||
    !Number.isFinite(data.expires_in) ||
    data.expires_in <= 0 ||
    !isRecord(data.user)
  ) {
    return errorResponse("Invalid authentication service response", 502);
  }

  const csrfToken = randomBytes(32).toString("hex");
  const secure = shouldUseSecureCookies(request);

  const response = NextResponse.json(
    {
      user: data.user,
      csrfToken,
    },
    {
      headers: { "Cache-Control": "no-store" },
    },
  );

  response.cookies.set(ACCESS_COOKIE, data.access_token, {
    httpOnly: true,
    secure,
    sameSite: "lax",
    path: "/",
    maxAge: Math.floor(data.expires_in),
  });

  response.cookies.set(CSRF_COOKIE, csrfToken, {
    httpOnly: false,
    secure,
    sameSite: "lax",
    path: "/",
    maxAge: Math.floor(data.expires_in),
  });

  return response;
}
