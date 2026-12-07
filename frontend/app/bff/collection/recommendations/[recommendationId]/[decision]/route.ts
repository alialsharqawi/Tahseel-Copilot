import { NextRequest, NextResponse } from "next/server";

import { hasValidCsrfToken } from "../../../../../lib/csrf";
import {
  csrfInvalidResponse,
  isCustomerId,
  proxyCustomerRequest,
} from "../../../../customers/proxy";

export const runtime = "nodejs";

type RouteContext = {
  params: Promise<{ recommendationId: string; decision: string }>;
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

  const { recommendationId, decision } = await context.params;
  if (
    !isCustomerId(recommendationId) ||
    (decision !== "approve" && decision !== "reject")
  ) {
    return routeError("Invalid recommendation decision path", 404);
  }

  let payload: unknown;
  try {
    payload = await request.json();
  } catch {
    return routeError("Invalid JSON request body", 400);
  }
  if (!isRecord(payload)) {
    return routeError("A valid recommendation decision is required", 422);
  }

  const body = payload;
  const allowedFields =
    decision === "approve" ? ["edited_text", "reason"] : ["reason"];
  if (Object.keys(body).some((key) => !allowedFields.includes(key))) {
    return routeError("Unsupported recommendation decision fields", 422);
  }

  if (decision === "reject") {
    if (
      typeof body.reason !== "string" ||
      !body.reason.trim() ||
      body.reason.length > 5000
    ) {
      return routeError("A rejection reason is required", 422);
    }
  } else if (
    (body.edited_text !== undefined &&
      (typeof body.edited_text !== "string" ||
        !body.edited_text.trim() ||
        body.edited_text.length > 5000)) ||
    (body.reason !== undefined &&
      (typeof body.reason !== "string" || body.reason.length > 5000)) ||
    (body.edited_text !== undefined &&
      (typeof body.reason !== "string" || !body.reason.trim()))
  ) {
    return routeError("A valid edit and reason are required", 422);
  }

  return proxyCustomerRequest(
    request,
    `/api/v1/collection/recommendations/${recommendationId}/${decision}`,
    "POST",
    JSON.stringify(body),
    { csrfValidated: true },
  );
}
