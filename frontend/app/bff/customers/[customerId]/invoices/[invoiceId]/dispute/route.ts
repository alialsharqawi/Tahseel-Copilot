import { NextRequest, NextResponse } from "next/server";

import {
  bffErrorResponse,
  isPlainObject,
  isUuid,
  proxyJsonBackendRequest,
  requireCsrf,
} from "../../../../../../lib/bff-proxy";

export const runtime = "nodejs";

const ALLOWED_FIELDS = new Set(["disputed", "reason"]);

type RouteContext = {
  params: Promise<{
    customerId: string;
    invoiceId: string;
  }>;
};

export async function PATCH(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  const csrfFailure = requireCsrf(request);
  if (csrfFailure) {
    return csrfFailure;
  }

  const { customerId, invoiceId } = await context.params;
  if (!isUuid(customerId) || !isUuid(invoiceId)) {
    return bffErrorResponse("Invalid customer or invoice ID", 400);
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return bffErrorResponse("Invalid JSON body", 400);
  }

  if (!isPlainObject(body)) {
    return bffErrorResponse("Invalid dispute payload", 400);
  }

  for (const key of Object.keys(body)) {
    if (!ALLOWED_FIELDS.has(key)) {
      return bffErrorResponse("Unsupported dispute payload field", 400);
    }
  }

  const { disputed, reason } = body;
  if (typeof disputed !== "boolean") {
    return bffErrorResponse("disputed must be a boolean", 400);
  }

  if (
    reason !== undefined &&
    reason !== null &&
    (typeof reason !== "string" || reason.length > 1000)
  ) {
    return bffErrorResponse("reason must be a string up to 1000 characters", 400);
  }

  const sanitized: { disputed: boolean; reason?: string | null } = {
    disputed,
    ...(reason !== undefined ? { reason } : {}),
  };

  return proxyJsonBackendRequest(request, {
    path: `/api/v1/customers/${customerId}/invoices/${invoiceId}/dispute`,
    method: "PATCH",
    serviceLabel: "Invoice dispute service",
    body: JSON.stringify(sanitized),
    csrfValidated: true,
  });
}
