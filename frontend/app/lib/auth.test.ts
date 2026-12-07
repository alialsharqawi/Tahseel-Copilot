import { afterEach, describe, expect, it, vi } from "vitest";

import {
  mapBackendRole,
  parseAuthenticatedUser,
  shouldUseSecureCookies,
} from "./auth";

const validUser = {
  id: "user-123",
  tenant_id: "tenant-456",
  name: "Test User",
  email: "test@example.com",
  role: "OWNER",
  created_at: "2026-11-29T10:00:00Z",
};

describe("mapBackendRole", () => {
  it.each([
    ["OWNER", "owner"],
    ["FINANCE_MANAGER", "finance_manager"],
    ["COLLECTOR", "collector"],
  ])("maps %s to %s", (backendRole, frontendRole) => {
    expect(mapBackendRole(backendRole)).toBe(frontendRole);
  });

  it.each([["ADMIN"], [""], [null], [undefined], [123]])(
    "rejects an unknown role: %s",
    (role) => {
      expect(mapBackendRole(role)).toBeNull();
    },
  );
});

describe("parseAuthenticatedUser", () => {
  it("parses a valid backend user and maps the role", () => {
    expect(parseAuthenticatedUser(validUser)).toEqual({
      ...validUser,
      role: "owner",
    });
  });

  it("rejects an unknown role", () => {
    expect(
      parseAuthenticatedUser({ ...validUser, role: "ADMIN" }),
    ).toBeNull();
  });

  it("rejects missing required fields", () => {
    const incompleteUser = { ...validUser } as Partial<typeof validUser>;
    delete incompleteUser.tenant_id;

    expect(parseAuthenticatedUser(incompleteUser)).toBeNull();
  });

  it.each([null, undefined, [], "user", 123])(
    "rejects non-object user data",
    (value) => {
      expect(parseAuthenticatedUser(value)).toBeNull();
    },
  );
});

describe("shouldUseSecureCookies", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("uses false for plain HTTP even when NODE_ENV is production", () => {
    vi.stubEnv("NODE_ENV", "production");
    expect(
      shouldUseSecureCookies({
        url: "http://localhost:3000/bff/auth/login",
        headers: new Headers(),
      }),
    ).toBe(false);
  });

  it("uses true when x-forwarded-proto is https or request URL is https", () => {
    expect(
      shouldUseSecureCookies({
        url: "http://frontend:3000/bff/auth/login",
        headers: new Headers({ "x-forwarded-proto": "https" }),
      }),
    ).toBe(true);

    expect(
      shouldUseSecureCookies({
        url: "https://localhost/bff/auth/login",
        headers: new Headers(),
      }),
    ).toBe(true);
  });

  it("respects explicit COOKIE_SECURE env override", () => {
    vi.stubEnv("COOKIE_SECURE", "true");
    expect(
      shouldUseSecureCookies({
        url: "http://localhost:3000/bff/auth/login",
        headers: new Headers(),
      }),
    ).toBe(true);

    vi.stubEnv("COOKIE_SECURE", "false");
    expect(
      shouldUseSecureCookies({
        url: "https://localhost/bff/auth/login",
        headers: new Headers({ "x-forwarded-proto": "https" }),
      }),
    ).toBe(false);
  });
});
