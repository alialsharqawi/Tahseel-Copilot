// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../../../lib/backend";
import { GET } from "./route";

vi.mock("../../../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);
const docId = "11111111-1111-4111-8111-111111111111";

describe("Document chunks BFF route", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("rejects invalid document IDs with 400", async () => {
    const request = new NextRequest(
      "http://localhost:3000/bff/documents/not-a-uuid/chunks",
      {
        headers: { cookie: "tahseel_access_token=token-1" },
      },
    );

    const response = await GET(request, {
      params: Promise.resolve({ documentId: "not-a-uuid" }),
    });
    expect(response.status).toBe(400);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("forwards valid requests to GET /api/v1/documents/{id}/chunks", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          document_id: docId,
          document_name: "SD-001.md",
          document_type: "credit_policy",
          effective_date: null,
          chunks: [],
        }),
        { status: 200 },
      ),
    );
    const request = new NextRequest(
      `http://localhost:3000/bff/documents/${docId}/chunks`,
      {
        headers: { cookie: "tahseel_access_token=token-1" },
      },
    );

    const response = await GET(request, {
      params: Promise.resolve({ documentId: docId }),
    });
    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      `/api/v1/documents/${docId}/chunks`,
      expect.objectContaining({ method: "GET" }),
    );
  });
});
