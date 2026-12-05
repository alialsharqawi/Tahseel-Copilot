// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../../../../lib/backend";
import { hasValidCsrfToken } from "../../../../../lib/csrf";
import { POST } from "./route";

vi.mock("../../../../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

vi.mock("../../../../../lib/csrf", () => ({
  hasValidCsrfToken: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);
const mockHasValidCsrfToken = vi.mocked(hasValidCsrfToken);
const recommendationId = "62a0b0c1-3a4b-4c5d-8e9f-0123456789ab";

function createRequest(
  decision: string,
  body: string,
  options: { token?: string; csrf?: boolean } = {},
): NextRequest {
  return new NextRequest(
    `http://localhost:3000/bff/collection/recommendations/${recommendationId}/${decision}`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(options.token
          ? { cookie: `tahseel_access_token=${options.token}` }
          : {}),
      },
      body,
    },
  );
}

describe("POST recommendation decision BFF route", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
    mockHasValidCsrfToken.mockReturnValue(true);
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("forwards approval through the authenticated proxy", async () => {
    const body = JSON.stringify({});
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ id: recommendationId, status: "approved" }), {
        status: 200,
      }),
    );

    const response = await POST(
      createRequest("approve", body, { token: "valid-token" }),
      {
        params: Promise.resolve({ recommendationId, decision: "approve" }),
      },
    );

    expect(response.status).toBe(200);
    expect(mockHasValidCsrfToken).toHaveBeenCalledOnce();
    expect(mockFetchBackend).toHaveBeenCalledWith(
      `/api/v1/collection/recommendations/${recommendationId}/approve`,
      {
        method: "POST",
        headers: {
          Accept: "application/json",
          Authorization: "Bearer valid-token",
          "Content-Type": "application/json",
        },
        body,
      },
    );
  });

  it("forwards edit text and reason without changing the contract", async () => {
    const body = JSON.stringify({
      edited_text: "Updated message",
      reason: "Clarify the request",
    });
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ id: recommendationId, status: "edited" }), {
        status: 200,
      }),
    );

    const response = await POST(
      createRequest("approve", body, { token: "valid-token" }),
      {
        params: Promise.resolve({ recommendationId, decision: "approve" }),
      },
    );

    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      `/api/v1/collection/recommendations/${recommendationId}/approve`,
      expect.objectContaining({ body }),
    );
  });

  it("requires a reason before forwarding a rejection", async () => {
    const response = await POST(
      createRequest("reject", JSON.stringify({ reason: " " }), {
        token: "valid-token",
      }),
      {
        params: Promise.resolve({ recommendationId, decision: "reject" }),
      },
    );

    expect(response.status).toBe(422);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("rejects unsupported decisions, paths, and payload fields", async () => {
    const invalidDecision = await POST(
      createRequest("send", JSON.stringify({})),
      {
        params: Promise.resolve({ recommendationId, decision: "send" }),
      },
    );
    const invalidId = await POST(
      createRequest("approve", JSON.stringify({})),
      {
        params: Promise.resolve({
          recommendationId: "not-a-uuid",
          decision: "approve",
        }),
      },
    );
    const extraField = await POST(
      createRequest("approve", JSON.stringify({ tenant_id: "other-tenant" })),
      {
        params: Promise.resolve({ recommendationId, decision: "approve" }),
      },
    );

    expect(invalidDecision.status).toBe(404);
    expect(invalidId.status).toBe(404);
    expect(extraField.status).toBe(422);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("blocks writes without CSRF validation", async () => {
    mockHasValidCsrfToken.mockReturnValue(false);

    const response = await POST(
      createRequest("reject", JSON.stringify({ reason: "Duplicate" }), {
        token: "valid-token",
      }),
      {
        params: Promise.resolve({ recommendationId, decision: "reject" }),
      },
    );

    expect(response.status).toBe(403);
    expect(response.headers.get("x-tahseel-error-code")).toBe("csrf_invalid");
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });
});
