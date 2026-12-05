import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import CustomersPage from "./page";
import { AuthProvider } from "../components/auth-provider";
import { LocaleProvider } from "../i18n/locale-provider";

const user = {
  id: "user-123",
  tenant_id: "tenant-456",
  name: "Synthetic Collector",
  email: "collector@example.test",
  role: "COLLECTOR",
  created_at: "2026-12-01T10:00:00Z",
};
const fetchMock = vi.fn<typeof fetch>();
const { mockUsePathname, mockRouterReplace } = vi.hoisted(() => ({
  mockUsePathname: vi.fn(),
  mockRouterReplace: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: mockUsePathname,
  useRouter: () => ({ replace: mockRouterReplace }),
}));

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

beforeEach(() => {
  window.localStorage.clear();
  fetchMock.mockReset();
  mockUsePathname.mockReturnValue("/customers");
  fetchMock.mockImplementation((input) => {
    const url = String(input);
    if (url === "/bff/auth/me") {
      return Promise.resolve(jsonResponse({ user }));
    }
    if (url === "/bff/customers") {
      return Promise.resolve(jsonResponse([]));
    }
    return Promise.reject(new Error(`Unexpected request: ${url}`));
  });
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.unstubAllGlobals();
});

describe("CustomersPage", () => {
  it("links the customer directory to the preserved cited-memory workflow", async () => {
    render(
      <LocaleProvider>
        <AuthProvider>
          <CustomersPage />
        </AuthProvider>
      </LocaleProvider>,
    );

    const recallLink = await screen.findByRole("link", {
      name: "Ask about a previous customer agreement.",
    });
    expect(recallLink.getAttribute("href")).toBe("/customers/recall");
  });
});
