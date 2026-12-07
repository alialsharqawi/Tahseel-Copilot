// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../../lib/backend";
import { GET } from "./route";

vi.mock("../../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);

describe("GET /bff/receivables/health-report", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("forwards valid report_date and masks 5xx responses", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ report_date: "2026-12-01" }), {
        status: 200,
      }),
    );
    const okReq = new NextRequest(
      "http://localhost:3000/bff/receivables/health-report?report_date=2026-12-01",
      { headers: { cookie: "tahseel_access_token=token-1" } },
    );
    const okRes = await GET(okReq);
    expect(okRes.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      "/api/v1/receivables/health-report?report_date=2026-12-01",
      expect.objectContaining({ method: "GET" }),
    );

    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "db trace" }), { status: 500 }),
    );
    const errRes = await GET(
      new NextRequest("http://localhost:3000/bff/receivables/health-report", {
        headers: { cookie: "tahseel_access_token=token-1" },
      }),
    );
    expect(errRes.status).toBe(502);
    expect(await errRes.json()).toEqual({
      detail: "Receivables health report service unavailable",
    });
  });

  it("rejects invalid report_date or tenant_id query parameters", async () => {
    const badDate = new NextRequest(
      "http://localhost:3000/bff/receivables/health-report?report_date=2026-99-99",
      { headers: { cookie: "tahseel_access_token=token-1" } },
    );
    expect((await GET(badDate)).status).toBe(400);

    const tenantOverride = new NextRequest(
      "http://localhost:3000/bff/receivables/health-report?tenant_id=other",
      { headers: { cookie: "tahseel_access_token=token-1" } },
    );
    expect((await GET(tenantOverride)).status).toBe(400);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });
});
