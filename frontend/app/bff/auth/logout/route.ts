import { NextRequest, NextResponse } from "next/server";

import { shouldUseSecureCookies } from "../../../lib/auth";
import { hasValidCsrfToken } from "../../../lib/csrf";

export const runtime = "nodejs";

const ACCESS_COOKIE = "tahseel_access_token";
const CSRF_COOKIE = "tahseel_csrf_token";

export async function POST(request: NextRequest): Promise<NextResponse> {
  if (!hasValidCsrfToken(request)) {
    return NextResponse.json(
      { detail: "Invalid CSRF token or request origin" },
      {
        status: 403,
        headers: { "Cache-Control": "no-store" },
      },
    );
  }

  const response = new NextResponse(null, {
    status: 204,
    headers: { "Cache-Control": "no-store" },
  });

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

  return response;
}
