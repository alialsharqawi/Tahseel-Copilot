import { NextRequest, NextResponse } from "next/server";

import {
  bffErrorResponse,
  isPlainObject,
  isUuid,
  proxyJsonBackendRequest,
  requireCsrf,
} from "../../lib/bff-proxy";

export const runtime = "nodejs";

const ALLOWED_CREATE_FIELDS = new Set([
  "recommendation_id",
  "due_at",
  "assigned_to",
  "notes",
]);

export async function GET(request: NextRequest): Promise<NextResponse> {
  return proxyJsonBackendRequest(request, {
    path: "/api/v1/tasks",
    method: "GET",
    serviceLabel: "Collection tasks service",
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
    return bffErrorResponse("Invalid task payload", 400);
  }

  for (const key of Object.keys(body)) {
    if (!ALLOWED_CREATE_FIELDS.has(key)) {
      return bffErrorResponse("Unsupported task field", 400);
    }
  }

  const { recommendation_id, due_at, assigned_to, notes } = body;
  if (
    typeof recommendation_id !== "string" ||
    !isUuid(recommendation_id) ||
    typeof due_at !== "string" ||
    !due_at.trim()
  ) {
    return bffErrorResponse("Valid recommendation_id and due_at are required", 400);
  }

  const payload: Record<string, unknown> = {
    recommendation_id,
    due_at: due_at.trim(),
  };

  if (assigned_to !== undefined && assigned_to !== null && assigned_to !== "") {
    if (typeof assigned_to !== "string" || !isUuid(assigned_to)) {
      return bffErrorResponse("Invalid assigned_to user ID", 400);
    }
    payload.assigned_to = assigned_to;
  }

  if (notes !== undefined && notes !== null) {
    if (typeof notes !== "string") {
      return bffErrorResponse("Invalid notes field", 400);
    }
    if (notes.trim()) {
      payload.notes = notes.trim();
    }
  }

  return proxyJsonBackendRequest(request, {
    path: "/api/v1/tasks",
    method: "POST",
    serviceLabel: "Collection tasks service",
    body: JSON.stringify(payload),
    csrfValidated: true,
  });
}
