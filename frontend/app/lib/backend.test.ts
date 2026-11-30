// @vitest-environment node

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fetchBackend, getBackendUrl } from "./backend";

describe("Backend helper", () => {
  beforeEach(() => {
    vi.stubEnv("BACKEND_INTERNAL_URL", "http://backend:8000");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
  });

  describe("getBackendUrl", () => {
    it("builds a backend URL", () => {
      expect(getBackendUrl("/api/v1/auth/me").toString()).toBe(
        "http://backend:8000/api/v1/auth/me",
      );
    });

    it("rejects invalid API paths", () => {
      expect(() => getBackendUrl("api/v1/auth/me")).toThrow();
      expect(() => getBackendUrl("//example.com/path")).toThrow();
    });

    it("throws when the backend URL is missing", () => {
      vi.stubEnv("BACKEND_INTERNAL_URL", "");

      expect(() => getBackendUrl("/api/v1/auth/me")).toThrow(
        "BACKEND_INTERNAL_URL is not configured",
      );
    });
  });

  describe("fetchBackend", () => {
    it("sends requests without caching", async () => {
      const response = new Response("ok");
      const fetchSpy = vi
        .spyOn(globalThis, "fetch")
        .mockResolvedValue(response);

      const result = await fetchBackend("/api/v1/auth/me");

      expect(result).toBe(response);
      expect(fetchSpy).toHaveBeenCalledWith(
        new URL("http://backend:8000/api/v1/auth/me"),
        expect.objectContaining({ cache: "no-store" }),
      );
    });
  });
});
