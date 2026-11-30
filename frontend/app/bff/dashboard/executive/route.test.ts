// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../../lib/backend";
import { GET } from "./route";

vi.mock("../../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);

const dashboardQuery =
  "report_date=2026-03-31&period_start=2026-03-01&period_end=2026-03-31";

function createRequest(query = dashboardQuery, token?: string): NextRequest {
  return new NextRequest(
    `http://localhost:3000/bff/dashboard/executive?${query}`,
    {
      headers: token ? { cookie: `tahseel_access_token=${token}` } : {},
    },
  );
}

describe("GET /bff/dashboard/executive", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("requires the existing access-token cookie", async () => {
    const response = await GET(createRequest());

    expect(response.status).toBe(401);
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it.each([
    ["missing required date", "period_start=2026-03-01&period_end=2026-03-31"],
    [
      "invalid calendar date",
      "report_date=2026-02-30&period_start=2026-02-01&period_end=2026-03-31",
    ],
    [
      "invalid date format",
      "report_date=03-31-2026&period_start=2026-03-01&period_end=2026-03-31",
    ],
    [
      "reversed period",
      "report_date=2026-03-01&period_start=2026-03-31&period_end=2026-03-01",
    ],
    [
      "report date outside period",
      "report_date=2026-04-01&period_start=2026-03-01&period_end=2026-03-31",
    ],
    [
      "duplicate date parameter",
      "report_date=2026-03-31&report_date=2026-03-30&period_start=2026-03-01&period_end=2026-03-31",
    ],
    [
      "browser-supplied tenant",
      `${dashboardQuery}&tenant_id=another-tenant`,
    ],
    ["browser-supplied role", `${dashboardQuery}&role=OWNER`],
  ])("rejects %s without calling the backend", async (_label, query) => {
    const response = await GET(createRequest(query, "valid-token"));

    expect(response.status).toBe(400);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("forwards the bearer token and only the validated date parameters", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          data_state: "available",
          kpis: { total_receivables: "9007199254740993.05" },
        }),
        { status: 200 },
      ),
    );

    const response = await GET(
      createRequest(`${dashboardQuery}&ignored=value`, "valid-token"),
    );

    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      `/api/v1/dashboard/executive?${dashboardQuery}`,
      {
        method: "GET",
        headers: {
          Accept: "application/json",
          Authorization: "Bearer valid-token",
        },
      },
    );
    expect(await response.json()).toEqual({
      data_state: "available",
      kpis: { total_receivables: "9007199254740993.05" },
    });
    expect(response.headers.get("cache-control")).toBe("no-store");
  });

  it("clears both session cookies when the backend returns 401", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Invalid token" }), {
        status: 401,
      }),
    );

    const response = await GET(createRequest(dashboardQuery, "expired-token"));

    expect(response.status).toBe(401);
    expect(response.cookies.get("tahseel_access_token")?.maxAge).toBe(0);
    expect(response.cookies.get("tahseel_csrf_token")?.maxAge).toBe(0);
  });

  it("preserves backend authorization failures without clearing the session", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Forbidden" }), { status: 403 }),
    );

    const response = await GET(createRequest(dashboardQuery, "valid-token"));

    expect(response.status).toBe(403);
    expect(response.cookies.get("tahseel_access_token")).toBeUndefined();
  });

  it("returns an explicit unavailable response when the backend cannot be reached", async () => {
    mockFetchBackend.mockRejectedValueOnce(new Error("Connection refused"));

    const response = await GET(createRequest(dashboardQuery, "valid-token"));

    expect(response.status).toBe(503);
    expect(await response.json()).toEqual({
      detail: "Dashboard service unavailable",
    });
  });

  it("maps backend server failures to a bad-gateway response", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Internal error" }), {
        status: 500,
      }),
    );

    const response = await GET(createRequest(dashboardQuery, "valid-token"));

    expect(response.status).toBe(502);
    expect(await response.json()).toEqual({
      detail: "Dashboard service unavailable",
    });
  });

  it("rejects a malformed successful backend response", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response("not-json", { status: 200 }),
    );

    const response = await GET(createRequest(dashboardQuery, "valid-token"));

    expect(response.status).toBe(502);
  });
});
