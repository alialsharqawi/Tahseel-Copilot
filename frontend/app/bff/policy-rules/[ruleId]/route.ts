import { NextRequest, NextResponse } from "next/server";

import {
  bffErrorResponse,
  isPlainObject,
  isUuid,
  proxyJsonBackendRequest,
  requireCsrf,
} from "../../../lib/bff-proxy";

export const runtime = "nodejs";

const ALLOWED_FIELDS = new Set([
  "name",
  "rule_type",
  "condition",
  "outcome",
  "source_document_id",
  "source_section",
  "active",
]);

const VALID_RULE_TYPES = new Set([
  "escalation",
  "grace_period",
  "limit",
  "review_required",
]);

type RouteContext = {
  params: Promise<{ ruleId: string }>;
};

export async function PATCH(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  const csrfFailure = requireCsrf(request);
  if (csrfFailure) {
    return csrfFailure;
  }

  const { ruleId } = await context.params;
  if (!isUuid(ruleId)) {
    return bffErrorResponse("Invalid policy rule ID", 400);
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return bffErrorResponse("Invalid JSON body", 400);
  }

  if (!isPlainObject(body)) {
    return bffErrorResponse("Invalid policy rule update payload", 400);
  }

  const keys = Object.keys(body);
  if (keys.length === 0) {
    return bffErrorResponse("At least one field is required", 400);
  }

  for (const key of keys) {
    if (!ALLOWED_FIELDS.has(key)) {
      return bffErrorResponse("Unsupported policy rule field", 400);
    }
  }

  const sanitized: Record<string, unknown> = {};

  if ("name" in body) {
    if (typeof body.name !== "string" || !body.name.trim()) {
      return bffErrorResponse("Invalid rule name", 400);
    }
    sanitized.name = body.name.trim();
  }

  if ("rule_type" in body) {
    if (
      typeof body.rule_type !== "string" ||
      !VALID_RULE_TYPES.has(body.rule_type)
    ) {
      return bffErrorResponse("Invalid rule_type", 400);
    }
    sanitized.rule_type = body.rule_type;
  }

  if ("condition" in body) {
    if (!isPlainObject(body.condition)) {
      return bffErrorResponse("condition must be a JSON object", 400);
    }
    sanitized.condition = body.condition;
  }

  if ("outcome" in body) {
    if (!isPlainObject(body.outcome)) {
      return bffErrorResponse("outcome must be a JSON object", 400);
    }
    sanitized.outcome = body.outcome;
  }

  if ("source_document_id" in body) {
    if (
      typeof body.source_document_id !== "string" ||
      !isUuid(body.source_document_id)
    ) {
      return bffErrorResponse("Invalid source_document_id", 400);
    }
    sanitized.source_document_id = body.source_document_id;
  }

  if ("source_section" in body) {
    if (
      typeof body.source_section !== "string" ||
      !body.source_section.trim()
    ) {
      return bffErrorResponse("Invalid source_section", 400);
    }
    sanitized.source_section = body.source_section.trim();
  }

  if ("active" in body) {
    if (typeof body.active !== "boolean") {
      return bffErrorResponse("active must be a boolean", 400);
    }
    sanitized.active = body.active;
  }

  return proxyJsonBackendRequest(request, {
    path: `/api/v1/policy-rules/${ruleId}`,
    method: "PATCH",
    serviceLabel: "Policy rules service",
    body: JSON.stringify(sanitized),
    csrfValidated: true,
  });
}
