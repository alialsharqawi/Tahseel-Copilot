import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import CollectionQueuePage from "./page";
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
const { mockUsePathname } = vi.hoisted(() => ({
  mockUsePathname: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: mockUsePathname,
}));

const baseItem = {
  tier: "regular",
  urgency_multiplier: "1.0",
  urgency_reasons: ["default"],
  requires_manager_review: false,
};
const queueBody = {
  report_date: "2026-12-03",
  items: [
    {
      ...baseItem,
      customer_id: "11111111-1111-4111-8111-111111111111",
      customer_name: "Synthetic Trading",
      risk_score: 70,
      risk_level: "HIGH",
      overdue_exposure: "310000.00",
      max_days_overdue: 52,
      priority: 100,
      suggested_action: "CALL",
      requires_manager_review: true,
    },
    {
      ...baseItem,
      customer_id: "22222222-2222-4222-8222-222222222222",
      customer_name: "Sample Medical",
      tier: "strategic",
      risk_score: 34,
      risk_level: "MEDIUM",
      overdue_exposure: "120000.00",
      max_days_overdue: 20,
      priority: 9,
      suggested_action: "TALK_TO_SALES_REP",
    },
  ],
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function mockQueue(
  queueResponse: () => Response,
  options: {
    role?: string;
    customers?: () => Response;
  } = {},
) {
  fetchMock.mockImplementation((input) => {
    const url = String(input);
    if (url === "/bff/auth/me") {
      return Promise.resolve(
        jsonResponse({ user: { ...user, role: options.role ?? user.role } }),
      );
    }
    if (url === "/bff/customers") {
      return options.customers
        ? Promise.resolve(options.customers())
        : Promise.reject(new Error("Unexpected customers request"));
    }
    if (url === "/bff/collection/queue") {
      return Promise.resolve(queueResponse());
    }
    return Promise.reject(new Error(`Unexpected request: ${url}`));
  });
}

function renderPage() {
  return render(
    <LocaleProvider>
      <AuthProvider>
        <CollectionQueuePage />
      </AuthProvider>
    </LocaleProvider>,
  );
}

beforeEach(() => {
  window.localStorage.clear();
  fetchMock.mockReset();
  mockUsePathname.mockReturnValue("/queue");
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.unstubAllGlobals();
});

describe("CollectionQueuePage", () => {
  it("shows the ranked list with word-and-number risk, priority, action, and review tag", async () => {
    mockQueue(() => jsonResponse(queueBody));
    renderPage();

    const table = await screen.findByRole("table", {
      name: "Collection queue, ranked by priority",
    });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3);

    const first = within(rows[1]);
    expect(first.getByText("Synthetic Trading")).toBeTruthy();
    expect(first.getByText("EGP 310.0K")).toBeTruthy();
    expect(first.getByText(/High\s*·\s*70/)).toBeTruthy();
    expect(first.getByText("100")).toBeTruthy();
    expect(first.getByText("Call")).toBeTruthy();
    expect(first.getByText("Manager review")).toBeTruthy();
    expect(
      first
        .getByRole("link", { name: "Open: Synthetic Trading" })
        .getAttribute("href"),
    ).toBe("/customers/11111111-1111-4111-8111-111111111111");

    const second = within(rows[2]);
    expect(second.getByText("Strategic")).toBeTruthy();
    expect(second.getByText("Talk to the sales rep first")).toBeTruthy();
    expect(second.queryByText("Manager review")).toBeNull();
  });

  it("explains that the disputed list is unavailable instead of linking to a missing page", async () => {
    mockQueue(() => jsonResponse(queueBody));
    renderPage();

    await screen.findByRole("table");
    expect(
      screen.getByText("The disputed invoices list is not available yet."),
    ).toBeTruthy();
    // The sidebar item is owned by the shared shell (D47); the queue content adds none.
    expect(
      within(screen.getByRole("main"))
        .queryAllByRole("link")
        .some((link) => link.getAttribute("href") === "/disputed-invoices"),
    ).toBe(false);
  });

  it("tells collectors the list is already limited to their customers and never loads the customer list", async () => {
    mockQueue(() => jsonResponse(queueBody));
    renderPage();

    await screen.findByRole("table");
    expect(screen.getByText("Showing the customers assigned to you.")).toBeTruthy();
    expect(screen.queryByLabelText(/Assigned to me/)).toBeNull();
    expect(
      fetchMock.mock.calls.some(([url]) => String(url) === "/bff/customers"),
    ).toBe(false);
  });

  it("lets managers filter by customers assigned to the signed-in user", async () => {
    mockQueue(() => jsonResponse(queueBody), {
      role: "FINANCE_MANAGER",
      customers: () =>
        jsonResponse([
          {
            id: "11111111-1111-4111-8111-111111111111",
            name: "Synthetic Trading",
            phone: null,
            email: null,
            credit_limit: null,
            payment_terms: "net_30",
            tier: "regular",
            sales_rep: null,
            assigned_collector: "someone-else",
            preferred_channel: null,
            contact_person: null,
            status: "active",
            created_at: "2026-12-01T10:00:00Z",
          },
          {
            id: "22222222-2222-4222-8222-222222222222",
            name: "Sample Medical",
            phone: null,
            email: null,
            credit_limit: null,
            payment_terms: "net_30",
            tier: "strategic",
            sales_rep: null,
            assigned_collector: user.id,
            preferred_channel: null,
            contact_person: null,
            status: "active",
            created_at: "2026-12-01T10:00:00Z",
          },
        ]),
    });
    renderPage();
    await screen.findByRole("table");

    const toggle = (await screen.findByLabelText("Assigned to me")) as HTMLInputElement;
    await vi.waitFor(() => expect(toggle.disabled).toBe(false));
    fireEvent.click(toggle);

    const table = screen.getByRole("table");
    expect(within(table).queryByText("Synthetic Trading")).toBeNull();
    expect(within(table).getByText("Sample Medical")).toBeTruthy();
    expect(screen.queryByText("Showing the customers assigned to you.")).toBeNull();
  });

  it("disables the managers' assigned filter when assignment data cannot be loaded", async () => {
    mockQueue(() => jsonResponse(queueBody), {
      role: "OWNER",
      customers: () => jsonResponse({ detail: "down" }, 502),
    });
    renderPage();
    await screen.findByRole("table");

    const toggle = (await screen.findByLabelText(
      "Assigned to me (unavailable)",
    )) as HTMLInputElement;
    expect(toggle.disabled).toBe(true);
    expect(within(screen.getByRole("table")).getAllByRole("row")).toHaveLength(3);
  });

  it("refreshes the session and shows the sign-in message when the queue returns 401", async () => {
    let meCalls = 0;
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        meCalls += 1;
        return Promise.resolve(
          meCalls === 1
            ? jsonResponse({ user })
            : jsonResponse({ detail: "expired" }, 401),
        );
      }
      if (url === "/bff/collection/queue") {
        return Promise.resolve(jsonResponse({ detail: "expired" }, 401));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });
    renderPage();

    expect(
      await screen.findByText("Sign in to view the collection queue."),
    ).toBeTruthy();
    expect(meCalls).toBe(2);
  });

  it("filters without re-ranking and can clear the filters", async () => {
    mockQueue(() => jsonResponse(queueBody));
    renderPage();
    await screen.findByRole("table");

    fireEvent.change(screen.getByLabelText("Tier"), {
      target: { value: "strategic" },
    });

    const table = screen.getByRole("table");
    expect(within(table).queryByText("Synthetic Trading")).toBeNull();
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(2);
    expect(within(rows[1]).getByText("2")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Search customer"), {
      target: { value: "nobody" },
    });
    expect(screen.getByText("No customers match these filters.")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(within(screen.getByRole("table")).getAllByRole("row")).toHaveLength(3);
  });

  it("shows an explicit empty state", async () => {
    mockQueue(() => jsonResponse({ report_date: "2026-12-03", items: [] }));
    renderPage();

    expect(
      await screen.findByText(
        "No customers have overdue, non-disputed invoices right now.",
      ),
    ).toBeTruthy();
  });

  it("shows an actionable error and retries", async () => {
    let calls = 0;
    mockQueue(() => {
      calls += 1;
      return calls === 1
        ? jsonResponse({ detail: "down" }, 502)
        : jsonResponse(queueBody);
    });
    renderPage();

    expect((await screen.findByRole("alert")).textContent).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByRole("table")).toBeTruthy();
    expect(calls).toBe(2);
  });

  it("treats an unexpected response shape as an error instead of rendering it", async () => {
    mockQueue(() =>
      jsonResponse({
        report_date: "2026-12-03",
        items: [{ customer_name: "Broken" }],
      }),
    );
    renderPage();

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByText("Broken")).toBeNull();
  });

  it("renders in Arabic with Western digits and right-to-left direction", async () => {
    window.localStorage.setItem("tahseel-locale", "ar");
    mockQueue(() => jsonResponse(queueBody));
    renderPage();

    const table = await screen.findByRole("table");
    expect(table.closest("[dir='rtl']")).not.toBeNull();
    expect(within(table).getByText(/مرتفعة\s*·\s*70/)).toBeTruthy();
    expect(within(table).getByText("تحدّث مع مندوب المبيعات أولًا")).toBeTruthy();
    expect(table.textContent).not.toMatch(/[٠-٩]/);
  });
});
