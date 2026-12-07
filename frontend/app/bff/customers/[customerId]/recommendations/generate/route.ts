import { NextRequest, NextResponse } from "next/server";

import {
  bffErrorResponse,
  isIsoDate,
  isPlainObject,
  isUuid,
  proxyJsonBackendRequest,
  requireCsrf,
} from "../../../../../lib/bff-proxy";

export const runtime = "nodejs";

const ALLOWED_FIELDS = new Set(["report_date", "include_draft"]);
const RECOMMENDATION_TIMEOUT_MS = 60_000;

type RouteContext = {
  params: Promise<{ customerId: string }>;
};

export async function POST(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  const csrfFailure = requireCsrf(request);
  if (csrfFailure) {
    return csrfFailure;
  }

  const { customerId } = await context.params;
  if (!isUuid(customerId)) {
    return bffErrorResponse("Invalid customer ID", 400);
  }

  const rawText = await request.text();
  let body: Record<string, unknown> = {};
  if (rawText.trim().length > 0) {
    let parsed: unknown;
    try {
      parsed = JSON.parse(rawText);
    } catch {
      return bffErrorResponse("Invalid JSON body", 400);
    }
    if (!isPlainObject(parsed)) {
      return bffErrorResponse("Invalid recommendation generation payload", 400);
    }
    body = parsed;
  }

  for (const key of Object.keys(body)) {
    if (!ALLOWED_FIELDS.has(key)) {
      return bffErrorResponse(
        "Unsupported recommendation generation field",
        400,
      );
    }
  }

  const { report_date, include_draft } = body;
  if (
    report_date !== undefined &&
    report_date !== null &&
    (typeof report_date !== "string" || !isIsoDate(report_date))
  ) {
    return bffErrorResponse("Invalid report_date", 400);
  }

  if (include_draft !== undefined && typeof include_draft !== "boolean") {
    return bffErrorResponse("include_draft must be a boolean", 422);
  }

  const sanitized: Record<string, unknown> = {
    ...(report_date !== undefined ? { report_date } : {}),
    ...(include_draft !== undefined ? { include_draft } : {}),
  };

  return proxyJsonBackendRequest(request, {
    path: `/api/v1/customers/${customerId}/recommendations/generate`,
    method: "POST",
    serviceLabel: "Recommendation service",
    body: JSON.stringify(sanitized),
    csrfValidated: true,
    timeoutMs: RECOMMENDATION_TIMEOUT_MS,
  });
}
