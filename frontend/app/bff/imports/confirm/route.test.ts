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

function createRequest(
  body: string,
  options: { accessToken?: string; csrfHeader?: string; origin?: string } = {},
): NextRequest {
  const accessCookie = options.accessToken
    ? `tahseel_access_token=${options.accessToken}; `
    : "";
  const headers = new Headers({
    cookie: `${accessCookie}tahseel_csrf_token=${csrfToken}`,
    origin: options.origin ?? "http://localhost:3000",
    "content-type": "application/json",
  });
  if (options.csrfHeader !== "") {
    headers.set("x-csrf-token", options.csrfHeader ?? csrfToken);
  }

  return new NextRequest("http://localhost:3000/bff/imports/confirm", {
    method: "POST",
    headers,
    body,
  });
}

const validPayload = JSON.stringify({
  preview_token: "signed-preview-token",
  skip_rows: [2, 5],
  skip_payment_rows: [3],
});

describe("POST /bff/imports/confirm", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("requires a valid CSRF token and origin", async () => {
    const response = await POST(
      createRequest(validPayload, { csrfHeader: "bad" }),
    );

    expect(response.status).toBe(403);
    expect(response.headers.get("x-tahseel-error-code")).toBe("csrf_invalid");
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("requires the access-token cookie", async () => {
    const response = await POST(createRequest(validPayload));

    expect(response.status).toBe(401);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it.each([
    ["invalid JSON", "{"],
    ["missing preview token", JSON.stringify({ skip_rows: [] })],
    ["non-array skip rows", JSON.stringify({ preview_token: "token", skip_rows: "2" })],
    ["header row number", JSON.stringify({ preview_token: "token", skip_rows: [1] })],
    ["fractional row number", JSON.stringify({ preview_token: "token", skip_rows: [2.5] })],
    ["boolean row number", JSON.stringify({ preview_token: "token", skip_rows: [true] })],
    [
      "invalid payment row number",
      JSON.stringify({
        preview_token: "token",
        skip_rows: [],
        skip_payment_rows: [1],
      }),
    ],
    [
      "unsupported payments field",
      JSON.stringify({
        preview_token: "token",
        skip_rows: [],
        payments_file: "not-supported",
      }),
    ],
  ])("rejects %s without calling the backend", async (_label, body) => {
    const response = await POST(
      createRequest(body, { accessToken: "valid-token" }),
    );

    expect(response.status).toBe(400);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("converts confirmation fields to backend FormData and preserves source row numbers", async () => {
    const result = {
      customers_created: 1,
      invoices_created: 2,
      payments_created: 0,
      rows_skipped: 2,
      payment_rows_skipped: 0,
    };
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify(result), { status: 200 }),
    );

    const response = await POST(
      createRequest(validPayload, { accessToken: "valid-token" }),
    );

    expect(response.status).toBe(200);
    expect(await response.json()).toEqual(result);
    expect(mockFetchBackend).toHaveBeenCalledTimes(1);

    const [path, init] = mockFetchBackend.mock.calls[0];
    expect(path).toBe("/api/v1/imports/confirm");
    expect(init?.method).toBe("POST");
    expect(init?.headers).toEqual({
      Accept: "application/json",
      Authorization: "Bearer valid-token",
    });
    expect(init?.body).toBeInstanceOf(FormData);
    const body = init?.body as FormData;
    expect(body.get("preview_token")).toBe("signed-preview-token");
    expect(body.get("skip_rows")).toBe("[2,5]");
    expect(body.get("skip_payment_rows")).toBe("[3]");
    expect(Array.from(body.keys())).toEqual([
      "preview_token",
      "skip_rows",
      "skip_payment_rows",
    ]);
  });

  it("forwards backend conflict details and status", async () => {
    const error = {
      detail: {
        message: "Invoice numbers already exist for this tenant.",
        invoice_numbers: ["INV-1001"],
      },
    };
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify(error), { status: 409 }),
    );

    const response = await POST(
      createRequest(validPayload, { accessToken: "valid-token" }),
    );

    expect(response.status).toBe(409);
    expect(await response.json()).toEqual(error);
  });

  it("clears both session cookies when the backend returns 401", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Invalid token" }), { status: 401 }),
    );

    const response = await POST(
      createRequest(validPayload, { accessToken: "expired-token" }),
    );

    expect(response.status).toBe(401);
    expect(response.cookies.get("tahseel_access_token")?.maxAge).toBe(0);
    expect(response.cookies.get("tahseel_csrf_token")?.maxAge).toBe(0);
  });
});
