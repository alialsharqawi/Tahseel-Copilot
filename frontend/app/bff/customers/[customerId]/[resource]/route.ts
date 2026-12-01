import { NextRequest, NextResponse } from "next/server";

import { isCustomerId, proxyCustomerRequest } from "../../proxy";

export const runtime = "nodejs";

type Resource = "risk" | "notes" | "call-results" | "promises";

type RouteContext = {
  params: Promise<{ customerId: string; resource: string }>;
};

function isResource(value: string): value is Resource {
  return (
    value === "risk" ||
    value === "notes" ||
    value === "call-results" ||
    value === "promises"
  );
}

function routeError(detail: string, status: number): NextResponse {
  return NextResponse.json(
    { detail },
    { status, headers: { "Cache-Control": "no-store" } },
  );
}

async function getPath(
  context: RouteContext,
): Promise<{ customerId: string; resource: Resource } | null> {
  const { customerId, resource } = await context.params;
  if (!isCustomerId(customerId) || !isResource(resource)) {
    return null;
  }
  return { customerId, resource };
}

export async function GET(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  const route = await getPath(context);
  if (!route) {
    return routeError("Invalid customer resource", 404);
  }

  return proxyCustomerRequest(
    request,
    `/api/v1/customers/${route.customerId}/${route.resource}`,
    "GET",
  );
}

export async function POST(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  const route = await getPath(context);
  if (!route) {
    return routeError("Invalid customer resource", 404);
  }
  if (route.resource !== "notes" && route.resource !== "call-results") {
    return routeError("This customer resource cannot be created here", 405);
  }

  let payload: unknown;
  try {
    payload = await request.json();
  } catch {
    return routeError("Invalid JSON request body", 400);
  }

  if (
    typeof payload !== "object" ||
    payload === null ||
    Array.isArray(payload) ||
    !("text" in payload) ||
    typeof payload.text !== "string"
  ) {
    return routeError("A text field is required", 422);
  }

  return proxyCustomerRequest(
    request,
    `/api/v1/customers/${route.customerId}/${route.resource}`,
    "POST",
    JSON.stringify(payload),
  );
}
