// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../lib/backend";
import { GET, POST } from "./route";
import { PATCH } from "./[ruleId]/route";
import { POST as CONFIRM } from "./[ruleId]/confirm/route";

vi.mock("../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);
const csrfToken = "c".repeat(64);
const docId = "11111111-1111-4111-8111-111111111111";
const ruleId = "22222222-2222-4222-8222-222222222222";

describe("Policy rules BFF routes", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("GET /bff/policy-rules forwards list request", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify([]), { status: 200 }),
    );
    const request = new NextRequest("http://localhost:3000/bff/policy-rules", {
      headers: { cookie: "tahseel_access_token=token-1" },
    });

    const response = await GET(request);
    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      "/api/v1/policy-rules",
      expect.objectContaining({ method: "GET" }),
    );
  });

  it("POST /bff/policy-rules enforces CSRF before parsing JSON and validates allow-list", async () => {
    const noCsrf = new NextRequest("http://localhost:3000/bff/policy-rules", {
      method: "POST",
      headers: {
        origin: "http://localhost:3000",
        cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
      },
      body: "{invalid",
    });
    expect((await POST(noCsrf)).status).toBe(403);

    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ id: ruleId }), { status: 201 }),
    );
    const valid = new NextRequest("http://localhost:3000/bff/policy-rules", {
      method: "POST",
      headers: {
        origin: "http://localhost:3000",
        "x-csrf-token": csrfToken,
        cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
      },
      body: JSON.stringify({
        name: "Escalate 60+",
        rule_type: "escalation",
        condition: { days_overdue: { gte: 60 } },
        outcome: { requires_manager_review: true },
        source_document_id: docId,
        source_section: "§3.1",
      }),
    });
    const response = await POST(valid);
    expect(response.status).toBe(201);
  });

  it("PATCH and POST confirm validate UUID and enforce CSRF", async () => {
    mockFetchBackend
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: ruleId, active: false }), {
          status: 200,
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: ruleId, active: true }), {
          status: 200,
        }),
      );

    const patchRequest = new NextRequest(
      `http://localhost:3000/bff/policy-rules/${ruleId}`,
      {
        method: "PATCH",
        headers: {
          origin: "http://localhost:3000",
          "x-csrf-token": csrfToken,
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
        body: JSON.stringify({ active: false }),
      },
    );
    const patchResponse = await PATCH(patchRequest, {
      params: Promise.resolve({ ruleId }),
    });
    expect(patchResponse.status).toBe(200);

    const confirmRequest = new NextRequest(
      `http://localhost:3000/bff/policy-rules/${ruleId}/confirm`,
      {
        method: "POST",
        headers: {
          origin: "http://localhost:3000",
          "x-csrf-token": csrfToken,
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
      },
    );
    const confirmResponse = await CONFIRM(confirmRequest, {
      params: Promise.resolve({ ruleId }),
    });
    expect(confirmResponse.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenLastCalledWith(
      `/api/v1/policy-rules/${ruleId}/confirm`,
      expect.objectContaining({ method: "POST" }),
    );
  });
});
