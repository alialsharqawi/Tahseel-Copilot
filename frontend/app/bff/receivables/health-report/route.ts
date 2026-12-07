import { NextRequest, NextResponse } from "next/server";

import {
  bffErrorResponse,
  isIsoDate,
  proxyJsonBackendRequest,
} from "../../../lib/bff-proxy";

export const runtime = "nodejs";

export async function GET(request: NextRequest): Promise<NextResponse> {
  const params = request.nextUrl.searchParams;
  if (params.has("tenant_id") || params.has("role")) {
    return bffErrorResponse("Invalid health report query", 400);
  }

  const reportDates = params.getAll("report_date");
  if (reportDates.length > 1) {
    return bffErrorResponse("Invalid report_date parameter", 400);
  }
  const reportDate = reportDates[0] ?? null;
  if (reportDate !== null && !isIsoDate(reportDate)) {
    return bffErrorResponse("Invalid report_date parameter", 400);
  }

  const query = reportDate
    ? `?report_date=${encodeURIComponent(reportDate)}`
    : "";

  return proxyJsonBackendRequest(request, {
    path: `/api/v1/receivables/health-report${query}`,
    method: "GET",
    serviceLabel: "Receivables health report service",
  });
}
