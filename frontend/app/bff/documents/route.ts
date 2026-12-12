import { NextRequest, NextResponse } from "next/server";

import { fetchBackend } from "../../lib/backend";
import {
  bffErrorResponse,
  clearSessionCookies,
  isIsoDate,
  proxyJsonBackendRequest,
  readAccessToken,
  requireCsrf,
} from "../../lib/bff-proxy";

export const runtime = "nodejs";

const ALLOWED_UPLOAD_FIELDS = new Set([
  "file",
  "document_type",
  "effective_date",
]);

const VALID_DOCUMENT_TYPES = new Set([
  "credit_policy",
  "collection_policy",
  "payment_terms",
  "template",
  "contract",
  "other",
]);

export async function GET(request: NextRequest): Promise<NextResponse> {
  return proxyJsonBackendRequest(request, {
    path: "/api/v1/documents",
    method: "GET",
    serviceLabel: "Policy documents service",
  });
}

export async function POST(request: NextRequest): Promise<NextResponse> {
  const csrfFailure = requireCsrf(request);
  if (csrfFailure) {
    return csrfFailure;
  }

  const accessToken = readAccessToken(request);
  if (!accessToken) {
    return bffErrorResponse("Authentication required", 401);
  }

  let submitted: FormData;
  try {
    submitted = await request.formData();
  } catch {
    return bffErrorResponse("Invalid document upload request", 400);
  }

  for (const key of submitted.keys()) {
    if (!ALLOWED_UPLOAD_FIELDS.has(key)) {
      return bffErrorResponse("Unsupported upload field", 400);
    }
  }

  const files = submitted.getAll("file");
  const documentTypes = submitted.getAll("document_type");
  const effectiveDates = submitted.getAll("effective_date");

  if (
    files.length !== 1 ||
    !(files[0] instanceof File) ||
    documentTypes.length !== 1 ||
    typeof documentTypes[0] !== "string" ||
    !VALID_DOCUMENT_TYPES.has(documentTypes[0]) ||
    effectiveDates.length > 1
  ) {
    return bffErrorResponse("Invalid document upload fields", 400);
  }

  let effectiveDate: string | null = null;
  if (effectiveDates.length === 1) {
    if (typeof effectiveDates[0] !== "string") {
      return bffErrorResponse("Invalid effective_date field", 400);
    }
    const trimmed = effectiveDates[0].trim();
    if (trimmed) {
      if (!isIsoDate(trimmed)) {
        return bffErrorResponse("Invalid effective_date format", 400);
      }
      effectiveDate = trimmed;
    }
  }

  const file = files[0];
  const body = new FormData();
  body.append("file", file, file.name);
  body.append("document_type", documentTypes[0]);
  if (effectiveDate !== null) {
    body.append("effective_date", effectiveDate);
  }

  let upstream: Response;
  try {
    upstream = await fetchBackend("/api/v1/documents", {
      method: "POST",
      headers: {
        Accept: "application/json",
        Authorization: `Bearer ${accessToken}`,
      },
      body,
      timeoutMs: 60_000,
    });
  } catch {
    return bffErrorResponse("Policy documents service unavailable", 503);
  }

  if (upstream.status === 401) {
    const response = bffErrorResponse("Session expired or invalid", 401);
    clearSessionCookies(response, request);
    return response;
  }

  if (upstream.status >= 500) {
    return bffErrorResponse(
      "Policy documents service unavailable",
      upstream.status === 503 ? 503 : 502,
    );
  }

  let data: unknown;
  try {
    data = await upstream.json();
  } catch {
    return bffErrorResponse("Invalid policy documents service response", 502);
  }

  return NextResponse.json(data, {
    status: upstream.status,
    headers: { "Cache-Control": "no-store" },
  });
}
