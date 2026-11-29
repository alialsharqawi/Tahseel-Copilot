// @vitest-environment node

import { afterEach, describe, expect, it, vi } from "vitest";

import { GET } from "./route";

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("GET /api/v1/dashboard/executive proxy", () => {
  it("forwards the three report dates and bearer token to the backend", async () => {
    vi.stubEnv("TAHSEEL_API_URL", "http://backend.test/");
    const fetchMock = vi.fn().mockResolvedValue(
      Response.json({ data_state: "empty" }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const request = new Request(
      "http://frontend.test/api/v1/dashboard/executive?report_date=2026-11-28&period_start=2026-11-01&period_end=2026-11-28&ignored=1",
      { headers: { authorization: "Bearer session-token" } },
    );

    const response = await GET(request);

    expect(fetchMock.mock.calls[0][0]).toBe(
      "http://backend.test/api/v1/dashboard/executive?report_date=2026-11-28&period_start=2026-11-01&period_end=2026-11-28",
    );
    expect(fetchMock.mock.calls[0][1].headers).toEqual({
      Accept: "application/json",
      Authorization: "Bearer session-token",
    });
    expect(response.status).toBe(200);
    await expect(response.json()).resolves.toEqual({ data_state: "empty" });
  });

  it("preserves backend authorization errors", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        Response.json({ detail: "Authentication required." }, { status: 401 }),
      ),
    );

    const response = await GET(
      new Request("http://frontend.test/api/v1/dashboard/executive"),
    );

    expect(response.status).toBe(401);
    await expect(response.json()).resolves.toEqual({
      detail: "Authentication required.",
    });
  });
});
