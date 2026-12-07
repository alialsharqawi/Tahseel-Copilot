// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../../lib/backend";
import { GET } from "./route";

vi.mock("../../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);

function createRequest(token?: string): NextRequest {
  return new NextRequest("http://localhost:3000/bff/auth/me", {
    headers: token
      ? { cookie: `tahseel_access_token=${token}` }
      : {},
  });
}

describe("GET /bff/auth/me", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("rejects requests without an access cookie", async () => {
    const response = await GET(createRequest());

    expect(response.status).toBe(401);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("returns the backend user for a valid session", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          id: "user-id",
          tenant_id: "tenant-id",
          name: "Test User",
          email: "user@example.com",
          role: "OWNER",
        }),
        { status: 200 },
      ),
    );

    const response = await GET(createRequest("valid-token"));

    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      "/api/v1/auth/me",
      expect.objectContaining({
        method: "GET",
        headers: { Authorization: "Bearer valid-token" },
      }),
    );

    expect(await response.json()).toEqual({
      user: {
        id: "user-id",
        tenant_id: "tenant-id",
        name: "Test User",
        email: "user@example.com",
        role: "OWNER",
      },
    });

    expect(response.headers.get("cache-control")).toBe("no-store");
  });

  it("clears session cookies when the backend rejects the token", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Invalid token" }), {
        status: 401,
      }),
    );

    const response = await GET(createRequest("expired-token"));

    expect(response.status).toBe(401);
    expect(response.cookies.get("tahseel_access_token")?.maxAge).toBe(0);
    expect(response.cookies.get("tahseel_csrf_token")?.maxAge).toBe(0);
  });

  it("preserves the session when the backend is unavailable", async () => {
    mockFetchBackend.mockRejectedValueOnce(new Error("Connection refused"));

    const response = await GET(createRequest("valid-token"));

    expect(response.status).toBe(503);
    expect(response.cookies.get("tahseel_access_token")).toBeUndefined();
  });

  it("re-issues a fresh CSRF cookie on 200 when tahseel_csrf_token is missing", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          id: "user-id",
          tenant_id: "tenant-id",
          name: "Test User",
          email: "user@example.com",
          role: "OWNER",
        }),
        { status: 200 },
      ),
    );

    const response = await GET(createRequest("valid-token"));

    expect(response.status).toBe(200);
    const csrfCookie = response.cookies.get("tahseel_csrf_token");
    expect(csrfCookie?.value).toMatch(/^[a-f0-9]{64}$/);
    expect(csrfCookie?.httpOnly).toBe(false);
    expect(csrfCookie?.sameSite).toBe("lax");
    expect(csrfCookie?.path).toBe("/");
  });

  it("keeps an existing valid CSRF cookie unchanged on 200", async () => {
    const existingCsrf = "c".repeat(64);
    mockFetchBackend.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          id: "user-id",
          tenant_id: "tenant-id",
          name: "Test User",
          email: "user@example.com",
          role: "OWNER",
        }),
        { status: 200 },
      ),
    );

    const request = new NextRequest("http://localhost:3000/bff/auth/me", {
      headers: {
        cookie: `tahseel_access_token=valid-token; tahseel_csrf_token=${existingCsrf}`,
      },
    });
    const response = await GET(request);

    expect(response.status).toBe(200);
    expect(response.cookies.get("tahseel_csrf_token")).toBeUndefined();
  });
});
