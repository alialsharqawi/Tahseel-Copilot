import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import Home from "./page";
import { AuthProvider } from "./components/auth-provider";
import { LocaleProvider } from "./i18n/locale-provider";

const user = {
  id: "user-123",
  tenant_id: "tenant-456",
  name: "Test User",
  email: "test@example.com",
  role: "OWNER",
  created_at: "2026-11-29T10:00:00Z",
};

const csrfToken = "a".repeat(64);
const fetchMock = vi.fn<typeof fetch>();

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderHome() {
  return render(
    <LocaleProvider>
      <AuthProvider>
        <Home />
      </AuthProvider>
    </LocaleProvider>,
  );
}

function mockUnauthenticatedSession() {
  fetchMock.mockImplementation((input) => {
    if (String(input) !== "/bff/auth/me") {
      return Promise.reject(new Error(`Unexpected request: ${String(input)}`));
    }

    return Promise.resolve(new Response(null, { status: 401 }));
  });
}

beforeEach(() => {
  window.localStorage.clear();
  document.cookie = "tahseel_csrf_token=; Max-Age=0; path=/";
  fetchMock.mockReset();
  fetchMock.mockResolvedValue(new Response(null, { status: 401 }));
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  document.cookie = "tahseel_csrf_token=; Max-Age=0; path=/";
  vi.unstubAllGlobals();
});

describe("Home authentication and localization", () => {
  it("shows a loading state while the session is being checked", async () => {
    let resolveSession!: (response: Response) => void;
    fetchMock.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveSession = resolve;
        }),
    );

    renderHome();

    expect(screen.getByRole("status").textContent).toBe("Checking your session...");
    resolveSession(new Response(null, { status: 401 }));
    expect(
      await screen.findByRole("heading", {
        name: /^Sign in to Tahseel$/,
      }),
    ).toBeTruthy();
  });

  it("renders English, switches to Arabic, and updates document direction", async () => {
    mockUnauthenticatedSession();
    renderHome();

    const main = screen.getByRole("main");
    expect(main.getAttribute("lang")).toBe("en");
    expect(main.getAttribute("dir")).toBe("ltr");
    expect(
      await screen.findByRole("heading", {
        name: /^Sign in to Tahseel$/,
      }),
    ).toBeTruthy();
    await waitFor(() => {
      expect(document.documentElement.lang).toBe("en");
      expect(document.documentElement.dir).toBe("ltr");
      expect(document.title).toBe("Tahseel | Credit Control Copilot");
    });

    fireEvent.click(screen.getByRole("button", { name: "Switch language to Arabic" }));

    expect(main.getAttribute("lang")).toBe("ar");
    expect(main.getAttribute("dir")).toBe("rtl");
    expect(
      screen.getByRole("heading", { name: "تسجيل الدخول إلى تحصيل" }),
    ).toBeTruthy();
    await waitFor(() => {
      expect(document.documentElement.lang).toBe("ar");
      expect(document.documentElement.dir).toBe("rtl");
      expect(document.title).toBe("تحصيل | مساعد إدارة الائتمان");
    });

    fireEvent.click(
      screen.getByRole("button", { name: "تغيير اللغة إلى الإنجليزية" }),
    );

    expect(main.getAttribute("lang")).toBe("en");
    expect(main.getAttribute("dir")).toBe("ltr");
    expect(
      screen.getByRole("heading", { name: "Sign in to Tahseel" }),
    ).toBeTruthy();
    await waitFor(() => {
      expect(document.documentElement.lang).toBe("en");
      expect(document.documentElement.dir).toBe("ltr");
      expect(document.title).toBe("Tahseel | Credit Control Copilot");
      expect(window.localStorage.getItem("tahseel-locale")).toBe("en");
    });
  });

  it("uses the bilingual sign-in composition without changing the form controls", async () => {
    mockUnauthenticatedSession();
    renderHome();

    await screen.findByRole("heading", { name: "Sign in to Tahseel" });

    const panel = screen.getByRole("heading", { name: "Sign in to Tahseel" })
      .closest("section");
    expect(panel?.classList.contains("auth-login-panel")).toBe(true);
    expect(panel?.querySelector(".auth-intro")).toBeTruthy();
    expect(panel?.querySelector(".auth-form-panel form")).toBeTruthy();
    expect(screen.getByLabelText("Email address")).toBeTruthy();
    expect(screen.getByLabelText("Password")).toBeTruthy();
    expect(screen.getByLabelText("Tenant ID (if needed)")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Switch language to Arabic" }));

    expect(panel?.classList.contains("auth-login-panel")).toBe(true);
    expect(screen.getByRole("main").getAttribute("dir")).toBe("rtl");
    expect(
      screen.getByRole("heading", { name: "تسجيل الدخول إلى تحصيل" }),
    ).toBeTruthy();
    expect(screen.getByLabelText("البريد الإلكتروني")).toBeTruthy();
  });

  it("restores and persists the saved language preference", async () => {
    mockUnauthenticatedSession();
    window.localStorage.setItem("tahseel-locale", "ar");
    const { unmount } = renderHome();

    expect(
      await screen.findByRole("heading", { name: "تسجيل الدخول إلى تحصيل" }),
    ).toBeTruthy();
    await waitFor(() => {
      expect(document.documentElement.lang).toBe("ar");
      expect(document.documentElement.dir).toBe("rtl");
      expect(document.title).toBe("تحصيل | مساعد إدارة الائتمان");
    });

    unmount();
    window.localStorage.clear();
    renderHome();
    fireEvent.click(screen.getByRole("button", { name: "Switch language to Arabic" }));

    await waitFor(() => {
      expect(window.localStorage.getItem("tahseel-locale")).toBe("ar");
    });
  });

  it("uses English when the stored locale is unsupported", async () => {
    mockUnauthenticatedSession();
    window.localStorage.setItem("tahseel-locale", "fr");
    renderHome();

    expect(
      await screen.findByRole("heading", { name: "Sign in to Tahseel" }),
    ).toBeTruthy();
    await waitFor(() => {
      expect(document.documentElement.lang).toBe("en");
      expect(document.documentElement.dir).toBe("ltr");
      expect(document.title).toBe("Tahseel | Credit Control Copilot");
    });
  });

  it("offers a retry when session verification fails", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: "Unavailable" }, 503))
      .mockResolvedValueOnce(new Response(null, { status: 401 }));

    renderHome();

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(
      "Unable to verify your session. Please try again.",
    );
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(screen.getByRole("status").textContent).toBe("Checking your session...");
    expect(
      await screen.findByRole("heading", { name: "Sign in to Tahseel" }),
    ).toBeTruthy();
  });

  it("shows the profile, role-based navigation, and allows logout", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ user }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));

    renderHome();

    expect(
      await screen.findByRole("heading", { name: "Welcome back" }),
    ).toBeTruthy();
    expect(screen.getByText("Test User")).toBeTruthy();
    expect(screen.getByText("test@example.com")).toBeTruthy();
    expect(screen.getByText("Owner")).toBeTruthy();
    expect(
      screen.getByRole("navigation", { name: "Primary navigation" }),
    ).toBeTruthy();
    expect(screen.getByRole("link", { name: "Audit log" })).toBeTruthy();

    document.cookie = `tahseel_csrf_token=${csrfToken}; path=/`;
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));

    expect(
      await screen.findByRole("heading", { name: "Sign in to Tahseel" }),
    ).toBeTruthy();
    expect(fetchMock.mock.calls[1][0]).toBe("/bff/auth/logout");
    expect(fetchMock.mock.calls[1][1]?.method).toBe("POST");
    expect(fetchMock.mock.calls[1][1]?.headers).toEqual({
      "X-CSRF-Token": csrfToken,
    });
  });

  it("displays login failures accessibly and permits another attempt", async () => {
    fetchMock
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(jsonResponse({ detail: "Invalid credentials" }, 401))
      .mockResolvedValueOnce(
        jsonResponse({ user, csrfToken }, 200),
      );
    document.cookie = `tahseel_csrf_token=${csrfToken}; path=/`;

    renderHome();
    await screen.findByRole("heading", { name: "Sign in to Tahseel" });

    fireEvent.change(screen.getByLabelText("Email address"), {
      target: { value: "test@example.com" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "correct-horse-battery-staple" },
    });
    fireEvent.change(screen.getByLabelText("Tenant ID (if needed)"), {
      target: { value: " tenant-456 " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toEqual({
      email: "test@example.com",
      password: "correct-horse-battery-staple",
      tenant_id: "tenant-456",
    });

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(
      "Sign-in failed. Check your details and try again.",
    );

    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(
      await screen.findByRole("heading", { name: "Welcome back" }),
    ).toBeTruthy();
  });

  it("displays logout failures accessibly and keeps the session active", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ user }))
      .mockResolvedValueOnce(jsonResponse({ detail: "Unavailable" }, 503));

    renderHome();
    await screen.findByRole("heading", { name: "Welcome back" });
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("Unable to sign out. Please try again.");
    expect(screen.getByText("Test User")).toBeTruthy();
  });
});
