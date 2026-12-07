import { NextRequest, NextResponse } from "next/server";

import {
  bffErrorResponse,
  isPlainObject,
  isUuid,
  proxyJsonBackendRequest,
  requireCsrf,
} from "../../lib/bff-proxy";

export const runtime = "nodejs";

const ALLOWED_FIELDS = new Set([
  "name",
  "rule_type",
  "condition",
  "outcome",
  "source_document_id",
  "source_section",
]);

const VALID_RULE_TYPES = new Set([
  "escalation",
  "grace_period",
  "limit",
  "review_required",
]);

export async function GET(request: NextRequest): Promise<NextResponse> {
  return proxyJsonBackendRequest(request, {
    path: "/api/v1/policy-rules",
    method: "GET",
    serviceLabel: "Policy rules service",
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
    return bffErrorResponse("Invalid policy rule payload", 400);
  }

  for (const key of Object.keys(body)) {
    if (!ALLOWED_FIELDS.has(key)) {
      return bffErrorResponse("Unsupported policy rule field", 400);
    }
  }

  const {
    name,
    rule_type,
    condition,
    outcome,
    source_document_id,
    source_section,
  } = body;

  if (
    typeof name !== "string" ||
    !name.trim() ||
    typeof rule_type !== "string" ||
    !VALID_RULE_TYPES.has(rule_type) ||
    !isPlainObject(condition) ||
    !isPlainObject(outcome) ||
    typeof source_document_id !== "string" ||
    !isUuid(source_document_id) ||
    typeof source_section !== "string" ||
    !source_section.trim()
  ) {
    return bffErrorResponse("Invalid policy rule fields", 400);
  }

  return proxyJsonBackendRequest(request, {
    path: "/api/v1/policy-rules",
    method: "POST",
    serviceLabel: "Policy rules service",
    body: JSON.stringify({
      name: name.trim(),
      rule_type,
      condition,
      outcome,
      source_document_id,
      source_section: source_section.trim(),
    }),
    csrfValidated: true,
  });
}
