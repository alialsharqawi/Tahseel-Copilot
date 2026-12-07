// @vitest-environment node

import { afterEach, describe, expect, it, vi } from "vitest";

import { isAllowedOrigin } from "./origins";

describe("isAllowedOrigin", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("accepts an origin from the configured comma-separated allowlist", () => {
    vi.stubEnv("ALLOWED_ORIGINS", "https://app.example, https://admin.example");

    expect(isAllowedOrigin("https://admin.example")).toBe(true);
  });

  it("rejects an origin outside the configured allowlist", () => {
    vi.stubEnv("ALLOWED_ORIGINS", "https://app.example");

    expect(isAllowedOrigin("https://evil.example")).toBe(false);
  });

  it("uses the local origins when the allowlist is unset", () => {
    vi.stubEnv("ALLOWED_ORIGINS", "");

    expect(isAllowedOrigin("http://localhost:3000")).toBe(true);
    expect(isAllowedOrigin("http://127.0.0.1:3000")).toBe(true);
    expect(isAllowedOrigin("http://localhost")).toBe(true);
    expect(isAllowedOrigin("https://localhost")).toBe(true);
  });

  it("normalizes trailing slashes when comparing origins", () => {
    vi.stubEnv("ALLOWED_ORIGINS", "https://app.example/, https://admin.example///");

    expect(isAllowedOrigin("https://app.example")).toBe(true);
    expect(isAllowedOrigin("https://app.example/")).toBe(true);
    expect(isAllowedOrigin("https://admin.example")).toBe(true);
  });

  it("rejects a missing origin", () => {
    vi.stubEnv("ALLOWED_ORIGINS", "http://localhost:3000,https://localhost");

    expect(isAllowedOrigin(null)).toBe(false);
  });
});
