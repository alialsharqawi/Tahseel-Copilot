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
const { mockRouterReplace } = vi.hoisted(() => ({
  mockRouterReplace: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mockRouterReplace }),
}));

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
  mockRouterReplace.mockReset();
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

  it.each([
    { authenticatedUser: user, route: "/dashboard" },
    { authenticatedUser: { ...user, role: "COLLECTOR" }, route: "/queue" },
  ])("sends an authenticated user to $route", async ({ authenticatedUser, route }) => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ user: authenticatedUser }));

    renderHome();

    expect(await screen.findByText("Opening your workspace...")).toBeTruthy();
    await waitFor(() => {
      expect(mockRouterReplace).toHaveBeenCalledWith(route);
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
    expect(await screen.findByText("Opening your workspace...")).toBeTruthy();
    await waitFor(() => {
      expect(mockRouterReplace).toHaveBeenCalledWith("/dashboard");
    });
  });

  it("toggles password visibility in both English and Arabic", async () => {
    mockUnauthenticatedSession();
    renderHome();

    const passwordInput = (await screen.findByLabelText("Password")) as HTMLInputElement;
    expect(passwordInput.type).toBe("password");

    const showButton = screen.getByRole("button", { name: "Show password" });
    expect(showButton.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(showButton);

    expect(passwordInput.type).toBe("text");
    const hideButton = screen.getByRole("button", { name: "Hide password" });
    expect(hideButton.getAttribute("aria-pressed")).toBe("true");

    fireEvent.click(screen.getByRole("button", { name: "Switch language to Arabic" }));
    const arabicHideButton = screen.getByRole("button", { name: "إخفاء كلمة المرور" });
    expect(arabicHideButton.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(arabicHideButton);

    expect(
      (screen.getByLabelText("كلمة المرور") as HTMLInputElement).type,
    ).toBe("password");
    expect(
      screen.getByRole("button", { name: "إظهار كلمة المرور" }).getAttribute("aria-pressed"),
    ).toBe("false");
  });
});
