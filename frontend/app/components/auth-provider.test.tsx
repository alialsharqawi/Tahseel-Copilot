import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthProvider, useAuth } from "./auth-provider";
import { Shell } from "./shell";
import { LocaleProvider } from "../i18n/locale-provider";
import Home from "../page";

const { mockUsePathname, mockRouterReplace } = vi.hoisted(() => ({
  mockUsePathname: vi.fn(),
  mockRouterReplace: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: mockUsePathname,
  useRouter: () => ({ replace: mockRouterReplace }),
}));

const authenticatedUser = {
  id: "user-123",
  tenant_id: "tenant-456",
  name: "Test Owner",
  email: "owner@example.com",
  role: "OWNER",
  created_at: "2026-11-29T10:00:00Z",
};

const csrfToken = "e".repeat(64);
const fetchMock = vi.fn<typeof fetch>();

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function FormPreservationHarness() {
  const { status, user, refreshSession, logout } = useAuth();
  const [draft, setDraft] = useState("");

  if (status === "loading") {
    return <p>Loading session</p>;
  }
  if (status === "unauthenticated" || !user) {
    return <p>Signed out</p>;
  }

  return (
    <Shell role={user.role} title="navigation.settings">
      <input
        aria-label="Unsaved note"
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
      />
      <button
        type="button"
        onClick={() => void refreshSession({ preserveOnUnauthorized: true })}
      >
        Revalidate preserve
      </button>
      <button type="button" onClick={() => void logout()}>
        Force logout
      </button>
    </Shell>
  );
}

beforeEach(() => {
  window.localStorage.clear();
  document.cookie = "tahseel_csrf_token=; Max-Age=0; path=/";
  fetchMock.mockReset();
  mockRouterReplace.mockReset();
  mockUsePathname.mockReturnValue("/settings");
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  document.cookie = "tahseel_csrf_token=; Max-Age=0; path=/";
  vi.unstubAllGlobals();
});

describe("AuthProvider runtime safety", () => {
  it("preserves unsaved form input and shows an inline re-auth notice on 401 revalidation", async () => {
    let meCalls = 0;
    fetchMock.mockImplementation((input) => {
      if (String(input) === "/bff/auth/me") {
        meCalls += 1;
        return Promise.resolve(
          meCalls === 1
            ? jsonResponse({ user: authenticatedUser }, 200)
            : jsonResponse({ detail: "Expired" }, 401),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${String(input)}`));
    });

    render(
      <LocaleProvider>
        <AuthProvider>
          <FormPreservationHarness />
        </AuthProvider>
      </LocaleProvider>,
    );

    const input = await screen.findByLabelText("Unsaved note");
    fireEvent.change(input, { target: { value: "Important unsaved edits" } });
    fireEvent.click(
      screen.getByRole("button", { name: "Revalidate preserve" }),
    );

    expect(
      await screen.findByText(
        "Your session has expired. Sign in in a new tab to keep your current form entries, then retry your action.",
      ),
    ).toBeTruthy();
    expect(screen.getByLabelText("Unsaved note")).toHaveProperty(
      "value",
      "Important unsaved edits",
    );
  });

  it("clears client auth state on logout even when the CSRF cookie is missing or logout returns 403", async () => {
    fetchMock.mockImplementation((input) => {
      if (String(input) === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: authenticatedUser }, 200));
      }
      if (String(input) === "/bff/auth/logout") {
        return Promise.resolve(jsonResponse({ detail: "Invalid CSRF" }, 403));
      }
      return Promise.reject(new Error(`Unexpected request: ${String(input)}`));
    });

    const { unmount } = render(
      <LocaleProvider>
        <AuthProvider>
          <FormPreservationHarness />
        </AuthProvider>
      </LocaleProvider>,
    );

    await screen.findByLabelText("Unsaved note");
    // Missing CSRF cookie -> still signs out cleanly without throwing
    fireEvent.click(screen.getByRole("button", { name: "Force logout" }));
    expect(await screen.findByText("Signed out")).toBeTruthy();
    unmount();

    // Present CSRF cookie + 403 response -> still signs out cleanly
    document.cookie = `tahseel_csrf_token=${csrfToken}; path=/`;
    render(
      <LocaleProvider>
        <AuthProvider>
          <FormPreservationHarness />
        </AuthProvider>
      </LocaleProvider>,
    );
    await screen.findByLabelText("Unsaved note");
    fireEvent.click(screen.getByRole("button", { name: "Force logout" }));
    expect(await screen.findByText("Signed out")).toBeTruthy();
  });

  it("deduplicates concurrent refreshSession calls", async () => {
    let resolveMe!: (response: Response) => void;
    let meCalls = 0;
    fetchMock.mockImplementation((input) => {
      if (String(input) === "/bff/auth/me") {
        meCalls += 1;
        if (meCalls === 1) {
          return Promise.resolve(jsonResponse({ user: authenticatedUser }, 200));
        }
        return new Promise((resolve) => {
          resolveMe = resolve;
        });
      }
      return Promise.reject(new Error(`Unexpected request: ${String(input)}`));
    });

    render(
      <LocaleProvider>
        <AuthProvider>
          <FormPreservationHarness />
        </AuthProvider>
      </LocaleProvider>,
    );

    await screen.findByLabelText("Unsaved note");
    const button = screen.getByRole("button", { name: "Revalidate preserve" });
    fireEvent.click(button);
    fireEvent.click(button);

    await waitFor(() => {
      expect(meCalls).toBe(2);
    });
    resolveMe(jsonResponse({ user: authenticatedUser }, 200));
    await waitFor(() => {
      expect(meCalls).toBe(2);
    });
  });

  it("syncs logout across tabs via storage event", async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ user: authenticatedUser }, 200),
    );

    render(
      <LocaleProvider>
        <AuthProvider>
          <FormPreservationHarness />
        </AuthProvider>
      </LocaleProvider>,
    );

    await screen.findByLabelText("Unsaved note");
    window.dispatchEvent(
      new StorageEvent("storage", {
        key: "tahseel_auth_sync",
        newValue: `logout:${Date.now()}`,
      }),
    );

    expect(await screen.findByText("Signed out")).toBeTruthy();
  });

  it.each([
    [
      409,
      "This email belongs to more than one company. Enter your Company / Tenant ID and try again.",
    ],
    [
      403,
      "Sign-in was blocked because the request origin is not permitted.",
    ],
    [
      503,
      "The authentication service is temporarily unavailable. Try again shortly.",
    ],
  ])("surfaces specific localized login error on HTTP %s", async (status, expected) => {
    fetchMock
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(jsonResponse({ detail: "Upstream error" }, status));

    render(
      <LocaleProvider>
        <AuthProvider>
          <Home />
        </AuthProvider>
      </LocaleProvider>,
    );

    await screen.findByRole("heading", { name: "Sign in to Tahseel" });
    fireEvent.change(screen.getByLabelText("Email address"), {
      target: { value: "multi@example.com" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "secret-pass" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect((await screen.findByRole("alert")).textContent).toBe(expected);
  });
});
