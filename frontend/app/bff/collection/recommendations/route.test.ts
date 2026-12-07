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
  return new NextRequest(
    "http://localhost:3000/bff/collection/recommendations",
    {
      headers: token ? { cookie: `tahseel_access_token=${token}` } : {},
    },
  );
}

describe("GET /bff/collection/recommendations", () => {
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

  it("forwards the fixed authenticated recommendations endpoint", async () => {
    const body = [{ id: "recommendation-id", status: "pending" }];
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify(body), { status: 200 }),
    );

    const response = await GET(createRequest("valid-token"));

    expect(response.status).toBe(200);
    expect(await response.json()).toEqual(body);
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(mockFetchBackend).toHaveBeenCalledWith(
      "/api/v1/collection/recommendations",
      {
        method: "GET",
        headers: {
          Accept: "application/json",
          Authorization: "Bearer valid-token",
        },
      },
    );
  });

  it("preserves backend authorization errors", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Forbidden" }), { status: 403 }),
    );

    const response = await GET(createRequest("valid-token"));

    expect(response.status).toBe(403);
  });
});
