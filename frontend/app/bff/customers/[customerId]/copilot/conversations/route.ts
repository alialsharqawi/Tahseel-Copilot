import { NextRequest, NextResponse } from "next/server";

import {
  bffErrorResponse,
  isUuid,
  proxyJsonBackendRequest,
} from "../../../../../lib/bff-proxy";

export const runtime = "nodejs";

type RouteContext = {
  params: Promise<{ customerId: string }>;
};

export async function GET(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  const { customerId } = await context.params;
  if (!isUuid(customerId)) {
    return bffErrorResponse("Invalid customer ID", 400);
  }

  return proxyJsonBackendRequest(request, {
    path: `/api/v1/customers/${customerId}/copilot/conversations`,
    method: "GET",
    serviceLabel: "Customer copilot service",
  });
}
