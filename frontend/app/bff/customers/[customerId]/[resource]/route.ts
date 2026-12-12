import { NextRequest, NextResponse } from "next/server";

import { hasValidCsrfToken } from "../../../../lib/csrf";
import {
  csrfInvalidResponse,
  isCustomerId,
  proxyCustomerRequest,
} from "../../proxy";

export const runtime = "nodejs";

type Resource =
  | "risk"
  | "notes"
  | "call-results"
  | "promises"
  | "invoices"
  | "payments";

type RouteContext = {
  params: Promise<{ customerId: string; resource: string }>;
};

const ALLOWED_NOTE_KEYS = new Set(["text"]);
const ALLOWED_PROMISE_KEYS = new Set([
  "invoice_id",
  "promised_amount",
  "promise_date",
]);

function isResource(value: string): value is Resource {
  return (
    value === "risk" ||
    value === "notes" ||
    value === "call-results" ||
    value === "promises" ||
    value === "invoices" ||
    value === "payments"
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

  const liveSuffix =
    route.resource === "risk" &&
    request.nextUrl.searchParams.get("live") !== "false"
      ? "?live=true"
      : "";

  return proxyCustomerRequest(
    request,
    `/api/v1/customers/${route.customerId}/${route.resource}${liveSuffix}`,
    "GET",
  );
}

export async function POST(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  if (!hasValidCsrfToken(request)) {
    return csrfInvalidResponse();
  }

  const route = await getPath(context);
  if (!route) {
    return routeError("Invalid customer resource", 404);
  }
  if (
    route.resource !== "notes" &&
    route.resource !== "call-results" &&
    route.resource !== "promises"
  ) {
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
    Array.isArray(payload)
  ) {
    return routeError("A valid customer resource payload is required", 422);
  }

  const keys = Object.keys(payload);
  if (route.resource === "notes" || route.resource === "call-results") {
    if (
      keys.some((key) => !ALLOWED_NOTE_KEYS.has(key)) ||
      !("text" in payload) ||
      typeof payload.text !== "string"
    ) {
      return routeError("A text field is required", 422);
    }
  } else if (
    keys.some((key) => !ALLOWED_PROMISE_KEYS.has(key)) ||
    !("invoice_id" in payload) ||
    typeof payload.invoice_id !== "string" ||
    !isCustomerId(payload.invoice_id) ||
    !("promised_amount" in payload) ||
    (typeof payload.promised_amount !== "string" &&
      typeof payload.promised_amount !== "number") ||
    !("promise_date" in payload) ||
    typeof payload.promise_date !== "string"
  ) {
    return routeError("Invoice, amount, and promise date are required", 422);
  }

  return proxyCustomerRequest(
    request,
    `/api/v1/customers/${route.customerId}/${route.resource}`,
    "POST",
    JSON.stringify(payload),
    { csrfValidated: true },
  );
}
