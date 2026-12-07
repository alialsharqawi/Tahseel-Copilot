import { NextRequest, NextResponse } from "next/server";

import {
  bffErrorResponse,
  isPlainObject,
  proxyJsonBackendRequest,
  requireCsrf,
} from "../../lib/bff-proxy";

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

export async function GET(request: NextRequest): Promise<NextResponse> {
  return proxyJsonBackendRequest(request, {
    path: "/api/v1/users",
    method: "GET",
    serviceLabel: "User management service",
  });
}

export async function POST(request: NextRequest): Promise<NextResponse> {
  const csrfFailure = requireCsrf(request);
  if (csrfFailure) {
    return csrfFailure;
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return bffErrorResponse("Invalid JSON body", 400);
  }

  if (!isPlainObject(body)) {
    return bffErrorResponse("Invalid user payload", 400);
  }

  for (const key of Object.keys(body)) {
    if (!ALLOWED_FIELDS.has(key)) {
      return bffErrorResponse("Unsupported user field", 400);
    }
  }

  const { name, email, password, role } = body;
  const normalizedRole =
    typeof role === "string" && Object.prototype.hasOwnProperty.call(ROLE_NORMALIZATION, role)
      ? ROLE_NORMALIZATION[role]
      : null;

  if (
    typeof name !== "string" ||
    !name.trim() ||
    typeof email !== "string" ||
    !email.trim() ||
    typeof password !== "string" ||
    !password ||
    !normalizedRole
  ) {
    return bffErrorResponse("Invalid user fields", 400);
  }

  return proxyJsonBackendRequest(request, {
    path: "/api/v1/users",
    method: "POST",
    serviceLabel: "User management service",
    body: JSON.stringify({
      name: name.trim(),
      email: email.trim(),
      password,
      role: normalizedRole,
    }),
    csrfValidated: true,
  });
}
