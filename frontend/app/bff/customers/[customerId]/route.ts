import { NextRequest, NextResponse } from "next/server";

import {
  bffErrorResponse,
  isPlainObject,
  isUuid,
  proxyJsonBackendRequest,
  requireCsrf,
} from "../../../lib/bff-proxy";
import { isCustomerId, proxyCustomerRequest } from "../proxy";

export const runtime = "nodejs";

type RouteContext = {
  params: Promise<{ customerId: string }>;
};

const ALLOWED_PATCH_FIELDS = new Set([
  "tier",
  "assigned_collector",
  "preferred_channel",
  "phone",
  "email",
  "contact_person",
  "sales_rep",
  "payment_terms",
  "credit_limit",
  "status",
]);

const VALID_TIERS = new Set(["strategic", "regular"]);
const VALID_CHANNELS = new Set(["call", "whatsapp", "email"]);
const VALID_STATUSES = new Set(["active", "inactive"]);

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

export async function PATCH(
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

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return bffErrorResponse("Invalid JSON body", 400);
  }

  if (!isPlainObject(body)) {
    return bffErrorResponse("Invalid customer update payload", 400);
  }

  const keys = Object.keys(body);
  if (keys.length === 0) {
    return bffErrorResponse("At least one field must be provided", 422);
  }

  const sanitized: Record<string, unknown> = {};
  for (const key of keys) {
    if (!ALLOWED_PATCH_FIELDS.has(key)) {
      return bffErrorResponse("Unsupported customer update field", 400);
    }

    const value = body[key];
    if (key === "tier") {
      if (typeof value !== "string" || !VALID_TIERS.has(value)) {
        return bffErrorResponse("Invalid customer tier", 422);
      }
      sanitized.tier = value;
    } else if (key === "status") {
      if (typeof value !== "string" || !VALID_STATUSES.has(value)) {
        return bffErrorResponse("Invalid customer status", 422);
      }
      sanitized.status = value;
    } else if (key === "preferred_channel") {
      if (
        value !== null &&
        (typeof value !== "string" || !VALID_CHANNELS.has(value))
      ) {
        return bffErrorResponse("Invalid preferred channel", 422);
      }
      sanitized.preferred_channel = value;
    } else if (key === "assigned_collector") {
      if (value !== null && (typeof value !== "string" || !isUuid(value))) {
        return bffErrorResponse("Invalid assigned collector ID", 422);
      }
      sanitized.assigned_collector = value;
    } else if (key === "payment_terms") {
      if (
        typeof value !== "string" ||
        value.trim().length === 0 ||
        value.length > 100
      ) {
        return bffErrorResponse("Invalid payment terms", 422);
      }
      sanitized.payment_terms = value;
    } else if (key === "credit_limit") {
      if (
        value !== null &&
        !(
          (typeof value === "string" && /^\d+(?:\.\d{1,2})?$/.test(value.trim())) ||
          (typeof value === "number" && Number.isFinite(value) && value >= 0)
        )
      ) {
        return bffErrorResponse("Invalid credit limit", 422);
      }
      sanitized.credit_limit =
        typeof value === "string" ? value.trim() : value;
    } else if (key === "email") {
      if (value !== null && (typeof value !== "string" || value.length > 320)) {
        return bffErrorResponse("Invalid email", 422);
      }
      sanitized.email = value;
    } else {
      // phone, contact_person, sales_rep
      if (value !== null && (typeof value !== "string" || value.length > 200)) {
        return bffErrorResponse(`Invalid ${key}`, 422);
      }
      sanitized[key] = value;
    }
  }

  return proxyJsonBackendRequest(request, {
    path: `/api/v1/customers/${customerId}`,
    method: "PATCH",
    serviceLabel: "Customer service",
    body: JSON.stringify(sanitized),
    csrfValidated: true,
  });
}
