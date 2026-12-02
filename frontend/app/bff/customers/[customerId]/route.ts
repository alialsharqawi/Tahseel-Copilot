import { NextRequest, NextResponse } from "next/server";

import { isCustomerId, proxyCustomerRequest } from "../proxy";

export const runtime = "nodejs";

type RouteContext = {
  params: Promise<{ customerId: string }>;
};

export async function GET(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  const { customerId } = await context.params;
  if (!isCustomerId(customerId)) {
    return NextResponse.json(
      { detail: "Invalid customer ID" },
      { status: 400, headers: { "Cache-Control": "no-store" } },
    );
  }

  return proxyCustomerRequest(
    request,
    `/api/v1/customers/${customerId}`,
    "GET",
  );
}
