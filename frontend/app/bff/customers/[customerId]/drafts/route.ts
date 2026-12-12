import { NextRequest, NextResponse } from "next/server";

import { hasValidCsrfToken } from "../../../../lib/csrf";
import {
  csrfInvalidResponse,
  isCustomerId,
  proxyCustomerRequest,
} from "../../proxy";

export const runtime = "nodejs";

type RouteContext = {
  params: Promise<{ customerId: string }>;
};

function routeError(detail: string, status: number): NextResponse {
  return NextResponse.json(
    { detail },
    { status, headers: { "Cache-Control": "no-store" } },
  );
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export async function POST(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  if (!hasValidCsrfToken(request)) {
    return csrfInvalidResponse();
  }

  const { customerId } = await context.params;
  if (!isCustomerId(customerId)) {
    return routeError("Invalid customer ID", 404);
  }

  let payload: unknown;
  try {
    payload = await request.json();
  } catch {
    return routeError("Invalid JSON request body", 400);
  }
  if (!isRecord(payload)) {
    return routeError("A valid draft request is required", 422);
  }

  const body = payload;
  if (
    Object.keys(body).some(
      (key) => !["invoice_id", "tone", "override_reminder_cap"].includes(key),
    ) ||
    typeof body.invoice_id !== "string" ||
    !isCustomerId(body.invoice_id) ||
    (body.tone !== undefined &&
      body.tone !== null &&
      body.tone !== "formal" &&
      body.tone !== "friendly" &&
      body.tone !== "firm") ||
    (body.override_reminder_cap !== undefined &&
      typeof body.override_reminder_cap !== "boolean")
  ) {
    return routeError("A valid invoice ID and supported tone are required", 422);
  }

  return proxyCustomerRequest(
    request,
    `/api/v1/customers/${customerId}/drafts`,
    "POST",
    JSON.stringify(body),
    { csrfValidated: true, timeoutMs: 60_000 },
  );
}
