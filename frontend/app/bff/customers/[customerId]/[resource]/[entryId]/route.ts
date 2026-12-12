import { NextRequest, NextResponse } from "next/server";

import { hasValidCsrfToken } from "../../../../../lib/csrf";
import {
  csrfInvalidResponse,
  isCustomerId,
  proxyCustomerRequest,
} from "../../../proxy";

export const runtime = "nodejs";

type DeletableResource = "notes" | "call-results" | "promises";

type RouteContext = {
  params: Promise<{ customerId: string; resource: string; entryId: string }>;
};

function isDeletableResource(value: string): value is DeletableResource {
  return value === "notes" || value === "call-results" || value === "promises";
}

function routeError(detail: string, status: number): NextResponse {
  return NextResponse.json(
    { detail },
    { status, headers: { "Cache-Control": "no-store" } },
  );
}

export async function DELETE(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  if (!hasValidCsrfToken(request)) {
    return csrfInvalidResponse();
  }

  const { customerId, resource, entryId } = await context.params;
  if (
    !isCustomerId(customerId) ||
    !isDeletableResource(resource) ||
    !isCustomerId(entryId)
  ) {
    return routeError("Invalid customer memory entry", 404);
  }

  return proxyCustomerRequest(
    request,
    `/api/v1/customers/${customerId}/${resource}/${entryId}`,
    "DELETE",
    undefined,
    { csrfValidated: true },
  );
}
