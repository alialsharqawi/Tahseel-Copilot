import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import AuditLogPage from "./page";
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

const fetchMock = vi.fn<typeof fetch>();

const managerUser = {
  id: "user-123",
  tenant_id: "tenant-456",
  name: "Nadia Hassan",
  email: "manager@example.test",
  role: "OWNER",
  created_at: "2026-11-29T10:00:00Z",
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
        <AuditLogPage />
      </AuthProvider>
    </LocaleProvider>,
  );
}

beforeEach(() => {
  window.localStorage.clear();
  fetchMock.mockReset();
  mockUsePathname.mockReturnValue("/audit");
  mockRouterReplace.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.unstubAllGlobals();
});

describe("AuditLogPage", () => {
  it("blocks Collectors without calling /bff/audit-logs", async () => {
    fetchMock.mockImplementation((input) => {
      if (String(input) === "/bff/auth/me") {
        return Promise.resolve(
          jsonResponse({ user: { ...managerUser, role: "COLLECTOR" } }),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${String(input)}`));
    });

    renderPage();

    expect(
      await screen.findByText(
        "Only an Owner or Finance Manager can view the audit log.",
      ),
    ).toBeTruthy();
    expect(
      fetchMock.mock.calls.some(([url]) =>
        String(url).startsWith("/bff/audit-logs"),
      ),
    ).toBe(false);
  });

  it("renders a clean localized notice when the backend read endpoint is pending (T-050)", async () => {
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: managerUser }));
      }
      if (url.startsWith("/bff/audit-logs")) {
        return Promise.resolve(
          jsonResponse({ availability: "pending_backend", items: [] }),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderPage();

    expect(
      await screen.findByText("Audit log read endpoint pending connection"),
    ).toBeTruthy();
  });

  it("renders audit entries and applies filters cleanly", async () => {
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: managerUser }));
      }
      if (url.startsWith("/bff/audit-logs")) {
        return Promise.resolve(
          jsonResponse({
            availability: "available",
            items: [
              {
                id: "audit-1",
                created_at: "2026-12-01T14:30:00Z",
                user_name: "Nadia Hassan",
                action: "invoice.dispute_clear",
                entity_type: "invoice",
                entity_id: "inv-99",
                before: { status: "disputed" },
                after: { status: "open" },
              },
            ],
          }),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderPage();

    expect(await screen.findByText("invoice.dispute_clear")).toBeTruthy();
    const auditTable = screen.getByRole("table", { name: "Audit log entries" });
    expect(within(auditTable).getByText("Nadia Hassan")).toBeTruthy();
    expect(within(auditTable).getByText("inv-99")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Action"), {
      target: { value: "invoice.dispute_clear" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/bff/audit-logs?action=invoice.dispute_clear&limit=50",
        expect.objectContaining({ method: "GET" }),
      );
    });
  });

  it("distinguishes sign-in sessions, flags AI agent actions, hides sign-ins on toggle, and renders expandable JSON diff + CSV export", async () => {
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: managerUser }));
      }
      if (url.startsWith("/bff/audit-logs")) {
        return Promise.resolve(
          jsonResponse({
            availability: "available",
            items: [
              {
                id: "audit-login",
                created_at: "2026-12-12T17:26:04Z",
                user_name: "Nadia Hassan",
                action: "auth.login",
                entity_type: "user",
                entity_id: "56aa6ed2-4341-58d6-873d-81162333731a",
                before: null,
                after: { role: "OWNER" },
              },
              {
                id: "audit-ai",
                created_at: "2026-12-12T16:17:00Z",
                user_name: "Collector One",
                action: "agent.post_check.repair",
                entity_type: "agent_run",
                entity_id: "67415386-8dbe-4ccc-a35f-f1a492acf872",
                before: null,
                after: { violation_count: 0, repair_attempted: true },
              },
              {
                id: "audit-rule",
                created_at: "2026-12-12T17:09:10Z",
                user_name: "Nadia Hassan",
                action: "policy_rule.confirm",
                entity_type: "policy_rule",
                entity_id: "20f32ae1-ac3b-5231-8a91-bb9b517f35c7",
                before: { active: false },
                after: { active: true },
              },
            ],
          }),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderPage();

    // Wait for entries to load
    expect(await screen.findByText("Policy rule confirmed")).toBeTruthy();

    // auth.login shows session notice instead of "After:" mutation
    expect(screen.getByText("Successful sign-in · Role: OWNER")).toBeTruthy();

    // AI agent action displays AI Agent badge on behalf of Collector One
    const auditTable = screen.getByRole("table", { name: "Audit log entries" });
    expect(within(auditTable).getByText(/AI Agent ✦/)).toBeTruthy();
    expect(within(auditTable).getByText("Collector One")).toBeTruthy();

    // Expandable Full JSON diff renders JSON details
    const jsonSummaries = screen.getAllByText("Full JSON diff");
    expect(jsonSummaries.length).toBe(3);

    // Clicking "Hide sign-ins" removes the auth.login row immediately without re-fetching
    fireEvent.click(screen.getByRole("button", { name: "Hide sign-ins" }));
    expect(screen.queryByText("Successful sign-in · Role: OWNER")).toBeNull();
    expect(screen.getByText("2 of 3 loaded events")).toBeTruthy();

    // Export CSV button works cleanly without throwing
    fireEvent.click(screen.getByRole("button", { name: "Export CSV" }));
  });
});
