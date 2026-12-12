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

const ALLOWED_FIELDS = new Set([
  "query",
  "language",
  "report_date",
  "conversation_id",
]);

const COPILOT_TIMEOUT_MS = 90_000;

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

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return bffErrorResponse("Invalid JSON body", 400);
  }

  if (!isPlainObject(body)) {
    return bffErrorResponse("Invalid copilot request payload", 400);
  }

  for (const key of Object.keys(body)) {
    if (!ALLOWED_FIELDS.has(key)) {
      return bffErrorResponse("Unsupported copilot payload field", 400);
    }
  }

  const { query, language, report_date, conversation_id } = body;
  if (
    typeof query !== "string" ||
    query.trim().length === 0 ||
    query.length > 2000
  ) {
    return bffErrorResponse("A non-empty query up to 2000 characters is required", 422);
  }

  if (language !== "English" && language !== "Arabic") {
    return bffErrorResponse("language must be English or Arabic", 422);
  }

  if (
    report_date !== undefined &&
    report_date !== null &&
    (typeof report_date !== "string" || !isIsoDate(report_date))
  ) {
    return bffErrorResponse("Invalid report_date", 400);
  }

  if (
    conversation_id !== undefined &&
    conversation_id !== null &&
    (typeof conversation_id !== "string" || !isUuid(conversation_id))
  ) {
    return bffErrorResponse("Invalid conversation_id", 400);
  }

  const sanitized: Record<string, unknown> = {
    query: query.trim(),
    language,
    ...(report_date !== undefined ? { report_date } : {}),
    ...(conversation_id !== undefined ? { conversation_id } : {}),
  };

  return proxyJsonBackendRequest(request, {
    path: `/api/v1/customers/${customerId}/copilot/ask`,
    method: "POST",
    serviceLabel: "Customer copilot service",
    body: JSON.stringify(sanitized),
    csrfValidated: true,
    timeoutMs: COPILOT_TIMEOUT_MS,
  });
}
