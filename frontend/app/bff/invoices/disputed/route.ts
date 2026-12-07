import { NextRequest, NextResponse } from "next/server";

import {
  bffErrorResponse,
  isIsoDate,
  proxyJsonBackendRequest,
} from "../../../lib/bff-proxy";

export const runtime = "nodejs";

export async function GET(request: NextRequest): Promise<NextResponse> {
  const reportDate = request.nextUrl.searchParams.get("report_date");
  if (reportDate !== null && !isIsoDate(reportDate)) {
    return bffErrorResponse("Invalid report_date parameter", 400);
  }

  const query = reportDate
    ? `?report_date=${encodeURIComponent(reportDate)}`
    : "";

  return proxyJsonBackendRequest(request, {
    path: `/api/v1/invoices/disputed${query}`,
    method: "GET",
    serviceLabel: "Disputed invoices service",
  });
}
