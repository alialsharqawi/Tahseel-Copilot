import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import SettingsPage from "./page";
import { AuthProvider } from "../components/auth-provider";
import { LocaleProvider } from "../i18n/locale-provider";

const { mockUsePathname, mockRouterReplace } = vi.hoisted(() => ({
  mockUsePathname: vi.fn(),
  mockRouterReplace: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: mockUsePathname,
  useRouter: () => ({ replace: mockRouterReplace }),
}));

const ownerId = "11111111-1111-4111-8111-111111111111";
const collectorId = "22222222-2222-4222-8222-222222222222";
const csrfToken = "c".repeat(64);
const fetchMock = vi.fn<typeof fetch>();

const ownerUser = {
  id: ownerId,
  tenant_id: "tenant-456",
  name: "Tariq Mansour",
  email: "owner@example.test",
  role: "OWNER",
  created_at: "2026-11-29T10:00:00Z",
};

const settingsResponse = {
  tenant_id: "tenant-456",
  settings: {
    risk_weights: {
      days_overdue: 30,
      historical_payment_delay: 25,
      broken_promises: 25,
      recent_payment_behavior: 20,
    },
    risk_caps: {
      days_overdue: 60,
      historical_payment_delay: 45,
      broken_promises: 3,
      recent_payment_behavior: 30,
    },
    min_history_invoices: 3,
    insufficient_history_ratio: 0.4,
    urgency: {
      broken_promise_multiplier: 2.0,
      broken_promise_window_days: 7,
      escalation_crossing_multiplier: 2.0,
      escalation_crossing_window_days: 7,
      upcoming_promise_multiplier: 1.5,
      upcoming_promise_window_days: 3,
      no_contact_multiplier: 1.5,
      follow_up_interval_days: 7,
      default_multiplier: 1.0,
    },
    escalation_trigger_days: [30, 60, 90],
    promise_grace_days: 2,
    grace_period_days: null,
    reminder_cap: null,
    tone_defaults_by_tier: { strategic: "formal", regular: "friendly" },
  },
  updated_by: ownerId,
  updated_at: "2026-12-01T10:00:00Z",
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPage() {
  return render(
    <LocaleProvider>
      <AuthProvider>
        <SettingsPage />
      </AuthProvider>
    </LocaleProvider>,
  );
}

beforeEach(() => {
  window.localStorage.clear();
  document.cookie = `tahseel_csrf_token=${csrfToken}; path=/`;
  fetchMock.mockReset();
  mockUsePathname.mockReturnValue("/settings");
  mockRouterReplace.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  document.cookie = "tahseel_csrf_token=; Max-Age=0; path=/";
  vi.unstubAllGlobals();
});

describe("SettingsPage", () => {
  it("hides Users & roles tab for Finance Manager and never calls /bff/users", async () => {
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(
          jsonResponse({ user: { ...ownerUser, role: "FINANCE_MANAGER" } }),
        );
      }
      if (url === "/bff/settings") {
        return Promise.resolve(jsonResponse(settingsResponse));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderPage();

    expect(await screen.findByLabelText("Days overdue")).toBeTruthy();
    expect(screen.queryByRole("tab", { name: "Users & roles" })).toBeNull();
    expect(
      fetchMock.mock.calls.some(([url]) => String(url) === "/bff/users"),
    ).toBe(false);
  });

  it("validates risk weights sum === 100 and saves valid settings", async () => {
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: ownerUser }));
      }
      if (url === "/bff/settings" && (!init?.method || init.method === "GET")) {
        return Promise.resolve(jsonResponse(settingsResponse));
      }
      if (url === "/bff/settings" && init?.method === "PUT") {
        return Promise.resolve(jsonResponse(settingsResponse));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderPage();

    const daysInput = await screen.findByLabelText("Days overdue");
    fireEvent.change(daysInput, { target: { value: "50" } });
    expect(screen.getByText("Must equal 100")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Save settings" }).hasAttribute(
        "disabled",
      ),
    ).toBe(true);

    fireEvent.change(daysInput, { target: { value: "35" } });
    fireEvent.change(screen.getByLabelText("Historical payment delay"), {
      target: { value: "20" },
    });
    expect(screen.getByText("Valid (100)")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(
      await screen.findByText("Credit control settings saved."),
    ).toBeTruthy();
  });

  it("lets Owner manage users, handles 409 last-owner guard, and omits fake deactivate buttons", async () => {
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: ownerUser }));
      }
      if (url === "/bff/settings") {
        return Promise.resolve(jsonResponse(settingsResponse));
      }
      if (url === "/bff/users" && (!init?.method || init.method === "GET")) {
        return Promise.resolve(jsonResponse([ownerUser]));
      }
      if (url === "/bff/users" && init?.method === "POST") {
        return Promise.resolve(
          jsonResponse(
            {
              id: collectorId,
              tenant_id: "tenant-456",
              name: "Salma Adel",
              email: "salma@example.test",
              role: "COLLECTOR",
              created_at: "2026-12-01T12:00:00Z",
            },
            201,
          ),
        );
      }
      if (url === `/bff/users/${ownerId}` && init?.method === "PATCH") {
        return Promise.resolve(
          jsonResponse(
            { detail: "Cannot demote the last Owner in the tenant." },
            409,
          ),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderPage();

    const usersTab = await screen.findByRole("tab", { name: "Users & roles" });
    fireEvent.click(usersTab);

    expect(await screen.findByText("owner@example.test")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /deactivate|delete/i })).toBeNull();

    // Attempt to demote the last Owner -> 409 localized message
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const editRoleSelect = screen.getAllByLabelText("Role")[0];
    fireEvent.change(editRoleSelect, { target: { value: "COLLECTOR" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    expect(
      await screen.findByText(
        "Cannot change role: at least one Owner must remain in the company.",
      ),
    ).toBeTruthy();

    // Create a new user
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.change(screen.getByLabelText("Full name"), {
      target: { value: "Salma Adel" },
    });
    fireEvent.change(screen.getByLabelText("Email address"), {
      target: { value: "salma@example.test" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "StrongPass123" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create user" }));

    expect(await screen.findByText("User created.")).toBeTruthy();
    await waitFor(() => {
      expect(screen.getByText("salma@example.test")).toBeTruthy();
    });
  });

  it("blocks Collectors from accessing Settings", async () => {
    fetchMock.mockImplementation((input) => {
      if (String(input) === "/bff/auth/me") {
        return Promise.resolve(
          jsonResponse({ user: { ...ownerUser, role: "COLLECTOR" } }),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${String(input)}`));
    });

    renderPage();

    expect(
      await screen.findByText(
        "Only an Owner or Finance Manager can view or edit credit control settings.",
      ),
    ).toBeTruthy();
  });
});
