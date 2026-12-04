import { NextRequest, NextResponse } from "next/server";

import { proxyCustomerRequest } from "../../customers/proxy";

export const runtime = "nodejs";

export async function GET(request: NextRequest): Promise<NextResponse> {
  return proxyCustomerRequest(
    request,
    "/api/v1/collection/recommendations",
    "GET",
  );
}
