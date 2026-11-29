import { NextRequest, NextResponse } from "next/server";

import { fetchBackend } from "../../../lib/backend";

export const runtime = "nodejs";

const ACCESS_COOKIE = "tahseel_access_token";
const CSRF_COOKIE = "tahseel_csrf_token";

function errorResponse(message: string, status: number): NextResponse {
  return NextResponse.json(
    { detail: message },
    {
      status,
      headers: { "Cache-Control": "no-store" },
    },
  );
}

function clearSession(response: NextResponse): void {
  response.cookies.set(ACCESS_COOKIE, "", {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax",
    path: "/",
    maxAge: 0,
  });

  response.cookies.set(CSRF_COOKIE, "", {
    httpOnly: false,
    secure: process.env.NODE_ENV === "production",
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
    clearSession(response);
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

  return NextResponse.json(
    { user },
    {
      headers: { "Cache-Control": "no-store" },
    },
  );
}
