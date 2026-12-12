import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import CustomersPage from "./page";
import { AuthProvider } from "../components/auth-provider";
import { LocaleProvider } from "../i18n/locale-provider";

const user = {
  id: "user-123",
  tenant_id: "tenant-456",
  name: "Synthetic Collector",
  email: "collector@example.test",
  role: "COLLECTOR",
  created_at: "2026-12-01T10:00:00Z",
};
const fetchMock = vi.fn<typeof fetch>();
const { mockUsePathname, mockRouterReplace } = vi.hoisted(() => ({
  mockUsePathname: vi.fn(),
  mockRouterReplace: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: mockUsePathname,
  useRouter: () => ({ replace: mockRouterReplace }),
}));

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

beforeEach(() => {
  window.localStorage.clear();
  fetchMock.mockReset();
  mockUsePathname.mockReturnValue("/customers");
  fetchMock.mockImplementation((input) => {
    const url = String(input);
    if (url === "/bff/auth/me") {
      return Promise.resolve(jsonResponse({ user }));
    }
    if (url === "/bff/customers") {
      return Promise.resolve(jsonResponse([]));
    }
    return Promise.reject(new Error(`Unexpected request: ${url}`));
  });
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.unstubAllGlobals();
});

describe("CustomersPage", () => {
  it("renders executive KPI summary and risk filtering without the legacy recall link", async () => {
    const customers = [
      {
        id: "10000000-0000-4000-8000-000000000001",
        name: "Alpha Trading",
        contact_person: "Mona Adel",
        phone: "+201000000001",
        email: "alpha@example.test",
        credit_limit: "500000.00",
        payment_terms: "Net 30",
        tier: "strategic",
        sales_rep: "Karim",
        assigned_collector: user.id,
        assigned_collector_name: user.name,
        preferred_channel: "whatsapp",
        status: "active",
        created_at: "2026-12-01T10:00:00Z",
        outstanding_balance: "1080035.35",
        collectible_overdue: "625962.35",
        disputed_outstanding: "454073.00",
        disputed_invoice_count: 2,
        risk_score: 68,
        risk_level: "HIGH",
      },
      {
        id: "10000000-0000-4000-8000-000000000002",
        name: "Beta Supplies",
        contact_person: null,
        phone: "+201000000002",
        email: null,
        credit_limit: "100000.00",
        payment_terms: "Net 15",
        tier: "regular",
        sales_rep: null,
        assigned_collector: null,
        preferred_channel: null,
        status: "active",
        created_at: "2026-12-01T10:00:00Z",
        outstanding_balance: "25000.00",
        collectible_overdue: "0.00",
        disputed_outstanding: "0.00",
        disputed_invoice_count: 0,
        risk_score: 12,
        risk_level: "LOW",
      },
    ];

    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user }));
      }
      if (url === "/bff/customers") {
        return Promise.resolve(jsonResponse(customers));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    render(
      <LocaleProvider>
        <AuthProvider>
          <CustomersPage />
        </AuthProvider>
      </LocaleProvider>,
    );

    expect(await screen.findByText("Alpha Trading")).toBeTruthy();
    expect(screen.getByText("Beta Supplies")).toBeTruthy();
    expect(
      screen.queryByRole("link", {
        name: "Ask about a previous customer agreement.",
      }),
    ).toBeNull();

    fireEvent.change(screen.getByLabelText("Risk level"), {
      target: { value: "HIGH" },
    });
    expect(screen.getByText("Alpha Trading")).toBeTruthy();
    expect(screen.queryByText("Beta Supplies")).toBeNull();
  });

  it("supports search, tier filtering, and 20-per-page pagination", async () => {
    const directoryCustomers = Array.from({ length: 24 }, (_, index) => ({
      id: `10000000-0000-4000-8000-${String(index + 1).padStart(12, "0")}`,
      name: `Directory Co ${String(index + 1).padStart(2, "0")}`,
      contact_person: null,
      phone: `+20100000${String(index + 1).padStart(4, "0")}`,
      email: null,
      credit_limit: null,
      payment_terms: "Net 30",
      tier: index < 3 ? "strategic" : "regular",
      sales_rep: null,
      assigned_collector: null,
      preferred_channel: null,
      status: "active",
      created_at: "2026-12-01T10:00:00Z",
    }));

    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user }));
      }
      if (url === "/bff/customers") {
        return Promise.resolve(jsonResponse(directoryCustomers));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    render(
      <LocaleProvider>
        <AuthProvider>
          <CustomersPage />
        </AuthProvider>
      </LocaleProvider>,
    );

    expect(await screen.findByText("Directory Co 01")).toBeTruthy();
    expect(screen.getByText("Showing 1–20 of 24")).toBeTruthy();
    expect(screen.queryByText("Directory Co 21")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("Showing 21–24 of 24")).toBeTruthy();
    expect(screen.getByText("Directory Co 21")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Tier"), {
      target: { value: "strategic" },
    });
    expect(screen.getByText("Directory Co 01")).toBeTruthy();
    expect(screen.queryByText("Directory Co 04")).toBeNull();

    fireEvent.change(screen.getByLabelText("Search customer"), {
      target: { value: "Directory Co 02" },
    });
    expect(screen.getByText("Directory Co 02")).toBeTruthy();
    expect(screen.queryByText("Directory Co 01")).toBeNull();
  });
});
