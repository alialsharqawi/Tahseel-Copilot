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
const { mockUsePathname, mockRouterReplace } = vi.hoisted(() => ({
  mockUsePathname: vi.fn(),
  mockRouterReplace: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: mockUsePathname,
  useRouter: () => ({ replace: mockRouterReplace }),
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
      urgency_multiplier: "1.5",
      urgency_reasons: ["promise_due_soon"],
    },
    {
      ...baseItem,
      customer_id: "33333333-3333-4333-8333-333333333333",
      customer_name: "Delta Parts",
      risk_score: 82,
      risk_level: "CRITICAL",
      overdue_exposure: "85000.00",
      max_days_overdue: 91,
      urgency_multiplier: "2.0",
      urgency_reasons: [
        "broken_promise_recent",
        "escalation_trigger_crossed",
        "follow_up_overdue",
      ],
      priority: 64,
      suggested_action: "ESCALATE_TO_MANAGER",
      requires_manager_review: true,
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
  options: { role?: string; disputedCount?: number } = {},
) {
  fetchMock.mockImplementation((input) => {
    const url = String(input);
    if (url === "/bff/auth/me") {
      return Promise.resolve(
        jsonResponse({ user: { ...user, role: options.role ?? user.role } }),
      );
    }
    if (url === "/bff/collection/queue") {
      return Promise.resolve(queueResponse());
    }
    if (url === "/bff/invoices/disputed") {
      return Promise.resolve(
        jsonResponse({
          report_date: "2026-12-03",
          count: options.disputedCount ?? 2,
          total_disputed_outstanding: "5000.00",
          items: [],
        }),
      );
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
    expect(rows).toHaveLength(4);

    const first = within(rows[1]);
    expect(first.getByText("Synthetic Trading")).toBeTruthy();
    expect(first.getByText("EGP 310.0K")).toBeTruthy();
    expect(first.getByText(/High\s*·\s*70/)).toBeTruthy();
    expect(first.getByText("100")).toBeTruthy();
    expect(first.getByText("×1.0")).toBeTruthy();
    expect(first.getByText("Standard urgency")).toBeTruthy();
    expect(first.getByText("Call")).toBeTruthy();
    expect(first.getByText("Manager review")).toBeTruthy();
    expect(
      first
        .getByRole("link", { name: "Open: Synthetic Trading" })
        .getAttribute("href"),
    ).toBe("/customers/11111111-1111-4111-8111-111111111111");

    const second = within(rows[2]);
    expect(second.getByText("Strategic")).toBeTruthy();
    expect(second.getByText("×1.5")).toBeTruthy();
    expect(second.getByText("Promise due within 3 days")).toBeTruthy();
    expect(second.getByText("Talk to the sales rep first")).toBeTruthy();
    expect(second.queryByText("Manager review")).toBeNull();

    const third = within(rows[3]);
    expect(third.getByText("×2.0")).toBeTruthy();
    expect(third.getByText("Broken promise in the last 7 days")).toBeTruthy();
    expect(third.getByText("Escalation threshold crossed recently")).toBeTruthy();
    expect(third.getByText("Follow-up overdue")).toBeTruthy();
  });

  it("shows live disputed invoices count and links to the disputed invoices page", async () => {
    mockQueue(() => jsonResponse(queueBody), { disputedCount: 3 });
    renderPage();

    await screen.findByRole("table");
    const disputedHeading = await screen.findByRole("heading", {
      name: "Disputed invoices paused",
    });
    const disputedCard = disputedHeading.closest("article");
    expect(disputedCard).not.toBeNull();
    expect(within(disputedCard!).getByText("3")).toBeTruthy();
    const reviewLink = within(disputedCard!).getByRole("link", {
      name: "Review disputed invoices",
    });
    expect(reviewLink.getAttribute("href")).toBe("/disputed-invoices");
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

  it("shows the manager's tenant-wide queue without an assigned-to-me filter", async () => {
    mockQueue(() => jsonResponse(queueBody), {
      role: "FINANCE_MANAGER",
    });
    renderPage();
    const table = await screen.findByRole("table");
    expect(within(table).getAllByRole("row")).toHaveLength(4);
    expect(within(table).getByText("Synthetic Trading")).toBeTruthy();
    expect(within(table).getByText("Sample Medical")).toBeTruthy();
    expect(screen.queryByLabelText(/Assigned to me/)).toBeNull();
    expect(
      fetchMock.mock.calls.some(([url]) => String(url) === "/bff/customers"),
    ).toBe(false);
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
      if (url === "/bff/invoices/disputed") {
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
    expect(within(screen.getByRole("table")).getAllByRole("row")).toHaveLength(4);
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
    expect(within(table).getByText("\u2066310.0\u2069 ألف ج.م.")).toBeTruthy();
    expect(within(table).getByText(/مرتفعة\s*·\s*70/)).toBeTruthy();
    expect(within(table).getByText("تحدّث مع مندوب المبيعات أولًا")).toBeTruthy();
    expect(within(table).getByText("درجة الاستعجال")).toBeTruthy();
    expect(within(table).getByText("درجة الاستعجال المعتادة")).toBeTruthy();
    expect(within(table).getByText("موعد السداد الموعود خلال 3 أيام")).toBeTruthy();
    expect(table.textContent).not.toMatch(/[٠-٩]/);
    expect(table.textContent).not.toContain("EGP");
    expect(
      table.closest(".table-scroll-container")?.getAttribute("tabindex"),
    ).toBe("0");
  });

  it("paginates 20 rows per page while preserving exact API ranks", async () => {
    const manyItems = Array.from({ length: 25 }, (_, index) => ({
      ...baseItem,
      customer_id: `00000000-0000-4000-8000-${String(index + 1).padStart(12, "0")}`,
      customer_name: `Account ${index + 1}`,
      risk_score: 70,
      risk_level: "HIGH",
      overdue_exposure: "50000.00",
      max_days_overdue: 30,
      priority: 100 - index,
      suggested_action: "CALL",
    }));
    mockQueue(() =>
      jsonResponse({ report_date: "2026-12-03", items: manyItems }),
    );
    renderPage();

    const table = await screen.findByRole("table");
    // 1 header row + 20 body rows
    expect(within(table).getAllByRole("row")).toHaveLength(21);
    expect(screen.getByText("Showing 1–20 of 25")).toBeTruthy();
    expect(within(table).getByText("Account 1")).toBeTruthy();
    expect(within(table).queryByText("Account 21")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("Showing 21–25 of 25")).toBeTruthy();
    const pageTwoRows = within(screen.getByRole("table")).getAllByRole("row");
    expect(pageTwoRows).toHaveLength(6);
    expect(within(pageTwoRows[1]).getByText("21")).toBeTruthy();
    expect(within(pageTwoRows[1]).getByText("Account 21")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    expect(screen.getByText("Showing 1–20 of 25")).toBeTruthy();
  });
});
