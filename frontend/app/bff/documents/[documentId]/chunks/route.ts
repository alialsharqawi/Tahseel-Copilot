import { NextRequest, NextResponse } from "next/server";

import {
  bffErrorResponse,
  isUuid,
  proxyJsonBackendRequest,
} from "../../../../lib/bff-proxy";

export const runtime = "nodejs";

type RouteContext = {
  params: Promise<{
    documentId: string;
  }>;
};

export async function GET(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  const { documentId } = await context.params;
  if (!isUuid(documentId)) {
    return bffErrorResponse("Invalid document ID", 400);
  }

  return proxyJsonBackendRequest(request, {
    path: `/api/v1/documents/${documentId}/chunks`,
    method: "GET",
    serviceLabel: "Policy documents service",
  });
}
