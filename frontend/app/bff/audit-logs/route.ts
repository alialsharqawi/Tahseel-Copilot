import { NextRequest, NextResponse } from "next/server";

import { fetchBackend } from "../../lib/backend";
import {
  bffErrorResponse,
  clearSessionCookies,
  isPlainObject,
  readAccessToken,
} from "../../lib/bff-proxy";

export const runtime = "nodejs";

export async function GET(request: NextRequest): Promise<NextResponse> {
  const accessToken = readAccessToken(request);
  if (!accessToken) {
    return bffErrorResponse("Authentication required", 401);
  }

  const params = new URLSearchParams();
  const action = request.nextUrl.searchParams.get("action");
  const entityType = request.nextUrl.searchParams.get("entity_type");
  const limit = request.nextUrl.searchParams.get("limit");

  if (action !== null) {
    const trimmed = action.trim();
    if (trimmed.length > 120) {
      return bffErrorResponse("Invalid action filter", 400);
    }
    if (trimmed) {
      params.set("action", trimmed);
    }
  }

  if (entityType !== null) {
    const trimmed = entityType.trim();
    if (trimmed.length > 120) {
      return bffErrorResponse("Invalid entity_type filter", 400);
    }
    if (trimmed) {
      params.set("entity_type", trimmed);
    }
  }

  if (limit !== null && limit.trim() !== "") {
    if (!/^\d+$/.test(limit.trim())) {
      return bffErrorResponse("Invalid limit parameter", 400);
    }
    const parsedLimit = Number.parseInt(limit.trim(), 10);
    if (parsedLimit < 1 || parsedLimit > 500) {
      return bffErrorResponse("limit must be between 1 and 500", 400);
    }
    params.set("limit", String(parsedLimit));
  }

  const query = params.toString();
  const path = query ? `/api/v1/audit-logs?${query}` : "/api/v1/audit-logs";

  let upstream: Response;
  try {
    upstream = await fetchBackend(path, {
      method: "GET",
      headers: {
        Accept: "application/json",
        Authorization: `Bearer ${accessToken}`,
      },
    });
  } catch {
    return bffErrorResponse("Audit log service unavailable", 503);
  }

  if (upstream.status === 401) {
    const response = bffErrorResponse("Session expired or invalid", 401);
    clearSessionCookies(response, request);
    return response;
  }

  if (upstream.status === 404) {
    return NextResponse.json(
      { availability: "pending_backend", items: [] },
      {
        status: 200,
        headers: { "Cache-Control": "no-store" },
      },
    );
  }

  if (upstream.status >= 500) {
    return bffErrorResponse(
      "Audit log service unavailable",
      upstream.status === 503 ? 503 : 502,
    );
  }

  let data: unknown;
  try {
    data = await upstream.json();
  } catch {
    return bffErrorResponse("Invalid audit log service response", 502);
  }

  if (!upstream.ok) {
    return NextResponse.json(data, {
      status: upstream.status,
      headers: { "Cache-Control": "no-store" },
    });
  }

  if (Array.isArray(data)) {
    return NextResponse.json(
      { availability: "available", items: data },
      {
        status: 200,
        headers: { "Cache-Control": "no-store" },
      },
    );
  }

  if (isPlainObject(data) && Array.isArray(data.items)) {
    return NextResponse.json(
      { availability: "available", items: data.items },
      {
        status: 200,
        headers: { "Cache-Control": "no-store" },
      },
    );
  }

  return bffErrorResponse("Invalid audit log service response", 502);
}
