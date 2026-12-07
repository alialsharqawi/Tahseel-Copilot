import { NextRequest, NextResponse } from "next/server";

import {
  bffErrorResponse,
  isPlainObject,
  isUuid,
  proxyJsonBackendRequest,
  requireCsrf,
} from "../../../lib/bff-proxy";

export const runtime = "nodejs";

const ALLOWED_FIELDS = new Set(["name", "email", "password", "role"]);

const ROLE_NORMALIZATION: Record<string, "OWNER" | "FINANCE_MANAGER" | "COLLECTOR"> = {
  OWNER: "OWNER",
  FINANCE_MANAGER: "FINANCE_MANAGER",
  COLLECTOR: "COLLECTOR",
  owner: "OWNER",
  finance_manager: "FINANCE_MANAGER",
  collector: "COLLECTOR",
};

type RouteContext = {
  params: Promise<{ userId: string }>;
};

export async function PATCH(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  const csrfFailure = requireCsrf(request);
  if (csrfFailure) {
    return csrfFailure;
  }

  const { userId } = await context.params;
  if (!isUuid(userId)) {
    return bffErrorResponse("Invalid user ID", 400);
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return bffErrorResponse("Invalid JSON body", 400);
  }

  if (!isPlainObject(body)) {
    return bffErrorResponse("Invalid user update payload", 400);
  }

  const keys = Object.keys(body);
  if (keys.length === 0) {
    return bffErrorResponse("At least one field must be provided", 400);
  }

  for (const key of keys) {
    if (!ALLOWED_FIELDS.has(key)) {
      return bffErrorResponse("Unsupported user field", 400);
    }
  }

  const sanitized: Record<string, string> = {};

  if ("name" in body) {
    if (typeof body.name !== "string" || !body.name.trim()) {
      return bffErrorResponse("Invalid name", 400);
    }
    sanitized.name = body.name.trim();
  }

  if ("email" in body) {
    if (typeof body.email !== "string" || !body.email.trim()) {
      return bffErrorResponse("Invalid email", 400);
    }
    sanitized.email = body.email.trim();
  }

  if ("password" in body) {
    if (typeof body.password !== "string" || !body.password) {
      return bffErrorResponse("Invalid password", 400);
    }
    sanitized.password = body.password;
  }

  if ("role" in body) {
    const normalizedRole =
      typeof body.role === "string" &&
      Object.prototype.hasOwnProperty.call(ROLE_NORMALIZATION, body.role)
        ? ROLE_NORMALIZATION[body.role]
        : null;
    if (!normalizedRole) {
      return bffErrorResponse("Invalid role", 400);
    }
    sanitized.role = normalizedRole;
  }

  return proxyJsonBackendRequest(request, {
    path: `/api/v1/users/${userId}`,
    method: "PATCH",
    serviceLabel: "User management service",
    body: JSON.stringify(sanitized),
    csrfValidated: true,
  });
}
