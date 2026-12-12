import { NextRequest, NextResponse } from "next/server";

import { shouldUseSecureCookies } from "../../../lib/auth";
import { hasValidCsrfToken } from "../../../lib/csrf";
import { fetchBackend } from "../../../lib/backend";

export const runtime = "nodejs";

const ACCESS_COOKIE = "tahseel_access_token";
const ACCESS_PATH = "/api/v1/imports/preview";
const CSRF_COOKIE = "tahseel_csrf_token";
const PREVIEW_FIELDS = new Set([
  "file",
  "report_date",
  "mapping",
  "payments_file",
  "payments_mapping",
]);

function errorResponse(
  detail: string,
  status: number,
  code?: string,
): NextResponse {
  return NextResponse.json(
    { detail },
    {
      status,
      headers: {
        "Cache-Control": "no-store",
        ...(code ? { "X-Tahseel-Error-Code": code } : {}),
      },
    },
  );
}

function clearSession(response: NextResponse, request: NextRequest): void {
  const secure = shouldUseSecureCookies(request);

  response.cookies.set(ACCESS_COOKIE, "", {
    httpOnly: true,
    secure,
    sameSite: "lax",
    path: "/",
    maxAge: 0,
  });
  response.cookies.set(CSRF_COOKIE, "", {
    httpOnly: false,
    secure,
    sameSite: "lax",
    path: "/",
    maxAge: 0,
  });
}

function isIsoDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith("0000")) {
    return false;
  }

  const parsed = new Date(`${value}T00:00:00.000Z`);
  return (
    !Number.isNaN(parsed.getTime()) &&
    parsed.toISOString().slice(0, 10) === value
  );
}

function isStringRecord(value: unknown): value is Record<string, string> {
  return (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    Object.values(value).every((item) => typeof item === "string")
  );
}

function readPreviewFields(
  form: FormData,
): {
  file: File;
  reportDate: string;
  mapping: string;
  paymentsFile?: File;
  paymentsMapping?: string;
} | null {
  for (const key of form.keys()) {
    if (!PREVIEW_FIELDS.has(key)) {
      return null;
    }
  }

  const files = form.getAll("file");
  const reportDates = form.getAll("report_date");
  const mappings = form.getAll("mapping");
  const paymentsFiles = form.getAll("payments_file");
  const paymentsMappings = form.getAll("payments_mapping");

  if (
    files.length !== 1 ||
    !(files[0] instanceof File) ||
    reportDates.length !== 1 ||
    typeof reportDates[0] !== "string" ||
    !isIsoDate(reportDates[0]) ||
    mappings.length !== 1 ||
    typeof mappings[0] !== "string"
  ) {
    return null;
  }

  let mapping: unknown;
  try {
    mapping = JSON.parse(mappings[0]);
  } catch {
    return null;
  }

  if (!isStringRecord(mapping)) {
    return null;
  }

  let paymentsFile: File | undefined;
  let paymentsMapping: string | undefined;
  if (paymentsFiles.length > 0 || paymentsMappings.length > 0) {
    if (
      paymentsFiles.length !== 1 ||
      !(paymentsFiles[0] instanceof File) ||
      paymentsMappings.length !== 1 ||
      typeof paymentsMappings[0] !== "string"
    ) {
      return null;
    }

    let decodedPaymentsMapping: unknown;
    try {
      decodedPaymentsMapping = JSON.parse(paymentsMappings[0]);
    } catch {
      return null;
    }

    if (!isStringRecord(decodedPaymentsMapping)) {
      return null;
    }

    paymentsFile = paymentsFiles[0];
    paymentsMapping = paymentsMappings[0];
  }

  return {
    file: files[0],
    reportDate: reportDates[0],
    mapping: mappings[0],
    ...(paymentsFile ? { paymentsFile, paymentsMapping } : {}),
  };
}

export async function POST(request: NextRequest): Promise<NextResponse> {
  if (!hasValidCsrfToken(request)) {
    return errorResponse(
      "Invalid CSRF token or request origin",
      403,
      "csrf_invalid",
    );
  }

  const accessToken = request.cookies.get(ACCESS_COOKIE)?.value;
  if (!accessToken) {
    return errorResponse("Authentication required", 401);
  }

  let submitted: FormData;
  try {
    submitted = await request.formData();
  } catch {
    return errorResponse("Invalid import preview request", 400);
  }

  const fields = readPreviewFields(submitted);
  if (!fields) {
    return errorResponse("Invalid import preview request", 400);
  }

  const body = new FormData();
  body.append("file", fields.file, fields.file.name);
  body.append("report_date", fields.reportDate);
  body.append("mapping", fields.mapping);
  if (fields.paymentsFile && fields.paymentsMapping !== undefined) {
    body.append("payments_file", fields.paymentsFile, fields.paymentsFile.name);
    body.append("payments_mapping", fields.paymentsMapping);
  }

  let upstream: Response;
  try {
    upstream = await fetchBackend(ACCESS_PATH, {
      method: "POST",
      headers: {
        Accept: "application/json",
        Authorization: `Bearer ${accessToken}`,
      },
      body,
      timeoutMs: 60_000,
    });
  } catch {
    return errorResponse("Import service unavailable", 503);
  }

  if (upstream.status === 401) {
    const response = errorResponse("Session expired or invalid", 401);
    clearSession(response, request);
    return response;
  }

  if (upstream.status >= 500) {
    return errorResponse("Import service unavailable", 502);
  }

  let data: unknown;
  try {
    data = await upstream.json();
  } catch {
    return errorResponse("Invalid import service response", 502);
  }

  return NextResponse.json(data, {
    status: upstream.status,
    headers: { "Cache-Control": "no-store" },
  });
}
