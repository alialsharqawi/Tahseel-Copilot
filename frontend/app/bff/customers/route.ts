import { NextRequest, NextResponse } from "next/server";

import { fetchBackend } from "../../lib/backend";

export const runtime = "nodejs";

export async function GET(request: NextRequest): Promise<NextResponse> {
  const token = request.cookies.get("tahseel_access_token")?.value;
  if (!token) {
    return NextResponse.json({ detail: "Authentication required" }, { status: 401 });
  }

  try {
    const upstream = await fetchBackend("/api/v1/customers", {
      headers: { Accept: "application/json", Authorization: `Bearer ${token}` },
    });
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
