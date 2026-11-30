// @vitest-environment node

import { describe, expect, it } from "vitest";
import { NextRequest } from "next/server";

import { hasValidCsrfToken } from "./csrf";

const validToken = "a".repeat(64);

function createRequest(options: {
  origin?: string;
  cookie?: string;
  header?: string;
} = {}): NextRequest {
  const headers = new Headers();

  if (options.origin !== undefined) {
    headers.set("origin", options.origin);
  }

  if (options.cookie !== undefined) {
    headers.set("cookie", `tahseel_csrf_token=${options.cookie}`);
  }

  if (options.header !== undefined) {
    headers.set("x-csrf-token", options.header);
  }

  return new NextRequest("http://localhost:3000/bff/auth/logout", {
    method: "POST",
    headers,
  });
}

describe("hasValidCsrfToken", () => {
  it("accepts a matching token from the same origin", () => {
    const request = createRequest({
      origin: "http://localhost:3000",
      cookie: validToken,
      header: validToken,
    });

    expect(hasValidCsrfToken(request)).toBe(true);
  });

  it("rejects a different origin", () => {
    const request = createRequest({
      origin: "https://attacker.example",
      cookie: validToken,
      header: validToken,
    });

    expect(hasValidCsrfToken(request)).toBe(false);
  });

  it("rejects a missing origin", () => {
    const request = createRequest({
      cookie: validToken,
      header: validToken,
    });

    expect(hasValidCsrfToken(request)).toBe(false);
  });

  it("rejects a missing CSRF header", () => {
    const request = createRequest({
      origin: "http://localhost:3000",
      cookie: validToken,
    });

    expect(hasValidCsrfToken(request)).toBe(false);
  });

  it("rejects a missing CSRF cookie", () => {
    const request = createRequest({
      origin: "http://localhost:3000",
      header: validToken,
    });

    expect(hasValidCsrfToken(request)).toBe(false);
  });

  it("rejects mismatched or malformed tokens", () => {
    const mismatched = createRequest({
      origin: "http://localhost:3000",
      cookie: validToken,
      header: "b".repeat(64),
    });

    const malformed = createRequest({
      origin: "http://localhost:3000",
      cookie: "invalid",
      header: "invalid",
    });

    expect(hasValidCsrfToken(mismatched)).toBe(false);
    expect(hasValidCsrfToken(malformed)).toBe(false);
  });
});
