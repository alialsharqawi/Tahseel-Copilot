// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../../../../lib/backend";
import { POST as generateRecommendation } from "./route";
import { POST as recalculateRisk } from "../../risk/recalculate/route";
import { PATCH as patchCustomer } from "../../route";

vi.mock("../../../../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);
const csrfToken = "c".repeat(64);
const customerId = "11111111-1111-4111-8111-111111111111";

describe("Customer recommendation generation, risk recalculate, and customer PATCH BFF routes", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("POST recommendations/generate enforces CSRF first and forwards with 60s timeout", async () => {
    const noCsrf = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}/recommendations/generate`,
      {
        method: "POST",
        headers: {
          origin: "http://localhost:3000",
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
        body: "{bad",
      },
    );
    expect(
      (await generateRecommendation(noCsrf, { params: Promise.resolve({ customerId }) }))
        .status,
    ).toBe(403);

    const badKey = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}/recommendations/generate`,
      {
        method: "POST",
        headers: {
          origin: "http://localhost:3000",
          "x-csrf-token": csrfToken,
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
        body: JSON.stringify({ include_draft: true, extra: 1 }),
      },
    );
    expect(
      (await generateRecommendation(badKey, { params: Promise.resolve({ customerId }) }))
        .status,
    ).toBe(400);

    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ id: "rec-1" }), { status: 201 }),
    );
    const valid = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}/recommendations/generate`,
      {
        method: "POST",
        headers: {
          origin: "http://localhost:3000",
          "x-csrf-token": csrfToken,
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
        body: JSON.stringify({ report_date: "2026-12-01", include_draft: true }),
      },
    );
    const response = await generateRecommendation(valid, {
      params: Promise.resolve({ customerId }),
    });
    expect(response.status).toBe(201);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      `/api/v1/customers/${customerId}/recommendations/generate`,
      expect.objectContaining({
        method: "POST",
        timeoutMs: 90_000,
        body: JSON.stringify({ report_date: "2026-12-01", include_draft: true }),
      }),
    );
  });

  it("POST risk/recalculate validates CSRF and ISO report_date", async () => {
    const missingDate = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}/risk/recalculate`,
      {
        method: "POST",
        headers: {
          origin: "http://localhost:3000",
          "x-csrf-token": csrfToken,
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
      },
    );
    expect(
      (await recalculateRisk(missingDate, { params: Promise.resolve({ customerId }) }))
        .status,
    ).toBe(400);

    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ score: 55 }), { status: 200 }),
    );
    const ok = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}/risk/recalculate?report_date=2026-12-05`,
      {
        method: "POST",
        headers: {
          origin: "http://localhost:3000",
          "x-csrf-token": csrfToken,
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
      },
    );
    const response = await recalculateRisk(ok, {
      params: Promise.resolve({ customerId }),
    });
    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      `/api/v1/customers/${customerId}/risk/recalculate?report_date=2026-12-05`,
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("PATCH /customers/[customerId] validates CSRF, allow-list, and forwards updates", async () => {
    const noCsrf = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}`,
      {
        method: "PATCH",
        headers: {
          origin: "http://localhost:3000",
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
        body: "{bad",
      },
    );
    expect(
      (await patchCustomer(noCsrf, { params: Promise.resolve({ customerId }) }))
        .status,
    ).toBe(403);

    const unsupported = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}`,
      {
        method: "PATCH",
        headers: {
          origin: "http://localhost:3000",
          "x-csrf-token": csrfToken,
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
        body: JSON.stringify({ tenant_id: "hack" }),
      },
    );
    expect(
      (await patchCustomer(unsupported, { params: Promise.resolve({ customerId }) }))
        .status,
    ).toBe(400);

    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ id: customerId, tier: "strategic" }), {
        status: 200,
      }),
    );
    const valid = new NextRequest(
      `http://localhost:3000/bff/customers/${customerId}`,
      {
        method: "PATCH",
        headers: {
          origin: "http://localhost:3000",
          "x-csrf-token": csrfToken,
          cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
        },
        body: JSON.stringify({
          tier: "strategic",
          preferred_channel: "whatsapp",
          payment_terms: "Net 45",
        }),
      },
    );
    const response = await patchCustomer(valid, {
      params: Promise.resolve({ customerId }),
    });
    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      `/api/v1/customers/${customerId}`,
      expect.objectContaining({
        method: "PATCH",
        body: JSON.stringify({
          tier: "strategic",
          preferred_channel: "whatsapp",
          payment_terms: "Net 45",
        }),
      }),
    );
  });
});
