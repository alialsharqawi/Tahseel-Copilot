// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../../../lib/backend";
import { hasValidCsrfToken } from "../../../../lib/csrf";
import { GET, POST } from "./route";

vi.mock("../../../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

vi.mock("../../../../lib/csrf", () => ({
  hasValidCsrfToken: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);
const mockHasValidCsrfToken = vi.mocked(hasValidCsrfToken);
const customerId = "62a0b0c1-3a4b-4c5d-8e9f-0123456789ab";

function createRequest(
  resource: string,
  method: "GET" | "POST" = "GET",
  options: { token?: string; body?: string } = {},
): NextRequest {
  return new NextRequest(
    `http://localhost:3000/bff/customers/${customerId}/${resource}`,
    {
      method,
      headers: {
        ...(options.token ? { cookie: `tahseel_access_token=${options.token}` } : {}),
        ...(options.body === undefined
          ? {}
          : { "Content-Type": "application/json" }),
      },
      ...(options.body === undefined ? {} : { body: options.body }),
    },
  );
}

describe("customer resource BFF routes", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
    mockHasValidCsrfToken.mockReturnValue(true);
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("requires authentication and does not call the backend without a session", async () => {
    const response = await GET(createRequest("notes"), {
      params: Promise.resolve({ customerId, resource: "notes" }),
    });

    expect(response.status).toBe(401);
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("rejects unknown resources and malformed customer IDs", async () => {
    const unknown = await GET(createRequest("unknown", "GET", { token: "valid" }), {
      params: Promise.resolve({ customerId, resource: "unknown" }),
    });
    const invalidId = await GET(
      createRequest("notes", "GET", { token: "valid" }),
      {
        params: Promise.resolve({
          customerId: "not-a-uuid",
          resource: "notes",
        }),
      },
    );

    expect(unknown.status).toBe(404);
    expect(invalidId.status).toBe(404);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("forwards a fixed GET path and the session bearer token", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify([{ id: "note-1", text: "Called" }]), {
        status: 200,
      }),
    );

    const response = await GET(
      createRequest("call-results", "GET", { token: "valid-token" }),
      {
        params: Promise.resolve({ customerId, resource: "call-results" }),
      },
    );

    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      `/api/v1/customers/${customerId}/call-results`,
      {
        method: "GET",
        headers: {
          Accept: "application/json",
          Authorization: "Bearer valid-token",
        },
      },
    );
    expect(response.headers.get("cache-control")).toBe("no-store");
  });

  it.each(["invoices", "payments"])(
    "forwards %s as an authenticated read-only resource",
    async (resource) => {
      mockFetchBackend.mockResolvedValueOnce(
        new Response(JSON.stringify([]), { status: 200 }),
      );

      const response = await GET(
        createRequest(resource, "GET", { token: "valid-token" }),
        {
          params: Promise.resolve({ customerId, resource }),
        },
      );

      expect(response.status).toBe(200);
      expect(mockFetchBackend).toHaveBeenCalledWith(
        `/api/v1/customers/${customerId}/${resource}`,
        expect.objectContaining({ method: "GET" }),
      );
    },
  );

  it("requires CSRF validation before parsing JSON or forwarding memory writes", async () => {
    mockHasValidCsrfToken.mockReturnValue(false);

    const response = await POST(
      createRequest("notes", "POST", {
        token: "valid-token",
        body: "{not-valid-json",
      }),
      { params: Promise.resolve({ customerId, resource: "notes" }) },
    );

    expect(response.status).toBe(403);
    expect(response.headers.get("x-tahseel-error-code")).toBe("csrf_invalid");
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("rejects unexpected extra keys in notes, call-results, and promises with 422", async () => {
    const noteExtra = await POST(
      createRequest("notes", "POST", {
        token: "valid-token",
        body: JSON.stringify({ text: "Follow-up", extra: "bad" }),
      }),
      { params: Promise.resolve({ customerId, resource: "notes" }) },
    );
    const promiseExtra = await POST(
      createRequest("promises", "POST", {
        token: "valid-token",
        body: JSON.stringify({
          invoice_id: "472ce490-3471-4f5f-87fd-76a519639e59",
          promised_amount: "500.00",
          promise_date: "2026-12-10",
          tenant_id: "injected",
        }),
      }),
      { params: Promise.resolve({ customerId, resource: "promises" }) },
    );

    expect(noteExtra.status).toBe(422);
    expect(promiseExtra.status).toBe(422);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("forwards a promise with invoice, amount, and date after CSRF validation", async () => {
    const body = JSON.stringify({
      invoice_id: "472ce490-3471-4f5f-87fd-76a519639e59",
      promised_amount: "500.00",
      promise_date: "2026-12-10",
    });
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ id: "promise-1", source: "ui" }), {
        status: 200,
      }),
    );

    const response = await POST(
      createRequest("promises", "POST", {
        token: "valid-token",
        body,
      }),
      { params: Promise.resolve({ customerId, resource: "promises" }) },
    );

    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      `/api/v1/customers/${customerId}/promises`,
      expect.objectContaining({
        method: "POST",
        body,
      }),
    );
  });

  it("rejects malformed promise payloads without forwarding", async () => {
    const response = await POST(
      createRequest("promises", "POST", {
        token: "valid-token",
        body: JSON.stringify({ invoice_id: "not-a-uuid" }),
      }),
      { params: Promise.resolve({ customerId, resource: "promises" }) },
    );

    expect(response.status).toBe(422);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("forwards validated text payloads using the authenticated API", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ id: "note-1", text: "Follow-up" }), {
        status: 201,
      }),
    );

    const response = await POST(
      createRequest("notes", "POST", {
        token: "valid-token",
        body: JSON.stringify({ text: "Follow-up" }),
      }),
      { params: Promise.resolve({ customerId, resource: "notes" }) },
    );

    expect(response.status).toBe(201);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      `/api/v1/customers/${customerId}/notes`,
      {
        method: "POST",
        headers: {
          Accept: "application/json",
          Authorization: "Bearer valid-token",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ text: "Follow-up" }),
      },
    );
  });

  it("clears both session cookies when the backend rejects the token", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Invalid token" }), {
        status: 401,
      }),
    );

    const response = await GET(
      createRequest("notes", "GET", { token: "expired-token" }),
      { params: Promise.resolve({ customerId, resource: "notes" }) },
    );

    expect(response.status).toBe(401);
    expect(response.cookies.get("tahseel_access_token")?.maxAge).toBe(0);
    expect(response.cookies.get("tahseel_csrf_token")?.maxAge).toBe(0);
  });

  it("maps backend failures to explicit unavailable responses", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Internal error" }), {
        status: 500,
      }),
    );

    const response = await GET(
      createRequest("notes", "GET", { token: "valid-token" }),
      { params: Promise.resolve({ customerId, resource: "notes" }) },
    );

    expect(response.status).toBe(502);
    expect(await response.json()).toEqual({
      detail: "Customer service unavailable",
    });
  });
});
