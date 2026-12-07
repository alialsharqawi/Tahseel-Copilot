// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../lib/backend";
import { GET } from "./route";

vi.mock("../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);

describe("GET /bff/audit-logs", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("returns pending_backend when backend responds with 404", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Not Found" }), { status: 404 }),
    );

    const request = new NextRequest("http://localhost:3000/bff/audit-logs", {
      headers: { cookie: "tahseel_access_token=token-1" },
    });
    const response = await GET(request);

    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({
      availability: "pending_backend",
      items: [],
    });
  });

  it("forwards filters and normalizes array responses", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(
        JSON.stringify([
          {
            id: "a1",
            action: "user.update",
            entity_type: "user",
            entity_id: "u1",
            created_at: "2026-12-01T12:00:00Z",
          },
        ]),
        { status: 200 },
      ),
    );

    const request = new NextRequest(
      "http://localhost:3000/bff/audit-logs?action=user.update&entity_type=user&limit=50",
      { headers: { cookie: "tahseel_access_token=token-1" } },
    );
    const response = await GET(request);

    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      "/api/v1/audit-logs?action=user.update&entity_type=user&limit=50",
      expect.objectContaining({ method: "GET" }),
    );
    expect(await response.json()).toEqual({
      availability: "available",
      items: [
        {
          id: "a1",
          action: "user.update",
          entity_type: "user",
          entity_id: "u1",
          created_at: "2026-12-01T12:00:00Z",
        },
      ],
    });
  });

  it("rejects out-of-range limit values", async () => {
    const request = new NextRequest(
      "http://localhost:3000/bff/audit-logs?limit=9999",
      { headers: { cookie: "tahseel_access_token=token-1" } },
    );
    const response = await GET(request);
    expect(response.status).toBe(400);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });
});
