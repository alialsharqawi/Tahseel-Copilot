import { NextRequest, NextResponse } from "next/server";

import {
  bffErrorResponse,
  isUuid,
  proxyJsonBackendRequest,
  requireCsrf,
} from "../../../../lib/bff-proxy";

export const runtime = "nodejs";

type RouteContext = {
  params: Promise<{ ruleId: string }>;
};

export async function POST(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  const csrfFailure = requireCsrf(request);
  if (csrfFailure) {
    return csrfFailure;
  }

  const { ruleId } = await context.params;
  if (!isUuid(ruleId)) {
    return bffErrorResponse("Invalid policy rule ID", 400);
  }

  return proxyJsonBackendRequest(request, {
    path: `/api/v1/policy-rules/${ruleId}/confirm`,
    method: "POST",
    serviceLabel: "Policy rules service",
    csrfValidated: true,
  });
}
