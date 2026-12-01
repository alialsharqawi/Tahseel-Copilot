import { NextRequest, NextResponse } from "next/server";

import { proxyCustomerRequest } from "./proxy";

export const runtime = "nodejs";

export async function GET(request: NextRequest): Promise<NextResponse> {
  return proxyCustomerRequest(request, "/api/v1/customers", "GET");
}
