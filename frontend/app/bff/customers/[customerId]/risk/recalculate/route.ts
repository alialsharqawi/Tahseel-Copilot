import { NextRequest, NextResponse } from "next/server";

import {
  bffErrorResponse,
  isIsoDate,
  isUuid,
  proxyJsonBackendRequest,
  requireCsrf,
} from "../../../../../lib/bff-proxy";

export const runtime = "nodejs";

type RouteContext = {
  params: Promise<{ customerId: string }>;
};

export async function POST(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  const csrfFailure = requireCsrf(request);
  if (csrfFailure) {
    return csrfFailure;
  }

  const { customerId } = await context.params;
  if (!isUuid(customerId)) {
    return bffErrorResponse("Invalid customer ID", 400);
  }

  const reportDates = request.nextUrl.searchParams.getAll("report_date");
  if (reportDates.length !== 1 || !isIsoDate(reportDates[0])) {
    return bffErrorResponse("A valid ISO report_date query parameter is required", 400);
  }

  return proxyJsonBackendRequest(request, {
    path: `/api/v1/customers/${customerId}/risk/recalculate?report_date=${encodeURIComponent(
      reportDates[0],
    )}`,
    method: "POST",
    serviceLabel: "Risk service",
    csrfValidated: true,
  });
}
