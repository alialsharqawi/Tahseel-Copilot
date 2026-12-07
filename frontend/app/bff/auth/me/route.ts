import { randomBytes } from "node:crypto";
import { NextRequest, NextResponse } from "next/server";

import { shouldUseSecureCookies } from "../../../lib/auth";
import { fetchBackend } from "../../../lib/backend";

export const runtime = "nodejs";

const ACCESS_COOKIE = "tahseel_access_token";
const CSRF_COOKIE = "tahseel_csrf_token";
const CSRF_TOKEN_PATTERN = /^[a-f0-9]{64}$/;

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

export async function GET(request: NextRequest): Promise<NextResponse> {
  const accessToken = request.cookies.get(ACCESS_COOKIE)?.value;

  if (!accessToken) {
    return errorResponse("Authentication required", 401);
  }

  let upstream: Response;

  try {
    upstream = await fetchBackend("/api/v1/auth/me", {
      method: "GET",
      headers: {
        Authorization: `Bearer ${accessToken}`,
      },
    });
  } catch {
    return errorResponse("Authentication service unavailable", 503);
  }

  if (upstream.status === 401) {
    const response = errorResponse("Session expired or invalid", 401);
    clearSession(response, request);
    return response;
  }

  if (!upstream.ok) {
    return errorResponse(
      "Unable to verify the current session",
      upstream.status >= 500 ? 502 : upstream.status,
    );
  }

  let user: unknown;

  try {
    user = await upstream.json();
  } catch {
    return errorResponse("Invalid authentication service response", 502);
  }

  if (
    typeof user !== "object" ||
    user === null ||
    Array.isArray(user)
  ) {
    return errorResponse("Invalid authentication service response", 502);
  }

  const response = NextResponse.json(
    { user },
    {
      headers: { "Cache-Control": "no-store" },
    },
  );

  const existingCsrf = request.cookies.get(CSRF_COOKIE)?.value;
  if (!existingCsrf || !CSRF_TOKEN_PATTERN.test(existingCsrf)) {
    response.cookies.set(CSRF_COOKIE, randomBytes(32).toString("hex"), {
      httpOnly: false,
      secure: shouldUseSecureCookies(request),
      sameSite: "lax",
      path: "/",
    });
  }

  return response;
}
