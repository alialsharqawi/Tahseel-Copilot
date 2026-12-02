// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../../lib/backend";
import { POST } from "./route";

vi.mock("../../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);
const csrfToken = "a".repeat(64);
const previewData = { row_count: 0, source_headers: ["Client", "Remarks"] };

function createForm(options: {
  includeFile?: boolean;
  reportDate?: string;
  mapping?: string;
  includePaymentsFile?: boolean;
  paymentsMapping?: string;
} = {}): FormData {
  const form = new FormData();
  if (options.includeFile !== false) {
    form.append("file", new File(["Client,Remarks\n"], "receivables.csv"));
  }
  form.append("report_date", options.reportDate ?? "2026-12-01");
  form.append("mapping", options.mapping ?? "{}");
  if (options.includePaymentsFile) {
    form.append("payments_file", new File(["Invoice,Date,Amount\n"], "payments.csv"));
    form.append(
      "payments_mapping",
      options.paymentsMapping ?? '{"invoice_number":"Invoice","payment_date":"Date","amount":"Amount"}',
    );
  }
  return form;
}

function createRequest(
  form = createForm(),
  options: { accessToken?: string; csrfHeader?: string; origin?: string } = {},
): NextRequest {
  const accessCookie = options.accessToken
    ? `tahseel_access_token=${options.accessToken}; `
    : "";
  const headers = new Headers({
    cookie: `${accessCookie}tahseel_csrf_token=${csrfToken}`,
    origin: options.origin ?? "http://localhost:3000",
  });
  if (options.csrfHeader !== "") {
    headers.set("x-csrf-token", options.csrfHeader ?? csrfToken);
  }

  return new NextRequest("http://localhost:3000/bff/imports/preview", {
    method: "POST",
    headers,
    body: form,
  });
}

describe("POST /bff/imports/preview", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("requires a valid CSRF token and origin", async () => {
    const response = await POST(createRequest(createForm(), { csrfHeader: "bad" }));

    expect(response.status).toBe(403);
    expect(response.headers.get("x-tahseel-error-code")).toBe("csrf_invalid");
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("requires the access-token cookie", async () => {
    const response = await POST(createRequest(createForm()));

    expect(response.status).toBe(401);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it.each([
    ["missing file", createForm({ includeFile: false })],
    ["invalid calendar date", createForm({ reportDate: "2026-02-30" })],
    ["invalid mapping JSON", createForm({ mapping: "not-json" })],
    ["non-string mapping values", createForm({ mapping: '{"customer_name":2}' })],
    [
      "payments file without mapping",
      (() => {
        const form = createForm();
        form.append("payments_file", new File([""], "payments.csv"));
        return form;
      })(),
    ],
  ])("rejects %s without calling the backend", async (_label, form) => {
    const response = await POST(createRequest(form, { accessToken: "valid-token" }));

    expect(response.status).toBe(400);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("forwards only the validated preview fields without setting multipart Content-Type", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify(previewData), { status: 200 }),
    );

    const response = await POST(
      createRequest(createForm(), { accessToken: "valid-token" }),
    );

    expect(response.status).toBe(200);
    expect(await response.json()).toEqual(previewData);
    expect(response.headers.get("cache-control")).toBe("no-store");

    const [path, init] = mockFetchBackend.mock.calls[0];
    expect(path).toBe("/api/v1/imports/preview");
    expect(init?.method).toBe("POST");
    expect(init?.headers).toEqual({
      Accept: "application/json",
      Authorization: "Bearer valid-token",
    });
    expect(init?.body).toBeInstanceOf(FormData);
    const body = init?.body as FormData;
    expect((body.get("file") as File).name).toBe("receivables.csv");
    expect(body.get("report_date")).toBe("2026-12-01");
    expect(body.get("mapping")).toBe("{}");
    expect(Array.from(body.keys())).toEqual(["file", "report_date", "mapping"]);
  });

  it("forwards the optional payments file and validated mapping", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify(previewData), { status: 200 }),
    );
    const form = createForm({
      includePaymentsFile: true,
      paymentsMapping:
        '{"invoice_number":"Invoice","payment_date":"Date","amount":"Amount"}',
    });

    const response = await POST(
      createRequest(form, { accessToken: "valid-token" }),
    );

    expect(response.status).toBe(200);
    const [, init] = mockFetchBackend.mock.calls[0];
    const body = init?.body as FormData;
    expect((body.get("payments_file") as File).name).toBe("payments.csv");
    expect(body.get("payments_mapping")).toBe(
      '{"invoice_number":"Invoice","payment_date":"Date","amount":"Amount"}',
    );
    expect(Array.from(body.keys())).toEqual([
      "file",
      "report_date",
      "mapping",
      "payments_file",
      "payments_mapping",
    ]);
  });

  it("forwards backend validation errors and status", async () => {
    const error = {
      detail: {
        message: "Correct the column mapping before confirming.",
        errors: [{ row: 0, field: "due_date", reason: "Required field is not mapped." }],
      },
    };
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify(error), { status: 422 }),
    );

    const response = await POST(
      createRequest(createForm(), { accessToken: "valid-token" }),
    );

    expect(response.status).toBe(422);
    expect(await response.json()).toEqual(error);
  });

  it("clears both session cookies when the backend returns 401", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Invalid token" }), { status: 401 }),
    );

    const response = await POST(
      createRequest(createForm(), { accessToken: "expired-token" }),
    );

    expect(response.status).toBe(401);
    expect(response.cookies.get("tahseel_access_token")?.maxAge).toBe(0);
    expect(response.cookies.get("tahseel_csrf_token")?.maxAge).toBe(0);
  });
});
