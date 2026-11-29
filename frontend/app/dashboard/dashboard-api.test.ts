import { afterEach, describe, expect, it, vi } from "vitest";

import { fetchExecutiveDashboard } from "./dashboard-api";
import type { ExecutiveDashboardResponse } from "./dashboard-api";

function dashboardData(): ExecutiveDashboardResponse {
  return {
    report_date: "2026-11-28",
    period_start: "2026-11-01",
    period_end: "2026-11-28",
    data_state: "available",
    kpis: {
      availability: "available",
      total_receivables: "100",
      overdue_receivables: "25",
      overdue_ratio: "0.25",
      disputed_outstanding: "0",
      adbt_days: null,
      dso: { value: null, opening_ar_assumed: true, null_reason: "zero_credit_sales" },
      high_risk_exposure: {
        availability: "unavailable",
        value: null,
        reason: "risk_service_not_implemented",
      },
    },
    expected_cash: {
      availability: "unavailable",
      reason: "forecast_service_not_implemented",
      next_7_days: { low: null, expected: null, high: null, confidence: null },
      next_30_days: { low: null, expected: null, high: null, confidence: null },
    },
    aging: {
      availability: "available",
      buckets: [
        { key: "Current", lower_day: null, upper_day: null, total: "75", disputed: "0" },
      ],
    },
    top_accounts: {
      availability: "available",
      ordering: "overdue_amount_descending",
      items: [],
    },
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  window.sessionStorage.clear();
});

describe("executive dashboard API client", () => {
  it("rejects requests when no access token is available", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      fetchExecutiveDashboard(null, undefined, new Date(2026, 10, 28)),
    ).rejects.toMatchObject({
      name: "DashboardAuthError",
    });

    expect(fetchMock).not.toHaveBeenCalled();
  });
  it("requests the protected endpoint with report dates and the bearer token", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => dashboardData(),
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = await fetchExecutiveDashboard(
      "private-test-token",
      undefined,
      new Date(2026, 10, 28, 12),
    );

    expect(result.data_state).toBe("available");
    expect(String(fetchMock.mock.calls[0][0])).toBe(
      "/api/v1/dashboard/executive?report_date=2026-11-28&period_start=2026-11-01&period_end=2026-11-28",
    );
    expect(fetchMock.mock.calls[0][1]).toMatchObject({
      method: "GET",
      headers: {
        Accept: "application/json",
        Authorization: "Bearer private-test-token",
      },
      credentials: "omit",
      cache: "no-store",
    });
  });

  it("clears an expired session token and reports the HTTP error", async () => {
    window.sessionStorage.setItem("tahseel-access-token", "expired-token");
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 401,
        json: async () => ({ detail: "Authentication required." }),
      }),
    );

    await expect(
      fetchExecutiveDashboard("expired-token", undefined, new Date(2026, 10, 28)),
    ).rejects.toMatchObject({ status: 401 });
    expect(window.sessionStorage.getItem("tahseel-access-token")).toBeNull();
  });

  it("rejects malformed response payloads instead of rendering unvalidated values", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => ({ data_state: "available" }),
      }),
    );

    await expect(
      fetchExecutiveDashboard("valid-token", undefined, new Date(2026, 10, 28)),
    ).rejects.toMatchObject({ status: 200 });
  });
});
