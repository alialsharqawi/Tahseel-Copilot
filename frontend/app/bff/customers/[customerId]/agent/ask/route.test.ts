// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../../../../lib/backend";
import { POST } from "./route";

vi.mock("../../../../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);
const csrfToken = "a".repeat(64);
const customerId = "123e4567-e89b-12d3-a456-426614174000";

function createRequest(
  token = "valid-token",
  body: unknown = { query: "What did we agree?", language: "English" },
): NextRequest {
  return new NextRequest(
    `http://localhost:3000/bff/customers/${customerId}/agent/ask`,
    {
      method: "POST",
      headers: {
        cookie: `tahseel_access_token=${token}; tahseel_csrf_token=${csrfToken}`,
        origin: "http://localhost:3000",
        "x-csrf-token": csrfToken,
        "content-type": "application/json",
      },
      body: JSON.stringify(body),
    },
  );
}

function context() {
  return { params: Promise.resolve({ customerId }) };
}

describe("POST /bff/customers/[customerId]/agent/ask", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("forwards only the validated customer-scoped question", async () => {
    const result = {
      answer: "Relevant customer notes:",
      status: "completed",
      agent_run_id: "223e4567-e89b-12d3-a456-426614174000",
      memories_used: [],
    };
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify(result), { status: 200 }),
    );

    const response = await POST(createRequest(), context());

    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      `/api/v1/customers/${customerId}/agent/ask`,
      {
        method: "POST",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
          Authorization: "Bearer valid-token",
        },
        body: JSON.stringify({
          query: "What did we agree?",
          language: "English",
        }),
        timeoutMs: 60_000,
      },
    );
    expect(await response.json()).toEqual(result);
  });

  it("clears both session cookies when the backend returns 401", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Invalid token" }), { status: 401 }),
    );

    const response = await POST(createRequest(), context());

    expect(response.status).toBe(401);
    expect(response.cookies.get("tahseel_access_token")?.maxAge).toBe(0);
    expect(response.cookies.get("tahseel_csrf_token")?.maxAge).toBe(0);
  });

  it("preserves customer authorization failures without clearing the session", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Forbidden" }), { status: 403 }),
    );

    const response = await POST(createRequest(), context());

    expect(response.status).toBe(403);
    expect(response.cookies.get("tahseel_access_token")).toBeUndefined();
  });

  it("returns X-Tahseel-Error-Code and Cache-Control on CSRF failures", async () => {
    const request = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}/agent/ask`,
      {
        method: "POST",
        headers: {
          cookie: `tahseel_access_token=valid-token; tahseel_csrf_token=${csrfToken}`,
          origin: "http://localhost:3000",
          "content-type": "application/json",
        },
        body: "{bad-json",
      },
    );

    const response = await POST(request, context());

    expect(response.status).toBe(403);
    expect(response.headers.get("x-tahseel-error-code")).toBe("csrf_invalid");
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("accepts any 32-hex UUID and adds Cache-Control on invalid IDs", async () => {
    const seededUuid = "00000000-0000-0000-0000-000000000001";
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ answer: "ok" }), { status: 200 }),
    );

    const validResponse = await POST(createRequest(), {
      params: Promise.resolve({ customerId: seededUuid }),
    });
    expect(validResponse.status).toBe(200);

    const invalidResponse = await POST(createRequest(), {
      params: Promise.resolve({ customerId: "not-a-uuid" }),
    });
    expect(invalidResponse.status).toBe(400);
    expect(invalidResponse.headers.get("cache-control")).toBe("no-store");
  });

  it("scrubs upstream 5xx errors and non-JSON responses into generic 502", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Traceback: secret SQL" }), {
        status: 500,
      }),
    );

    const serverError = await POST(createRequest(), context());
    expect(serverError.status).toBe(502);
    expect(serverError.headers.get("cache-control")).toBe("no-store");
    expect(await serverError.json()).toEqual({
      detail: "Customer memory service unavailable",
    });

    mockFetchBackend.mockResolvedValueOnce(
      new Response("not-json", { status: 200 }),
    );

    const badJson = await POST(createRequest(), context());
    expect(badJson.status).toBe(502);
    expect(badJson.headers.get("cache-control")).toBe("no-store");
    expect(await badJson.json()).toEqual({
      detail: "Invalid customer memory service response",
    });
  });
});
