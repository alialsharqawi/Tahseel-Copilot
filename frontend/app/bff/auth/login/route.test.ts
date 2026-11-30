// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../../lib/backend";
import { POST } from "./route";

vi.mock("../../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);

function createRequest(
  body: string,
  origin = "http://localhost:3000",
): NextRequest {
  return new NextRequest("http://localhost:3000/bff/auth/login", {
    method: "POST",
    headers: {
      origin,
      "content-type": "application/json",
    },
    body,
  });
}

describe("POST /bff/auth/login", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("rejects requests with an invalid origin", async () => {
    const response = await POST(
      createRequest(
        JSON.stringify({ email: "user@example.com", password: "secret" }),
        "https://attacker.example",
      ),
    );

    expect(response.status).toBe(403);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("rejects requests with a missing origin", async () => {
    const request = createRequest(
      JSON.stringify({ email: "user@example.com", password: "secret" }),
    );
    request.headers.delete("origin");

    const response = await POST(request);

    expect(response.status).toBe(403);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("rejects malformed JSON", async () => {
    const response = await POST(createRequest("{invalid"));

    expect(response.status).toBe(400);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("stores the access token in an HttpOnly cookie without exposing it", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          access_token: "test-access-token",
          expires_in: 3600,
          user: {
            id: "user-id",
            tenant_id: "tenant-id",
            name: "Test User",
            email: "user@example.com",
            role: "OWNER",
          },
        }),
        { status: 200 },
      ),
    );

    const response = await POST(
      createRequest(
        JSON.stringify({
          email: "user@example.com",
          password: "secret",
        }),
      ),
    );

    expect(response.status).toBe(200);

    const accessCookie = response.cookies.get("tahseel_access_token");
    const csrfCookie = response.cookies.get("tahseel_csrf_token");

    expect(accessCookie?.value).toBe("test-access-token");
    expect(accessCookie?.httpOnly).toBe(true);
    expect(accessCookie?.sameSite).toBe("lax");
    expect(accessCookie?.path).toBe("/");

    expect(csrfCookie?.httpOnly).toBe(false);
    expect(csrfCookie?.value).toMatch(/^[a-f0-9]{64}$/);

    const responseBody = await response.json();

    expect(responseBody.user.email).toBe("user@example.com");
    expect(responseBody.csrfToken).toBe(csrfCookie?.value);
    expect(responseBody.access_token).toBeUndefined();
    expect(response.headers.get("cache-control")).toBe("no-store");
  });

  it("preserves the tenant ambiguity response", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Multiple tenants found" }), {
        status: 409,
      }),
    );

    const response = await POST(
      createRequest(
        JSON.stringify({
          email: "user@example.com",
          password: "secret",
        }),
      ),
    );

    expect(response.status).toBe(409);
    expect(await response.json()).toEqual({
      detail: "Multiple tenants found",
    });
  });

  it("returns 503 when the backend is unavailable", async () => {
    mockFetchBackend.mockRejectedValueOnce(new Error("Connection refused"));

    const response = await POST(
      createRequest(
        JSON.stringify({
          email: "user@example.com",
          password: "secret",
        }),
      ),
    );

    expect(response.status).toBe(503);
  });
});
