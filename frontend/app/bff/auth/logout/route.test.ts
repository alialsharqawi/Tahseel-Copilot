// @vitest-environment node

import { describe, expect, it } from "vitest";
import { NextRequest } from "next/server";

import { POST } from "./route";

const token = "a".repeat(64);

function createRequest(
  origin = "http://localhost:3000",
  csrfToken?: string,
): NextRequest {
  const headers = new Headers({
    origin,
    cookie: `tahseel_access_token=access-token; tahseel_csrf_token=${token}`,
  });

  if (csrfToken) {
    headers.set("x-csrf-token", csrfToken);
  }

  return new NextRequest("http://localhost:3000/bff/auth/logout", {
    method: "POST",
    headers,
  });
}

describe("POST /bff/auth/logout", () => {
  it("rejects requests without a valid CSRF token", async () => {
    const response = await POST(createRequest());

    expect(response.status).toBe(403);
    expect(response.cookies.get("tahseel_access_token")).toBeUndefined();
  });

  it("rejects requests from a different origin", async () => {
    const response = await POST(
      createRequest("https://attacker.example", token),
    );

    expect(response.status).toBe(403);
  });

  it("clears both session cookies after valid logout", async () => {
    const response = await POST(
      createRequest("http://localhost:3000", token),
    );

    expect(response.status).toBe(204);
    expect(response.cookies.get("tahseel_access_token")?.maxAge).toBe(0);
    expect(response.cookies.get("tahseel_csrf_token")?.maxAge).toBe(0);
    expect(response.headers.get("cache-control")).toBe("no-store");
  });
});
