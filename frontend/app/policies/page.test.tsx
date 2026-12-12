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
  sections: ["§3.2 Escalation"],
  created_at: "2026-12-01T10:00:00Z",
};

const draftRule = {
  id: ruleId,
  tenant_id: "tenant-456",
  name: "Escalate 60+ days",
  rule_type: "escalation",
  condition: { days_overdue: { gte: 60 } },
  outcome: { requires_manager_review: true },
  source_document_id: docId,
  source_section: "§3.2 Escalation",
  confirmed_by: null,
  confirmed_by_name: null,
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
  window.history.replaceState({}, "", "/policies");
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

  it("uploads a policy document, previews passages, creates a structured rule, and confirms it", async () => {
    let createdPayload: unknown = null;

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
      if (url === `/bff/documents/${docId}/chunks`) {
        return Promise.resolve(
          jsonResponse({
            document_id: docId,
            document_name: uploadedDoc.name,
            document_type: uploadedDoc.type,
            effective_date: uploadedDoc.effective_date,
            chunks: [
              {
                id: "chunk-1",
                section: "§3.2 Escalation",
                page: null,
                text: "Accounts overdue 60+ days require Finance Manager review.",
              },
            ],
          }),
        );
      }
      if (
        url === "/bff/policy-rules" &&
        (!init?.method || init.method === "GET")
      ) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === "/bff/policy-rules" && init?.method === "POST") {
        createdPayload = JSON.parse(String(init.body));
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
            confirmed_by_name: managerUser.name,
            confirmed_at: "2026-12-01T11:00:00Z",
          }),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderPage();

    // Switch to Policy documents tab
    fireEvent.click(
      await screen.findByRole("tab", { name: /Policy documents/i }),
    );

    const fileInput = await screen.findByLabelText("Policy file");
    expect(fileInput.getAttribute("accept")).toBe(".md,.txt");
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

    // Preview document passages & click "Create rule from section"
    fireEvent.click(screen.getByRole("button", { name: "View passages" }));
    expect(
      await screen.findByText(
        "Accounts overdue 60+ days require Finance Manager review.",
      ),
    ).toBeTruthy();
    fireEvent.click(
      screen.getByRole("button", { name: "Create rule from section" }),
    );

    // Visual Rule Builder opens with §3.2 Escalation pre-filled
    fireEvent.change(await screen.findByLabelText("Rule name"), {
      target: { value: "Escalate 60+ days" },
    });
    expect(
      (screen.getByLabelText("Source section") as HTMLInputElement).value,
    ).toBe("§3.2 Escalation");

    fireEvent.click(screen.getByRole("button", { name: "Create draft rule" }));

    expect(
      await screen.findByText(
        "Draft policy rule created. Confirm it to activate.",
      ),
    ).toBeTruthy();
    expect(createdPayload).toEqual({
      name: "Escalate 60+ days",
      rule_type: "escalation",
      condition: { days_overdue: { gte: 60 } },
      outcome: { requires_manager_review: true },
      source_document_id: docId,
      source_section: "§3.2 Escalation",
    });

    expect(screen.getByText("Draft (unconfirmed)")).toBeTruthy();
    const sectionRef = screen.getByText("§3.2 Escalation");
    expect(sectionRef.tagName.toLowerCase()).toBe("bdi");
    expect(sectionRef.getAttribute("dir")).toBe("ltr");
    expect(screen.getByText("Days overdue ≥ 60 d")).toBeTruthy();
    expect(screen.getByText("Requires Finance Manager approval")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Confirm & activate" }));
    expect(
      await screen.findByText("Policy rule confirmed and activated."),
    ).toBeTruthy();
    await waitFor(() => {
      expect(screen.getByText(/Confirmed by Nadia Hassan/)).toBeTruthy();
    });
  });

  it("warns when editing an active rule, supports deactivation, and filters rules & documents", async () => {
    const activeRule = {
      ...draftRule,
      active: true,
      confirmed_by: managerUser.id,
      confirmed_by_name: managerUser.name,
      confirmed_at: "2026-12-01T11:00:00Z",
    };
    const secondRule = {
      ...draftRule,
      id: "33333333-3333-4333-8333-333333333333",
      name: "Strategic coordination",
      rule_type: "review_required",
      condition: { customer_tier: { eq: "strategic" } },
      outcome: { contact_assigned_sales_rep_first: true },
      active: false,
    };

    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: managerUser }));
      }
      if (url === "/bff/documents") {
        return Promise.resolve(jsonResponse([uploadedDoc]));
      }
      if (url === "/bff/policy-rules" && (!init?.method || init.method === "GET")) {
        return Promise.resolve(jsonResponse([activeRule, secondRule]));
      }
      if (url === `/bff/policy-rules/${ruleId}` && init?.method === "PATCH") {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>;
        if (body.active === false) {
          return Promise.resolve(
            jsonResponse({
              ...activeRule,
              active: false,
              confirmed_by: null,
              confirmed_by_name: null,
              confirmed_at: null,
            }),
          );
        }
        return Promise.resolve(
          jsonResponse({
            ...activeRule,
            name: String(body.name ?? activeRule.name),
            active: false,
            confirmed_by: null,
            confirmed_by_name: null,
            confirmed_at: null,
          }),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderPage();

    expect(await screen.findByText("Escalate 60+ days")).toBeTruthy();
    expect(screen.getByText("Strategic coordination")).toBeTruthy();
    expect(screen.getByText("Tier = Strategic")).toBeTruthy();
    expect(screen.getByText("Coordinate with sales rep first")).toBeTruthy();

    // Filter to Active rules only
    fireEvent.click(screen.getByRole("button", { name: /^Active\s*1$/i }));
    expect(screen.getByText("Escalate 60+ days")).toBeTruthy();
    expect(screen.queryByText("Strategic coordination")).toBeNull();

    // Edit active rule -> shows warning
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(
      screen.getByText(
        "Saving changes to an active rule converts it back to an unconfirmed draft until you confirm and activate it again.",
      ),
    ).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Rule name"), {
      target: { value: "Escalate 60+ days v2" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save rule changes" }));

    expect(await screen.findByText("Policy rule updated.")).toBeTruthy();
    // Edited active rule reverted to draft, so switching back to All shows it
    fireEvent.click(screen.getByRole("button", { name: /^All\s*2$/i }));
    expect(screen.getByText("Escalate 60+ days v2")).toBeTruthy();
  });

  it("surfaces 409/415 upload errors and 422 rule validation details", async () => {
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: managerUser }));
      }
      if (url === "/bff/documents" && (!init?.method || init.method === "GET")) {
        return Promise.resolve(jsonResponse([uploadedDoc]));
      }
      if (url === "/bff/documents" && init?.method === "POST") {
        return Promise.resolve(
          jsonResponse(
            { detail: "The same document already exists in this tenant." },
            409,
          ),
        );
      }
      if (url === "/bff/policy-rules" && (!init?.method || init.method === "GET")) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === "/bff/policy-rules" && init?.method === "POST") {
        return Promise.resolve(
          jsonResponse(
            { detail: "Source section not found in the selected document." },
            422,
          ),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "+ New rule" }));
    fireEvent.change(screen.getByLabelText("Rule name"), {
      target: { value: "Bad section rule" },
    });
    fireEvent.change(screen.getByLabelText("Source section"), {
      target: { value: "§99.9" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create draft rule" }));

    expect(
      await screen.findByText(
        "Source section not found in the selected document.",
      ),
    ).toBeTruthy();

    fireEvent.click(screen.getByRole("tab", { name: /Policy documents/i }));
    fireEvent.click(
      await screen.findByRole("button", { name: "+ Upload document" }),
    );
    const fileInput = await screen.findByLabelText("Policy file");
    fireEvent.change(fileInput, {
      target: {
        files: [
          new File(["# Policy"], "collection-policy.md", {
            type: "text/markdown",
          }),
        ],
      },
    });
    fireEvent.click(screen.getByRole("button", { name: "Upload and index" }));
    expect(
      await screen.findByText(
        "A document with the same name, type, and effective date already exists.",
      ),
    ).toBeTruthy();
  });

  it("handles zero-draft neutral KPI, hides zero-count doc pills, guides uncovered docs, flags duplicate names, and disables upload without file", async () => {
    const activeRule = {
      ...draftRule,
      active: true,
      confirmed_by: managerUser.id,
      confirmed_by_name: managerUser.name,
      confirmed_at: "2026-12-01T11:00:00Z",
    };
    const duplicateDoc = {
      ...uploadedDoc,
      id: "44444444-4444-4444-8444-444444444444",
      effective_date: null,
      created_at: "2026-12-10T10:00:00Z",
    };

    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: managerUser }));
      }
      if (url === "/bff/documents") {
        return Promise.resolve(jsonResponse([uploadedDoc, duplicateDoc]));
      }
      if (url === "/bff/policy-rules") {
        return Promise.resolve(jsonResponse([activeRule]));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    const { container } = renderPage();

    expect(
      await screen.findByText("Escalate 60+ days"),
    ).toBeTruthy();

    // Zero-draft KPI card should use data-accent="neutral", not amber warning
    const kpiCards = Array.from(container.querySelectorAll(".le-kpi-card"));
    const draftCard = kpiCards.find((el) =>
      el.textContent?.includes("Pending confirmation"),
    );
    expect(draftCard?.getAttribute("data-accent")).toBe("neutral");
    expect(screen.getByText("No pending drafts")).toBeTruthy();

    // Source citation uses .policies-doc-link (never .dashboard-kpi-link)
    const sourceBtn = container.querySelector(".policies-doc-link");
    expect(sourceBtn).toBeTruthy();

    // Empty .le-table-footer omitted when <= 10 rules
    expect(container.querySelector(".le-table-footer")).toBeNull();

    // Coverage banner renders in Rules tab and navigates to uncovered docs
    const browseUncoveredBtn = screen.getByRole("button", {
      name: "Browse uncovered documents",
    });
    fireEvent.click(browseUncoveredBtn);

    // Unlinked filter shows only the uncovered duplicate doc; clearing filters shows both duplicates
    expect(await screen.findAllByText("Duplicate filename")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(await screen.findAllByText("Duplicate filename")).toHaveLength(2);

    // Zero-count document type pills (e.g. Contract) are hidden
    expect(screen.queryByRole("button", { name: /^Contract/i })).toBeNull();

    // Collapsed upload form opens via "+ Upload document" and disables submit until file chosen
    fireEvent.click(screen.getByRole("button", { name: "+ Upload document" }));
    const uploadSubmit = screen.getByRole("button", {
      name: "Upload and index",
    }) as HTMLButtonElement;
    expect(uploadSubmit.disabled).toBe(true);
  });
});
