import { NextRequest, NextResponse } from "next/server";

import {
  bffErrorResponse,
  isUuid,
  proxyJsonBackendRequest,
} from "../../../../../../lib/bff-proxy";

export const runtime = "nodejs";

type RouteContext = {
  params: Promise<{
    customerId: string;
    conversationId: string;
  }>;
};

export async function GET(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  const { customerId, conversationId } = await context.params;
  if (!isUuid(customerId) || !isUuid(conversationId)) {
    return bffErrorResponse("Invalid customer or conversation ID", 400);
  }

  return proxyJsonBackendRequest(request, {
    path: `/api/v1/customers/${customerId}/copilot/conversations/${conversationId}`,
    method: "GET",
    serviceLabel: "Customer copilot service",
  });
}
