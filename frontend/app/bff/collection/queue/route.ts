import { NextRequest, NextResponse } from "next/server";

import { proxyCustomerRequest } from "../../customers/proxy";

export const runtime = "nodejs";

// The queue is always calculated for the authenticated user's tenant. No query
// parameter from the browser (such as tenant_id or role) is forwarded.
export async function GET(request: NextRequest): Promise<NextResponse> {
  return proxyCustomerRequest(request, "/api/v1/collection/queue", "GET");
}
