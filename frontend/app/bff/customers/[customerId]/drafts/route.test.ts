// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../../../lib/backend";
import { hasValidCsrfToken } from "../../../../lib/csrf";
import { POST } from "./route";

vi.mock("../../../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

vi.mock("../../../../lib/csrf", () => ({
  hasValidCsrfToken: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);
const mockHasValidCsrfToken = vi.mocked(hasValidCsrfToken);
const customerId = "62a0b0c1-3a4b-4c5d-8e9f-0123456789ab";
const invoiceId = "472ce490-3471-4f5f-87fd-76a519639e59";

function createRequest(body: string, token = "valid-token"): NextRequest {
  return new NextRequest(
    `http://localhost:3000/bff/customers/${customerId}/drafts`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        cookie: `tahseel_access_token=${token}`,
      },
      body,
    },
  );
}

describe("POST customer draft BFF route", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
    mockHasValidCsrfToken.mockReturnValue(true);
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("forwards the invoice and supported tone through the authenticated proxy", async () => {
    const body = JSON.stringify({ invoice_id: invoiceId, tone: "friendly" });
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ invoice_id: invoiceId, tone: "friendly" }), {
        status: 200,
      }),
    );

    const response = await POST(createRequest(body), {
      params: Promise.resolve({ customerId }),
    });

    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      `/api/v1/customers/${customerId}/drafts`,
      {
        method: "POST",
        headers: {
          Accept: "application/json",
          Authorization: "Bearer valid-token",
          "Content-Type": "application/json",
        },
        body,
        timeoutMs: 60_000,
      },
    );
  });

  it("rejects unsupported tones and extra fields before proxying", async () => {
    const invalidTone = await POST(
      createRequest(JSON.stringify({ invoice_id: invoiceId, tone: "warm" })),
      { params: Promise.resolve({ customerId }) },
    );
    const extraField = await POST(
      createRequest(
        JSON.stringify({
          invoice_id: invoiceId,
          tone: "formal",
          recommendation_id: "invented",
        }),
      ),
      { params: Promise.resolve({ customerId }) },
    );

    expect(invalidTone.status).toBe(422);
    expect(extraField.status).toBe(422);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("blocks generation without CSRF validation before parsing JSON", async () => {
    mockHasValidCsrfToken.mockReturnValue(false);

    const response = await POST(
      createRequest("{not-valid-json"),
      { params: Promise.resolve({ customerId }) },
    );

    expect(response.status).toBe(403);
    expect(response.headers.get("x-tahseel-error-code")).toBe("csrf_invalid");
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("preserves the backend disputed-invoice conflict", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Draft paused" }), { status: 409 }),
    );

    const response = await POST(
      createRequest(JSON.stringify({ invoice_id: invoiceId, tone: "formal" })),
      { params: Promise.resolve({ customerId }) },
    );

    expect(response.status).toBe(409);
  });

  it("allows boolean override_reminder_cap and rejects non-boolean values", async () => {
    const body = JSON.stringify({
      invoice_id: invoiceId,
      tone: "firm",
      override_reminder_cap: true,
    });
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ invoice_id: invoiceId, tone: "firm" }), {
        status: 200,
      }),
    );

    const ok = await POST(createRequest(body), {
      params: Promise.resolve({ customerId }),
    });
    expect(ok.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      `/api/v1/customers/${customerId}/drafts`,
      expect.objectContaining({ body }),
    );

    const bad = await POST(
      createRequest(
        JSON.stringify({
          invoice_id: invoiceId,
          tone: "firm",
          override_reminder_cap: "yes",
        }),
      ),
      { params: Promise.resolve({ customerId }) },
    );
    expect(bad.status).toBe(422);
  });
});
