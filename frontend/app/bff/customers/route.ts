import { NextRequest, NextResponse } from "next/server";

import { fetchBackend } from "../../lib/backend";

export const runtime = "nodejs";

const ACCESS_COOKIE = "tahseel_access_token";
const CSRF_COOKIE = "tahseel_csrf_token";

function clearSession(response: NextResponse): void {
  const secure = process.env.NODE_ENV === "production";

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
  const token = request.cookies.get(ACCESS_COOKIE)?.value;
  if (!token) {
    return NextResponse.json({ detail: "Authentication required" }, { status: 401 });
  }

  try {
    const upstream = await fetchBackend("/api/v1/customers", {
      headers: { Accept: "application/json", Authorization: `Bearer ${token}` },
    });
    if (upstream.status === 401) {
      const response = NextResponse.json(
        { detail: "Session expired or invalid" },
        { status: 401, headers: { "Cache-Control": "no-store" } },
      );
      clearSession(response);
      return response;
    }
    return new NextResponse(upstream.body, {
      status: upstream.status,
      headers: {
        "Cache-Control": "no-store",
        "Content-Type": upstream.headers.get("content-type") ?? "application/json",
      },
    });
  } catch {
    return NextResponse.json(
      { detail: "Customer service unavailable" },
      { status: 503, headers: { "Cache-Control": "no-store" } },
    );
  }
}
