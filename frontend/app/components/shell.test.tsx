import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Shell } from "./shell";
import { AuthProvider } from "./auth-provider";
import { LocaleProvider } from "../i18n/locale-provider";
import type { TranslationKey } from "../i18n/dictionaries";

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
  name: "Test User",
  email: "test@example.com",
  role: "OWNER",
  created_at: "2026-11-29T10:00:00Z",
};
const csrfToken = "b".repeat(64);
const fetchMock = vi.fn<typeof fetch>();
let logoutStatus = 204;

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockImplementation((input) => {
    if (String(input) === "/bff/auth/me") {
      return Promise.resolve(jsonResponse({ user: authenticatedUser }));
    }
    if (String(input) === "/bff/auth/logout") {
      return Promise.resolve(new Response(null, { status: logoutStatus }));
    }
    return Promise.reject(new Error(`Unexpected request: ${String(input)}`));
  });
  logoutStatus = 204;
  mockRouterReplace.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  document.cookie = "tahseel_csrf_token=; Max-Age=0; path=/";
  mockUsePathname.mockReset();
  vi.unstubAllGlobals();
});

function renderShell(
  role: "owner" | "collector",
  title: TranslationKey = "dashboard.title",
) {
  return render(
    <LocaleProvider>
      <AuthProvider>
        <Shell role={role} title={title}>
          <p>Page content</p>
        </Shell>
      </AuthProvider>
    </LocaleProvider>,
  );
}

describe("Shell navigation", () => {
  it("marks the current manager route in the single primary nav", () => {
    mockUsePathname.mockReturnValue("/dashboard");
    renderShell("owner");

    const navigation = screen.getByRole("navigation", {
      name: "Primary navigation",
    });
    expect(screen.getAllByRole("navigation")).toHaveLength(1);
    expect(
      within(navigation)
        .getByRole("link", { name: "Executive dashboard" })
        .getAttribute("aria-current"),
    ).toBe("page");
    expect(
      within(navigation)
      .getByRole("link", { name: "Settings" })
        .hasAttribute("aria-current"),
    ).toBe(false);
  });

  it("marks the active collector link in Arabic and sets shell direction", () => {
    window.localStorage.setItem("tahseel-locale", "ar");
    mockUsePathname.mockReturnValue("/customers/customer-123");
    renderShell("collector");

    const navigation = screen.getByRole("navigation", {
      name: "التنقل الرئيسي",
    });
    expect(
      within(navigation).getByRole("link", { name: "العملاء" }).getAttribute(
        "aria-current",
      ),
    ).toBe("page");
    expect(navigation.querySelector('[aria-current="page"]')?.textContent).toBe(
      "العملاء",
    );
    expect(screen.getByRole("complementary").closest(".app-shell")?.getAttribute("dir")).toBe(
      "rtl",
    );
    expect(within(navigation).getAllByRole("link")).toHaveLength(3);
  });

  it("signs out from the shared shell and returns to sign in", async () => {
    mockUsePathname.mockReturnValue("/dashboard");
    document.cookie = `tahseel_csrf_token=${csrfToken}; path=/`;
    renderShell("owner");

    fireEvent.click(await screen.findByRole("button", { name: "Sign out" }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/bff/auth/logout",
        expect.objectContaining({
          method: "POST",
          headers: { "X-CSRF-Token": csrfToken },
        }),
      );
      expect(mockRouterReplace).toHaveBeenCalledWith("/");
    });
  });

  it("shows a sign-out error without navigating away", async () => {
    logoutStatus = 503;
    mockUsePathname.mockReturnValue("/dashboard");
    document.cookie = `tahseel_csrf_token=${csrfToken}; path=/`;
    renderShell("owner");

    fireEvent.click(await screen.findByRole("button", { name: "Sign out" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(
      "Unable to sign out. Please try again.",
    );
    expect(mockRouterReplace).not.toHaveBeenCalled();
  });

  it("renders a skip link, mobile menu toggle, and subtle ghost controls in the topbar", () => {
    mockUsePathname.mockReturnValue("/dashboard");
    renderShell("owner");

    const skipLink = screen.getByRole("link", { name: "Skip to main content" });
    expect(skipLink.getAttribute("href")).toBe("#main-content");
    expect(screen.getByRole("main").getAttribute("id")).toBe("main-content");

    const menuButton = screen.getByRole("button", {
      name: "Open navigation menu",
    });
    expect(menuButton.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(menuButton);
    expect(
      screen
        .getByRole("button", { name: "Close navigation menu" })
        .getAttribute("aria-expanded"),
    ).toBe("true");

    expect(
      screen
        .getByRole("button", { name: "Sign out" })
        .classList.contains("btn-ghost"),
    ).toBe(true);
    expect(
      screen
        .getByRole("button", { name: "Switch language to Arabic" })
        .classList.contains("btn-ghost"),
    ).toBe(true);
  });
});
