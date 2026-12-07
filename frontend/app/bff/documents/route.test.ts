// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../lib/backend";
import { GET, POST } from "./route";

vi.mock("../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);
const csrfToken = "b".repeat(64);

describe("Documents BFF routes", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("GET /bff/documents forwards authenticated requests", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify([]), { status: 200 }),
    );
    const request = new NextRequest("http://localhost:3000/bff/documents", {
      headers: { cookie: "tahseel_access_token=token-1" },
    });

    const response = await GET(request);
    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      "/api/v1/documents",
      expect.objectContaining({ method: "GET" }),
    );
  });

  it("POST /bff/documents checks CSRF before reading multipart body", async () => {
    const request = new NextRequest("http://localhost:3000/bff/documents", {
      method: "POST",
      headers: {
        origin: "http://localhost:3000",
        cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
      },
    });

    const response = await POST(request);
    expect(response.status).toBe(403);
    expect(response.headers.get("x-tahseel-error-code")).toBe("csrf_invalid");
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("POST /bff/documents validates fields and uploads multipart form", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          id: "11111111-1111-4111-8111-111111111111",
          tenant_id: "22222222-2222-4222-8222-222222222222",
          name: "policy.md",
          type: "collection_policy",
          effective_date: "2026-12-01",
          chunk_count: 4,
          created_at: "2026-12-01T10:00:00Z",
        }),
        { status: 201 },
      ),
    );

    const form = new FormData();
    form.append("file", new File(["# Policy"], "policy.md", { type: "text/markdown" }));
    form.append("document_type", "collection_policy");
    form.append("effective_date", "2026-12-01");

    const request = new NextRequest("http://localhost:3000/bff/documents", {
      method: "POST",
      headers: {
        origin: "http://localhost:3000",
        "x-csrf-token": csrfToken,
        cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
      },
      body: form,
    });

    const response = await POST(request);
    expect(response.status).toBe(201);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      "/api/v1/documents",
      expect.objectContaining({
        method: "POST",
        headers: expect.objectContaining({ Authorization: "Bearer token-1" }),
      }),
    );
  });
});
