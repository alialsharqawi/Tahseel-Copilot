import { NextRequest, NextResponse } from "next/server";

import {
  bffErrorResponse,
  isPlainObject,
  isUuid,
  proxyJsonBackendRequest,
  requireCsrf,
} from "../../../lib/bff-proxy";

export const runtime = "nodejs";

const ALLOWED_UPDATE_FIELDS = new Set([
  "assigned_to",
  "priority",
  "due_at",
  "status",
  "notes",
]);

type RouteContext = {
  params: Promise<{ taskId: string }>;
};

export async function PATCH(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  const csrfFailure = requireCsrf(request);
  if (csrfFailure) {
    return csrfFailure;
  }

  const { taskId } = await context.params;
  if (!isUuid(taskId)) {
    return bffErrorResponse("Invalid task ID", 400);
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return bffErrorResponse("Invalid JSON body", 400);
  }

  if (!isPlainObject(body)) {
    return bffErrorResponse("Invalid task update payload", 400);
  }

  const keys = Object.keys(body);
  if (keys.length === 0) {
    return bffErrorResponse("At least one field must be provided", 400);
  }

  for (const key of keys) {
    if (!ALLOWED_UPDATE_FIELDS.has(key)) {
      return bffErrorResponse("Unsupported task field", 400);
    }
  }

  const sanitized: Record<string, unknown> = {};

  if ("status" in body) {
    if (body.status !== "done" && body.status !== "cancelled") {
      return bffErrorResponse("Invalid task status", 400);
    }
    sanitized.status = body.status;
  }

  if ("priority" in body) {
    if (
      body.priority !== "HIGH" &&
      body.priority !== "MEDIUM" &&
      body.priority !== "LOW"
    ) {
      return bffErrorResponse("Invalid task priority", 400);
    }
    sanitized.priority = body.priority;
  }

  if ("due_at" in body) {
    if (typeof body.due_at !== "string" || !body.due_at.trim()) {
      return bffErrorResponse("Invalid due_at value", 400);
    }
    sanitized.due_at = body.due_at.trim();
  }

  if ("assigned_to" in body) {
    if (typeof body.assigned_to !== "string" || !isUuid(body.assigned_to)) {
      return bffErrorResponse("Invalid assigned_to user ID", 400);
    }
    sanitized.assigned_to = body.assigned_to;
  }

  if ("notes" in body) {
    if (body.notes !== null && typeof body.notes !== "string") {
      return bffErrorResponse("Invalid notes field", 400);
    }
    sanitized.notes = body.notes;
  }

  return proxyJsonBackendRequest(request, {
    path: `/api/v1/tasks/${taskId}`,
    method: "PATCH",
    serviceLabel: "Collection tasks service",
    body: JSON.stringify(sanitized),
    csrfValidated: true,
  });
}
