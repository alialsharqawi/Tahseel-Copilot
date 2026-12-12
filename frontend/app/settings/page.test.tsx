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
    timezone: "Africa/Cairo",
    grace_period_days: null,
    reminder_cap: null,
    tone_defaults_by_tier: { strategic: "formal", regular: "friendly" },
  },
  updated_by: ownerId,
  updated_by_name: "Tariq Mansour",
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
  window.location.hash = "";
  document.cookie = `tahseel_csrf_token=${csrfToken}; path=/`;
  fetchMock.mockReset();
  mockUsePathname.mockReturnValue("/settings");
  mockRouterReplace.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  window.location.hash = "";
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

    // Create a new user (form opens via "+ Add user" toggle)
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "+ Add user" }));
    fireEvent.change(screen.getByLabelText("Full name"), {
      target: { value: "Salma Adel" },
    });
    fireEvent.change(screen.getByLabelText("Email address"), {
      target: { value: "salma@example.test" },
    });
    const createPwInput = screen.getByLabelText("Password") as HTMLInputElement;
    expect(createPwInput.type).toBe("password");
    fireEvent.click(screen.getByRole("button", { name: "Show" }));
    expect(createPwInput.type).toBe("text");
    fireEvent.click(screen.getByRole("button", { name: "Hide" }));
    expect(createPwInput.type).toBe("password");
    fireEvent.change(createPwInput, {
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

  it("preserves and saves timezone, grace_period_days, urgency multipliers, updates live examples, and rejects blank insufficient history ratio", async () => {
    let savedBody: Record<string, unknown> | null = null;
    const responseWithGrace = {
      ...settingsResponse,
      settings: {
        ...settingsResponse.settings,
        grace_period_days: { strategic: 5, regular: 2 },
      },
    };
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: ownerUser }));
      }
      if (url === "/bff/settings" && (!init?.method || init.method === "GET")) {
        return Promise.resolve(jsonResponse(responseWithGrace));
      }
      if (url === "/bff/settings" && init?.method === "PUT") {
        savedBody = JSON.parse(String(init.body)) as Record<string, unknown>;
        return Promise.resolve(jsonResponse(responseWithGrace));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderPage();

    expect(await screen.findByLabelText("Promise grace days")).toBeTruthy();
    expect(
      screen.getByText(
        "System calculation numbers are configured here; policy exceptions and AI reference clauses live in Policies & rules.",
      ),
    ).toBeTruthy();
    expect(
      screen.queryByLabelText("Grace period days — Strategic (optional)"),
    ).toBeNull();
    expect(
      screen.getByText(/becomes 'broken' on day 12\./),
    ).toBeTruthy();

    const saveBtn = screen.getByRole("button", {
      name: "Save settings",
    }) as HTMLButtonElement;
    expect(saveBtn.disabled).toBe(true);

    // Add escalation chip with Arabic-Indic digits
    fireEvent.change(screen.getByPlaceholderText("Add day (e.g. 120)"), {
      target: { value: "١٢٠" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(
      (
        screen.getByLabelText(
          "Escalation trigger days (comma-separated, strictly increasing)",
        ) as HTMLInputElement
      ).value,
    ).toContain("120");

    // Uncheck "Unlimited (no cap)" to reveal reminder cap numeric inputs
    fireEvent.click(screen.getByLabelText("Unlimited (no cap)"));
    const capCountInput = document.getElementById(
      "reminder-cap-count",
    ) as HTMLInputElement;
    const capPeriodInput = document.getElementById(
      "reminder-cap-period",
    ) as HTMLInputElement;
    fireEvent.change(capCountInput, { target: { value: "2" } });
    fireEvent.change(capPeriodInput, { target: { value: "5" } });

    fireEvent.change(screen.getByLabelText("Promise grace days"), {
      target: { value: "5" },
    });
    expect(
      screen.getByText(/becomes 'broken' on day 15\./),
    ).toBeTruthy();
    expect(saveBtn.disabled).toBe(false);

    const tzSelect = screen.getByLabelText("Company timezone (IANA)") as HTMLSelectElement;
    expect(tzSelect.value).toBe("Africa/Cairo");

    // Blank insufficient history ratio must fail validation instead of coercing to 0
    const ratioInput = screen.getByLabelText("Insufficient history ratio (0 to 1)");
    fireEvent.change(ratioInput, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(
      await screen.findByText(
        "Check that all numeric caps, ratios, and grace periods are valid numbers in range.",
      ),
    ).toBeTruthy();
    expect(savedBody).toBeNull();

    // Restore valid ratio, change timezone & urgency multiplier, and save
    fireEvent.change(ratioInput, { target: { value: "0.4" } });
    fireEvent.change(tzSelect, { target: { value: "Asia/Riyadh" } });
    fireEvent.change(screen.getByLabelText("Broken promise multiplier"), {
      target: { value: "2.5" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));

    expect(
      await screen.findByText("Credit control settings saved."),
    ).toBeTruthy();
    expect(savedBody).toMatchObject({
      timezone: "Asia/Riyadh",
      promise_grace_days: 5,
      grace_period_days: { strategic: 5, regular: 2 },
      urgency: expect.objectContaining({
        broken_promise_multiplier: 2.5,
        follow_up_interval_days: 7,
      }),
    });
  });

  it("handles 404 defaults notice, rejects whitespace user edits, maps 400 errors, and refreshes session on self-edit", async () => {
    let authCalls = 0;
    let shouldFailNextPatch = true;
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        authCalls += 1;
        return Promise.resolve(jsonResponse({ user: ownerUser }));
      }
      if (url === "/bff/settings") {
        return Promise.resolve(
          jsonResponse({ detail: "Tenant settings not found." }, 404),
        );
      }
      if (url === "/bff/users" && (!init?.method || init.method === "GET")) {
        return Promise.resolve(jsonResponse([ownerUser]));
      }
      if (url === `/bff/users/${ownerId}` && init?.method === "PATCH") {
        if (shouldFailNextPatch) {
          shouldFailNextPatch = false;
          return Promise.resolve(
            jsonResponse({ detail: "Invalid user fields" }, 400),
          );
        }
        return Promise.resolve(
          jsonResponse({ ...ownerUser, name: "Tariq Updated" }, 200),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderPage();

    expect(
      await screen.findByText(
        "Default credit-control settings are shown below. Save to persist them for your company.",
      ),
    ).toBeTruthy();

    fireEvent.click(screen.getByRole("tab", { name: "Users & roles" }));
    expect(await screen.findByText("You")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const nameInput = screen.getAllByLabelText("Full name")[0];
    fireEvent.change(nameInput, { target: { value: "   " } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(
      await screen.findByText("Name and email cannot be blank."),
    ).toBeTruthy();

    // Trigger 400 from BFF -> mapped to settings.users.error.invalid
    fireEvent.change(nameInput, { target: { value: "Tariq Updated" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(
      await screen.findByText(
        "The user details could not be validated. Check the email and password and try again.",
      ),
    ).toBeTruthy();

    // Successful self-edit triggers refreshSession (/bff/auth/me)
    const callsBeforeSelfEdit = authCalls;
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(
      await screen.findByText(
        "Your account details were updated and session permissions refreshed.",
      ),
    ).toBeTruthy();
    expect(authCalls).toBeGreaterThan(callsBeforeSelfEdit);
  });

  it("supports #users hash, Cairo timezone suggestion, and unsaved tab-switch guard", async () => {
    window.location.hash = "#users";

    const utcSettingsResponse = {
      ...settingsResponse,
      settings: {
        ...settingsResponse.settings,
        timezone: "UTC",
      },
    };

    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/bff/auth/me")) {
        return jsonResponse({ user: ownerUser });
      }
      if (url === "/bff/settings") {
        return jsonResponse(utcSettingsResponse);
      }
      if (url === "/bff/users") {
        return jsonResponse([ownerUser]);
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });

    renderPage();

    // #users hash activates Users tab immediately
    expect(
      await screen.findByRole("button", { name: "+ Add user" }),
    ).toBeTruthy();

    // Switch to Credit tab (clean, so warning does not show)
    fireEvent.click(
      screen.getByRole("tab", { name: "Credit control settings" }),
    );
    expect(
      screen.queryByText(
        "You have unsaved credit-control changes. Switch tabs anyway?",
      ),
    ).toBeNull();

    // UTC triggers one-click Cairo suggestion
    const cairoBtn = await screen.findByRole("button", {
      name: "Use Cairo (UTC+2)",
    });
    fireEvent.click(cairoBtn);
    expect(
      (screen.getByLabelText("Company timezone (IANA)") as HTMLSelectElement)
        .value,
    ).toBe("Africa/Cairo");

    // Switching back to Users tab while dirty shows inline guard banner
    fireEvent.click(screen.getByRole("tab", { name: "Users & roles" }));
    expect(
      screen.getByText(
        "You have unsaved credit-control changes. Switch tabs anyway?",
      ),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Switch tab anyway" }));
    expect(
      await screen.findByRole("button", { name: "+ Add user" }),
    ).toBeTruthy();

    window.location.hash = "";
  });
});
