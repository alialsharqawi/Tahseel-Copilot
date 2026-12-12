// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { fetchBackend } from "../../lib/backend";
import { GET, PUT } from "./route";

vi.mock("../../lib/backend", () => ({
  fetchBackend: vi.fn(),
}));

const mockFetchBackend = vi.mocked(fetchBackend);
const csrfToken = "d".repeat(64);

describe("Settings BFF routes", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("NODE_ENV", "test");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("GET /bff/settings forwards request and hides raw 5xx payloads", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "secret db stacktrace" }), {
        status: 500,
      }),
    );

    const request = new NextRequest("http://localhost:3000/bff/settings", {
      headers: { cookie: "tahseel_access_token=token-1" },
    });
    const response = await GET(request);
    expect(response.status).toBe(502);
    expect(await response.json()).toEqual({
      detail: "Settings service unavailable",
    });
  });

  it("PUT /bff/settings checks CSRF first and rejects unsupported fields", async () => {
    const noCsrf = new NextRequest("http://localhost:3000/bff/settings", {
      method: "PUT",
      headers: {
        origin: "http://localhost:3000",
        cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
      },
      body: "{bad",
    });
    expect((await PUT(noCsrf)).status).toBe(403);

    const badField = new NextRequest("http://localhost:3000/bff/settings", {
      method: "PUT",
      headers: {
        origin: "http://localhost:3000",
        "x-csrf-token": csrfToken,
        cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
      },
      body: JSON.stringify({ tenant_id: "override-attempt" }),
    });
    expect((await PUT(badField)).status).toBe(400);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });

  it("PUT /bff/settings forwards validated allow-listed payload", async () => {
    mockFetchBackend.mockResolvedValueOnce(
      new Response(JSON.stringify({ tenant_id: "t1", settings: {} }), {
        status: 200,
      }),
    );

    const payload = {
      risk_weights: {
        days_overdue: 40,
        historical_payment_delay: 20,
        broken_promises: 20,
        recent_payment_behavior: 20,
      },
      escalation_trigger_days: [30, 60, 90],
      promise_grace_days: 2,
      timezone: "Africa/Cairo",
      tone_defaults_by_tier: { strategic: "formal", regular: "friendly" },
    };

    const request = new NextRequest("http://localhost:3000/bff/settings", {
      method: "PUT",
      headers: {
        origin: "http://localhost:3000",
        "x-csrf-token": csrfToken,
        cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
      },
      body: JSON.stringify(payload),
    });

    const response = await PUT(request);
    expect(response.status).toBe(200);
    expect(mockFetchBackend).toHaveBeenCalledWith(
      "/api/v1/settings",
      expect.objectContaining({
        method: "PUT",
        body: JSON.stringify(payload),
      }),
    );
  });

  it("PUT /bff/settings rejects invalid timezone and non-integer urgency day windows", async () => {
    const badTz = new NextRequest("http://localhost:3000/bff/settings", {
      method: "PUT",
      headers: {
        origin: "http://localhost:3000",
        "x-csrf-token": csrfToken,
        cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
      },
      body: JSON.stringify({ timezone: "  " }),
    });
    expect((await PUT(badTz)).status).toBe(400);

    const badUrgency = new NextRequest("http://localhost:3000/bff/settings", {
      method: "PUT",
      headers: {
        origin: "http://localhost:3000",
        "x-csrf-token": csrfToken,
        cookie: `tahseel_access_token=token-1; tahseel_csrf_token=${csrfToken}`,
      },
      body: JSON.stringify({
        urgency: {
          broken_promise_multiplier: 2.0,
          broken_promise_window_days: 7,
          escalation_crossing_multiplier: 2.0,
          escalation_crossing_window_days: 7,
          upcoming_promise_multiplier: 1.5,
          upcoming_promise_window_days: 3,
          no_contact_multiplier: 1.5,
          follow_up_interval_days: 7.5,
          default_multiplier: 1.0,
        },
      }),
    });
    expect((await PUT(badUrgency)).status).toBe(400);
    expect(mockFetchBackend).not.toHaveBeenCalled();
  });
});
