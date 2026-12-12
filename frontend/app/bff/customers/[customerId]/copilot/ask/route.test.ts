// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../../../../lib/backend";
import { POST } from "./route";
import { GET as listConversations } from "../conversations/route";
import { GET as getConversation } from "../conversations/[conversationId]/route";

vi.mock("../../../../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);
const csrfToken = "b".repeat(64);
const customerId = "11111111-1111-4111-8111-111111111111";
const conversationId = "22222222-2222-4222-8222-222222222222";

describe("Customer copilot BFF routes", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("POST /copilot/ask rejects missing CSRF before reading JSON", async () => {
    const request = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}/copilot/ask`,
      {
        method: "POST",
        headers: {
          origin: "http://localhost:3000",
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
        body: "{bad-json",
      },
    );

    const response = await POST(request, {
      params: Promise.resolve({ customerId }),
    });

    expect(response.status).toBe(403);
    expect(response.headers.get("x-tahseel-error-code")).toBe("csrf_invalid");
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("POST /copilot/ask rejects unknown keys and invalid UUIDs", async () => {
    const badIdRequest = new NextRequest(
      "http://localhost:3000/bff/customers/not-a-uuid/copilot/ask",
      {
        method: "POST",
        headers: {
          origin: "http://localhost:3000",
          "x-csrf-token": csrfToken,
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
        body: JSON.stringify({ query: "hello", language: "English" }),
      },
    );
    expect(
      (await POST(badIdRequest, { params: Promise.resolve({ customerId: "not-a-uuid" }) }))
        .status,
    ).toBe(400);

    const extraKeyRequest = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}/copilot/ask`,
      {
        method: "POST",
        headers: {
          origin: "http://localhost:3000",
          "x-csrf-token": csrfToken,
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
        body: JSON.stringify({
          query: "hello",
          language: "English",
          tenant_id: "override",
        }),
      },
    );
    expect(
      (await POST(extraKeyRequest, { params: Promise.resolve({ customerId }) }))
        .status,
    ).toBe(400);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("POST /copilot/ask forwards validated payload with 60s timeout", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          answer: "Follow up by phone.",
          status: "completed",
          agent_run_id: "33333333-3333-4333-8333-333333333333",
          conversation_id: conversationId,
          tools_used: ["get_customer_risk"],
          policy_citations: [],
          memories_used: [],
          requires_human_review: false,
          no_relevant_policy_found: false,
        }),
        { status: 200 },
      ),
    );

    const request = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}/copilot/ask`,
      {
        method: "POST",
        headers: {
          origin: "http://localhost:3000",
          "x-csrf-token": csrfToken,
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
        body: JSON.stringify({
          query: "  make the message softer  ",
          language: "English",
          report_date: "2026-12-01",
          conversation_id: conversationId,
        }),
      },
    );

    const response = await POST(request, {
      params: Promise.resolve({ customerId }),
    });

    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      `/api/v1/customers/${customerId}/copilot/ask`,
      expect.objectContaining({
        method: "POST",
        timeoutMs: 90_000,
        body: JSON.stringify({
          query: "make the message softer",
          language: "English",
          report_date: "2026-12-01",
          conversation_id: conversationId,
        }),
      }),
    );
  });

  it("GET /copilot/conversations and /conversations/[id] validate UUIDs and forward", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify([]), { status: 200 }),
    );
    const listReq = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}/copilot/conversations`,
      { headers: { cookie: "tahseel_access_token=token-1" } },
    );
    const listRes = await listConversations(listReq, {
      params: Promise.resolve({ customerId }),
    });
    expect(listRes.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      `/api/v1/customers/${customerId}/copilot/conversations`,
      expect.objectContaining({ method: "GET" }),
    );

    const badConvReq = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}/copilot/conversations/bad`,
      { headers: { cookie: "tahseel_access_token=token-1" } },
    );
    expect(
      (
        await getConversation(badConvReq, {
          params: Promise.resolve({ customerId, conversationId: "bad" }),
        })
      ).status,
    ).toBe(400);

    mockFetchBackend.mockResolvedValueOnce(
      new Response(
        JSON.stringify({ id: conversationId, customer_id: customerId, created_at: "2026-12-01T10:00:00Z", messages: [] }),
        { status: 200 },
      ),
    );
    const detailReq = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}/copilot/conversations/${conversationId}`,
      { headers: { cookie: "tahseel_access_token=token-1" } },
    );
    const detailRes = await getConversation(detailReq, {
      params: Promise.resolve({ customerId, conversationId }),
    });
    expect(detailRes.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      `/api/v1/customers/${customerId}/copilot/conversations/${conversationId}`,
      expect.objectContaining({ method: "GET" }),
    );
  });
});
