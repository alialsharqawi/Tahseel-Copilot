import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import PoliciesPage from "./page";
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

const docId = "11111111-1111-4111-8111-111111111111";
const ruleId = "22222222-2222-4222-8222-222222222222";
const csrfToken = "b".repeat(64);
const fetchMock = vi.fn<typeof fetch>();

const managerUser = {
  id: "user-123",
  tenant_id: "tenant-456",
  name: "Nadia Hassan",
  email: "manager@example.test",
  role: "FINANCE_MANAGER",
  created_at: "2026-11-29T10:00:00Z",
};

const uploadedDoc = {
  id: docId,
  tenant_id: "tenant-456",
  name: "collection-policy.md",
  type: "collection_policy",
  effective_date: "2026-12-01",
  chunk_count: 5,
  created_at: "2026-12-01T10:00:00Z",
};

const draftRule = {
  id: ruleId,
  tenant_id: "tenant-456",
  name: "Escalate 60+ days",
  rule_type: "escalation",
  condition: { days_overdue_gte: 60 },
  outcome: { action: "ESCALATE_TO_MANAGER" },
  source_document_id: docId,
  source_section: "§3.2 Escalation",
  confirmed_by: null,
  confirmed_at: null,
  active: false,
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
        <PoliciesPage />
      </AuthProvider>
    </LocaleProvider>,
  );
}

beforeEach(() => {
  window.localStorage.clear();
  document.cookie = `tahseel_csrf_token=${csrfToken}; path=/`;
  fetchMock.mockReset();
  mockUsePathname.mockReturnValue("/policies");
  mockRouterReplace.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  document.cookie = "tahseel_csrf_token=; Max-Age=0; path=/";
  vi.unstubAllGlobals();
});

describe("PoliciesPage", () => {
  it("blocks Collectors without fetching documents or policy rules", async () => {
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
        "Only an Owner or Finance Manager can view or manage policy documents and rules.",
      ),
    ).toBeTruthy();
    expect(
      fetchMock.mock.calls.some(([url]) => String(url) === "/bff/documents"),
    ).toBe(false);
  });

  it("uploads a policy document, creates a draft rule, and confirms it to activate", async () => {
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: managerUser }));
      }
      if (url === "/bff/documents" && (!init?.method || init.method === "GET")) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === "/bff/documents" && init?.method === "POST") {
        return Promise.resolve(jsonResponse(uploadedDoc, 201));
      }
      if (
        url === "/bff/policy-rules" &&
        (!init?.method || init.method === "GET")
      ) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === "/bff/policy-rules" && init?.method === "POST") {
        return Promise.resolve(jsonResponse(draftRule, 201));
      }
      if (
        url === `/bff/policy-rules/${ruleId}/confirm` &&
        init?.method === "POST"
      ) {
        return Promise.resolve(
          jsonResponse({
            ...draftRule,
            active: true,
            confirmed_by: managerUser.id,
            confirmed_at: "2026-12-01T11:00:00Z",
          }),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderPage();

    const fileInput = await screen.findByLabelText("Policy file");
    fireEvent.change(fileInput, {
      target: {
        files: [
          new File(["# Policy\nEscalate at 60 days"], "collection-policy.md", {
            type: "text/markdown",
          }),
        ],
      },
    });
    fireEvent.click(screen.getByRole("button", { name: "Upload and index" }));

    expect(
      await screen.findByText(
        'Uploaded "collection-policy.md" and indexed 5 chunks.',
      ),
    ).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Rule name"), {
      target: { value: "Escalate 60+ days" },
    });
    fireEvent.change(screen.getByLabelText("Source section"), {
      target: { value: "§3.2 Escalation" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create draft rule" }));

    expect(
      await screen.findByText(
        "Draft policy rule created. Confirm it to activate.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("Draft (unconfirmed)")).toBeTruthy();
    const sectionRef = screen.getByText("§3.2 Escalation");
    expect(sectionRef.tagName.toLowerCase()).toBe("bdi");
    expect(sectionRef.getAttribute("dir")).toBe("ltr");

    fireEvent.click(screen.getByRole("button", { name: "Confirm & activate" }));
    expect(
      await screen.findByText("Policy rule confirmed and activated."),
    ).toBeTruthy();
    await waitFor(() => {
      expect(screen.getByText("Active")).toBeTruthy();
    });
  });
});
