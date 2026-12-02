// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../lib/backend";
import { GET } from "./route";

vi.mock("../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);

function createRequest(token?: string): NextRequest {
  return new NextRequest("http://localhost:3000/bff/customers", {
    headers: token ? { cookie: `tahseel_access_token=${token}` } : {},
  });
}

describe("GET /bff/customers", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("requires an access-token cookie", async () => {
    const response = await GET(createRequest());

    expect(response.status).toBe(401);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("forwards the authenticated customer-list request", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify([{ id: "customer-1", name: "Synthetic" }]), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );

    const response = await GET(createRequest("valid-token"));

    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith("/api/v1/customers", {
      method: "GET",
      headers: {
        Accept: "application/json",
        Authorization: "Bearer valid-token",
      },
    });
    expect(await response.json()).toEqual([
      { id: "customer-1", name: "Synthetic" },
    ]);
  });

  it("clears both session cookies when the backend returns 401", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Invalid token" }), { status: 401 }),
    );

    const response = await GET(createRequest("expired-token"));

    expect(response.status).toBe(401);
    expect(response.cookies.get("tahseel_access_token")?.maxAge).toBe(0);
    expect(response.cookies.get("tahseel_csrf_token")?.maxAge).toBe(0);
  });
});
