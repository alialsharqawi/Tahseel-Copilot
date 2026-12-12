import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import DisputedInvoicesPage from "./page";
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

const customerId = "11111111-1111-4111-8111-111111111111";
const invoiceId = "22222222-2222-4222-8222-222222222222";
const csrfToken = "a".repeat(64);
const fetchMock = vi.fn<typeof fetch>();

const baseUser = {
  id: "user-123",
  tenant_id: "tenant-456",
  name: "Nadia Hassan",
  email: "manager@example.test",
  role: "FINANCE_MANAGER",
  created_at: "2026-11-29T10:00:00Z",
};

const disputedResponse = {
  report_date: "2026-12-01",
  count: 1,
  total_disputed_outstanding: "1500.00",
  items: [
    {
      id: invoiceId,
      customer_id: customerId,
      customer_name: "Delta Trading",
      invoice_number: "INV-9001",
      invoice_date: "2026-10-01",
      due_date: "2026-11-01",
      amount: "2000.00",
      paid_amount: "500.00",
      balance: "1500.00",
      days_overdue: 30,
      status: "disputed",
      dispute_reason: "Damaged goods reported",
      disputed_by: "user-123",
      disputed_by_name: "Omar Adel",
      disputed_at: "2026-11-25T10:00:00Z",
      assigned_collector: "collector-1",
      assigned_collector_name: "Omar Adel",
    },
  ],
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
        <DisputedInvoicesPage />
      </AuthProvider>
    </LocaleProvider>,
  );
}

beforeEach(() => {
  window.localStorage.clear();
  document.cookie = `tahseel_csrf_token=${csrfToken}; path=/`;
  fetchMock.mockReset();
  mockUsePathname.mockReturnValue("/disputed-invoices");
  mockRouterReplace.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  document.cookie = "tahseel_csrf_token=; Max-Age=0; path=/";
  vi.unstubAllGlobals();
});

describe("DisputedInvoicesPage", () => {
  it("allows Finance Manager to view disputed invoices and clear a dispute live", async () => {
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: baseUser }));
      }
      if (url === "/bff/invoices/disputed") {
        return Promise.resolve(jsonResponse(disputedResponse));
      }
      if (
        url === `/bff/customers/${customerId}/invoices/${invoiceId}/dispute` &&
        init?.method === "PATCH"
      ) {
        return Promise.resolve(
          jsonResponse({ id: invoiceId, status: "open" }, 200),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderPage();

    expect(await screen.findByText("INV-9001")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Delta Trading" }).getAttribute("href")).toBe(
      `/customers/${customerId}`,
    );
    expect(screen.getAllByText("Omar Adel").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("Damaged goods reported")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Clear dispute" }));
    fireEvent.change(screen.getByLabelText("Clearance note (optional)"), {
      target: { value: "Credit note issued" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Confirm clearance" }));

    expect(
      await screen.findByText(
        "Dispute cleared. Invoice returned to open status.",
      ),
    ).toBeTruthy();
    await waitFor(() => {
      expect(screen.queryByText("INV-9001")).toBeNull();
    });
    expect(
      fetchMock.mock.calls.some(([url, init]) => {
        const headers = new Headers(init?.headers);
        return (
          String(url) ===
            `/bff/customers/${customerId}/invoices/${invoiceId}/dispute` &&
          init?.method === "PATCH" &&
          headers.get("X-CSRF-Token") === csrfToken &&
          init?.body ===
            JSON.stringify({ disputed: false, reason: "Credit note issued" })
        );
      }),
    ).toBe(true);
  });

  it("shows collector scope notice and hides Clear dispute action for Collectors", async () => {
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(
          jsonResponse({ user: { ...baseUser, role: "COLLECTOR" } }),
        );
      }
      if (url === "/bff/invoices/disputed") {
        return Promise.resolve(jsonResponse(disputedResponse));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderPage();

    expect(
      await screen.findByText(
        "Showing disputed invoices for the customers assigned to you.",
      ),
    ).toBeTruthy();
    expect(await screen.findByText("INV-9001")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Clear dispute" })).toBeNull();
  });

  it("paginates disputed invoices 20 per page and pre-fills the loaded report date", async () => {
    const manyItems = Array.from({ length: 25 }, (_, index) => ({
      ...disputedResponse.items[0],
      id: `22222222-2222-4222-8222-${String(index + 1).padStart(12, "0")}`,
      invoice_number: `INV-${String(9101 + index)}`,
    }));

    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: baseUser }));
      }
      if (url === "/bff/invoices/disputed") {
        return Promise.resolve(
          jsonResponse({
            ...disputedResponse,
            count: manyItems.length,
            items: manyItems,
          }),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderPage();

    expect(await screen.findByText("INV-9101")).toBeTruthy();
    expect(
      (screen.getByLabelText("Report date") as HTMLInputElement).value,
    ).toBe("2026-12-01");
    expect(screen.getByText("Showing 1–20 of 25")).toBeTruthy();
    expect(screen.queryByText("INV-9121")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("Showing 21–25 of 25")).toBeTruthy();
    expect(screen.getByText("INV-9121")).toBeTruthy();
    expect(screen.queryByText("INV-9101")).toBeNull();
  });

  it("filters by due status, collector, sorts by highest balance, and avoids duplicate money or due-date fallbacks", async () => {
    const multiResponse = {
      report_date: "2026-12-12",
      count: 2,
      total_disputed_outstanding: "3500.00",
      items: [
        {
          ...disputedResponse.items[0],
          id: "22222222-2222-4222-8222-000000000001",
          invoice_number: "INV-OVERDUE",
          amount: "2000.00",
          paid_amount: "500.00",
          balance: "1500.00",
          days_overdue: 45,
          disputed_at: "2026-11-25T10:00:00Z",
          assigned_collector: "collector-1",
          assigned_collector_name: "Collector One",
        },
        {
          ...disputedResponse.items[0],
          id: "22222222-2222-4222-8222-000000000002",
          customer_id: "33333333-3333-4333-8333-000000000002",
          customer_name: "Nile Pharma",
          invoice_number: "INV-CURRENT",
          due_date: "2026-12-25",
          amount: "2000.00",
          paid_amount: "0.00",
          balance: "2000.00",
          days_overdue: null,
          disputed_at: null,
          assigned_collector: "collector-2",
          assigned_collector_name: "Collector Two",
        },
      ],
    };

    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: baseUser }));
      }
      if (url === "/bff/invoices/disputed") {
        return Promise.resolve(jsonResponse(multiResponse));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderPage();

    expect(await screen.findByText("INV-OVERDUE")).toBeTruthy();
    expect(screen.getByText("INV-CURRENT")).toBeTruthy();
    expect(screen.getByText("2 accounts")).toBeTruthy();
    // Partial payment vs unpaid avoids duplicating identical balance/amount
    expect(screen.getByText("Paid EGP 500.00 of EGP 2,000.00")).toBeTruthy();
    expect(screen.getByText("Unpaid")).toBeTruthy();
    // Null disputed_at displays Unavailable instead of misleading due_date
    expect(screen.getByText("Unavailable")).toBeTruthy();

    // Sort by highest balance puts INV-CURRENT (2000) before INV-OVERDUE (1500)
    fireEvent.change(screen.getByLabelText("Sort by"), {
      target: { value: "highest_balance" },
    });
    const rows = screen.getAllByRole("row");
    expect(rows[1].textContent).toContain("INV-CURRENT");
    expect(rows[2].textContent).toContain("INV-OVERDUE");

    // Filter to Overdue only
    fireEvent.click(screen.getByRole("button", { name: /^Overdue/i }));
    expect(screen.getByText("INV-OVERDUE")).toBeTruthy();
    expect(screen.queryByText("INV-CURRENT")).toBeNull();

    // Clear filters then filter by Assigned collector
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    fireEvent.change(screen.getByLabelText("Assigned collector"), {
      target: { value: "collector-2" },
    });
    expect(screen.getByText("INV-CURRENT")).toBeTruthy();
    expect(screen.queryByText("INV-OVERDUE")).toBeNull();
  });
});
