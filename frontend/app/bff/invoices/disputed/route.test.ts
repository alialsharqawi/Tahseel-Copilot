// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../../lib/backend";
import { GET } from "./route";
import { PATCH } from "../../customers/[customerId]/invoices/[invoiceId]/dispute/route";

vi.mock("../../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);
const csrfToken = "a".repeat(64);
const customerId = "11111111-1111-4111-8111-111111111111";
const invoiceId = "22222222-2222-4222-8222-222222222222";

describe("Disputed invoices BFF routes", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("GET /bff/invoices/disputed forwards report_date with cookie auth", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          report_date: "2026-12-01",
          count: 0,
          total_disputed_outstanding: "0.00",
          items: [],
        }),
        { status: 200 },
      ),
    );

    const request = new NextRequest(
      "http://localhost:3000/bff/invoices/disputed?report_date=2026-12-01",
      { headers: { cookie: "tahseel_access_token=token-1" } },
    );
    const response = await GET(request);

    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      "/api/v1/invoices/disputed?report_date=2026-12-01",
      expect.objectContaining({
        method: "GET",
        headers: expect.objectContaining({ Authorization: "Bearer token-1" }),
      }),
    );
  });

  it("GET /bff/invoices/disputed rejects invalid report_date", async () => {
    const request = new NextRequest(
      "http://localhost:3000/bff/invoices/disputed?report_date=not-a-date",
      { headers: { cookie: "tahseel_access_token=token-1" } },
    );
    const response = await GET(request);

    expect(response.status).toBe(400);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("PATCH dispute rejects missing CSRF before reading JSON body", async () => {
    const request = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}/invoices/${invoiceId}/dispute`,
      {
        method: "PATCH",
        headers: {
          origin: "http://localhost:3000",
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
        body: "{bad-json",
      },
    );

    const response = await PATCH(request, {
      params: Promise.resolve({ customerId, invoiceId }),
    });

    expect(response.status).toBe(403);
    expect(response.headers.get("x-tahseel-error-code")).toBe("csrf_invalid");
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("PATCH dispute rejects unknown fields and forwards valid allow-listed payload", async () => {
    const badRequest = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}/invoices/${invoiceId}/dispute`,
      {
        method: "PATCH",
        headers: {
          origin: "http://localhost:3000",
          "x-csrf-token": csrfToken,
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
        body: JSON.stringify({ disputed: false, extra: true }),
      },
    );

    const badResponse = await PATCH(badRequest, {
      params: Promise.resolve({ customerId, invoiceId }),
    });
    expect(badResponse.status).toBe(400);

    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ id: invoiceId, status: "open" }), {
        status: 200,
      }),
    );

    const okRequest = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}/invoices/${invoiceId}/dispute`,
      {
        method: "PATCH",
        headers: {
          origin: "http://localhost:3000",
          "x-csrf-token": csrfToken,
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
        body: JSON.stringify({ disputed: false, reason: "Resolved by credit note" }),
      },
    );

    const okResponse = await PATCH(okRequest, {
      params: Promise.resolve({ customerId, invoiceId }),
    });
    expect(okResponse.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      `/api/v1/customers/${customerId}/invoices/${invoiceId}/dispute`,
      expect.objectContaining({
        method: "PATCH",
        body: JSON.stringify({
          disputed: false,
          reason: "Resolved by credit note",
        }),
      }),
    );
  });
});
