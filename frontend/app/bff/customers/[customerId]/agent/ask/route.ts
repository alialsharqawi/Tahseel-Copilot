import { NextRequest, NextResponse } from "next/server";

import { hasValidCsrfToken } from "../../../../../../lib/csrf";
import { fetchBackend } from "../../../../../../lib/backend";

export const runtime = "nodejs";

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ customerId: string }> },
): Promise<NextResponse> {
  if (!hasValidCsrfToken(request)) {
    return NextResponse.json(
      { detail: "Invalid CSRF token or request origin" },
      { status: 403, headers: { "Cache-Control": "no-store" } },
    );
  }

  const token = request.cookies.get("tahseel_access_token")?.value;
  const { customerId } = await context.params;
  if (!token) {
    return NextResponse.json({ detail: "Authentication required" }, { status: 401 });
  }
  if (!uuidPattern.test(customerId)) {
    return NextResponse.json({ detail: "Invalid customer ID" }, { status: 400 });
  }

  let payload: unknown;
  try {
    payload = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid request body" }, { status: 400 });
  }
  if (
    typeof payload !== "object" ||
    payload === null ||
    Array.isArray(payload) ||
    Object.keys(payload).some((key) => !["query", "language"].includes(key)) ||
    typeof (payload as Record<string, unknown>).query !== "string" ||
    !["English", "Arabic"].includes(String((payload as Record<string, unknown>).language))
  ) {
    return NextResponse.json({ detail: "Invalid request body" }, { status: 400 });
  }

  try {
    const upstream = await fetchBackend(
      `/api/v1/customers/${customerId}/agent/ask`,
      {
        method: "POST",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify(payload),
      },
    );
    const content = await upstream.json().catch(() => null);
    return NextResponse.json(content, {
      status: upstream.status,
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Customer memory service unavailable" },
      { status: 503, headers: { "Cache-Control": "no-store" } },
    );
  }
}
