// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../lib/backend";
import { GET, POST } from "./route";
import { PATCH } from "./[userId]/route";

vi.mock("../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);
const csrfToken = "f".repeat(64);
const userId = "33333333-3333-4333-8333-333333333333";

describe("Users BFF routes", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("GET /bff/users forwards authenticated list request", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify([]), { status: 200 }),
    );
    const request = new NextRequest("http://localhost:3000/bff/users", {
      headers: { cookie: "tahseel_access_token=token-1" },
    });

    const response = await GET(request);
    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      "/api/v1/users",
      expect.objectContaining({ method: "GET" }),
    );
  });

  it("POST /bff/users checks CSRF first and rejects unsupported fields", async () => {
    const noCsrf = new NextRequest("http://localhost:3000/bff/users", {
      method: "POST",
      headers: {
        origin: "http://localhost:3000",
        cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
      },
      body: "{bad",
    });
    expect((await POST(noCsrf)).status).toBe(403);

    const extraField = new NextRequest("http://localhost:3000/bff/users", {
      method: "POST",
      headers: {
        origin: "http://localhost:3000",
        "x-csrf-token": csrfToken,
        cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
      },
      body: JSON.stringify({
        name: "Nadia",
        email: "nadia@example.test",
        password: "strong-password-123",
        role: "COLLECTOR",
        tenant_id: "spoofed",
      }),
    });
    expect((await POST(extraField)).status).toBe(400);
  });

  it("PATCH /bff/users/[userId] validates UUID and forwards 409 conflict cleanly", async () => {
    const badIdRequest = new NextRequest(
      "http://localhost:3000/bff/users/not-a-uuid",
      {
        method: "PATCH",
        headers: {
          origin: "http://localhost:3000",
          "x-csrf-token": csrfToken,
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
        body: JSON.stringify({ role: "COLLECTOR" }),
      },
    );
    expect(
      (
        await PATCH(badIdRequest, {
          params: Promise.resolve({ userId: "not-a-uuid" }),
        })
      ).status,
    ).toBe(400);

    mockFetchBackend.mockResolvedValueOnce(
      new Response(
        JSON.stringify({ detail: "Cannot demote the last Owner in the tenant." }),
        { status: 409 },
      ),
    );
    const conflictRequest = new NextRequest(
      `http://localhost:3000/bff/users/${userId}`,
      {
        method: "PATCH",
        headers: {
          origin: "http://localhost:3000",
          "x-csrf-token": csrfToken,
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
        body: JSON.stringify({ role: "COLLECTOR" }),
      },
    );
    const conflictResponse = await PATCH(conflictRequest, {
      params: Promise.resolve({ userId }),
    });
    expect(conflictResponse.status).toBe(409);
    expect(await conflictResponse.json()).toEqual({
      detail: "Cannot demote the last Owner in the tenant.",
    });
  });
});
