import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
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
    expect(screen.getByText("Nadia Hassan")).toBeTruthy();
    expect(screen.getByText("inv-99")).toBeTruthy();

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
});
