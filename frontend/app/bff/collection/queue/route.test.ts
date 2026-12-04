// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../../lib/backend";
import { GET } from "./route";

vi.mock("../../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);

function createRequest(token?: string, query = ""): NextRequest {
  return new NextRequest(`http://localhost:3000/bff/collection/queue${query}`, {
    headers: token ? { cookie: `tahseel_access_token=${token}` } : {},
  });
}

describe("GET /bff/collection/queue", () => {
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

  it("forwards only the authenticated request and ignores browser query values", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ report_date: "2026-12-03", items: [] }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );

    const response = await GET(
      createRequest("valid-token", "?tenant_id=other-tenant&role=owner"),
    );

    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith("/api/v1/collection/queue", {
      method: "GET",
      headers: {
        Accept: "application/json",
        Authorization: "Bearer valid-token",
      },
    });
    expect(await response.json()).toEqual({
      report_date: "2026-12-03",
      items: [],
    });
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

  it("returns a safe 502 when the backend fails", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "database exploded" }), {
        status: 500,
      }),
    );

    const response = await GET(createRequest("valid-token"));

    expect(response.status).toBe(502);
    expect(JSON.stringify(await response.json())).not.toContain("exploded");
  });
});
