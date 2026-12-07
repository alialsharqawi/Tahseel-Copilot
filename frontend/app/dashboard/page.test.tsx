import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ExecutiveDashboardPage from "./page";
import { AuthProvider } from "../components/auth-provider";
import { LocaleProvider } from "../i18n/locale-provider";

const authenticatedUser = {
  id: "user-123",
  tenant_id: "tenant-456",
  name: "Test User",
  email: "test@example.com",
  role: "OWNER",
  created_at: "2026-11-29T10:00:00Z",
};

const dashboardData = {
  report_date: "2026-11-30",
  period_start: "2026-11-01",
  period_end: "2026-11-30",
  data_state: "available",
  kpis: {
    availability: "available",
    total_receivables: "9007199254740993.05",
    overdue_receivables: "74.85",
    overdue_ratio: "0.375",
    disputed_outstanding: "25.25",
    adbt_days: "-2.5",
    dso: {
      value: null,
      opening_ar_assumed: true,
      null_reason: "zero_credit_sales",
    },
    high_risk_exposure: {
      availability: "unavailable",
      value: null,
      reason: "risk_service_not_implemented",
    },
  },
  expected_cash: {
    availability: "unavailable",
    reason: "forecast_service_not_implemented",
    next_7_days: {
      low: null,
      expected: null,
      high: null,
      confidence: null,
    },
    next_30_days: {
      low: null,
      expected: null,
      high: null,
      confidence: null,
    },
  },
  aging: {
    availability: "available",
    buckets: [
      {
        key: "Current",
        lower_day: null,
        upper_day: null,
        total: "0.00",
        disputed: "0.00",
      },
      {
        key: "1-30",
        lower_day: 1,
        upper_day: 30,
        total: "74.85",
        disputed: "25.25",
      },
      {
        key: "31-60",
        lower_day: 31,
        upper_day: 60,
        total: "0.00",
        disputed: "0.00",
      },
      {
        key: "61-90",
        lower_day: 61,
        upper_day: 90,
        total: "0.00",
        disputed: "0.00",
      },
      {
        key: "Over 90",
        lower_day: 91,
        upper_day: null,
        total: "0.00",
        disputed: "0.00",
      },
    ],
  },
  top_accounts: {
    availability: "available",
    ordering: "overdue_amount_descending",
    items: [
      {
        customer_id: "customer-1",
        customer_name: "Disputed Customer",
        overdue_amount: "74.85",
        disputed_overdue_amount: "25.25",
      },
    ],
  },
};

const emptyDashboardData = {
  ...dashboardData,
  data_state: "empty",
  kpis: {
    ...dashboardData.kpis,
    total_receivables: "0.00",
    overdue_receivables: "0.00",
    overdue_ratio: null,
    disputed_outstanding: "0.00",
    adbt_days: null,
  },
  aging: {
    ...dashboardData.aging,
    buckets: dashboardData.aging.buckets.map((bucket) => ({
      ...bucket,
      total: "0.00",
      disputed: "0.00",
    })),
  },
  top_accounts: {
    ...dashboardData.top_accounts,
    items: [],
  },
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

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderDashboard() {
  return render(
    <LocaleProvider>
      <AuthProvider>
        <ExecutiveDashboardPage />
      </AuthProvider>
    </LocaleProvider>,
  );
}

function withinArticleForHeading(name: string) {
  const article = screen.getByRole("heading", { name }).closest("article");
  if (!article) {
    throw new Error(`Expected an article for heading "${name}"`);
  }

  return within(article);
}

function mockDashboardResponse(
  body: unknown = dashboardData,
  role = "OWNER",
) {
  fetchMock.mockImplementation((input) => {
    const url = String(input);
    if (url === "/bff/auth/me") {
      return Promise.resolve(
        jsonResponse({ user: { ...authenticatedUser, role } }),
      );
    }
    if (url.startsWith("/bff/dashboard/executive?")) {
      return Promise.resolve(jsonResponse(body));
    }
    return Promise.reject(new Error(`Unexpected request: ${url}`));
  });
}

beforeEach(() => {
  window.localStorage.clear();
  fetchMock.mockReset();
  mockUsePathname.mockReturnValue("/dashboard");
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.unstubAllGlobals();
});

describe("ExecutiveDashboardPage", () => {
  it("shows a loading state while the dashboard request is pending", async () => {
    let resolveDashboard!: (response: Response) => void;
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ user: authenticatedUser }))
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveDashboard = resolve;
          }),
      );

    renderDashboard();

    expect(await screen.findByText("Loading dashboard...")).toBeTruthy();
    await waitFor(() => expect(resolveDashboard).toBeTypeOf("function"));
    resolveDashboard(jsonResponse(dashboardData));
    expect(await screen.findByText("EGP 9007.2T")).toBeTruthy();
  });

  it("renders the shared shell with the manager sidebar and role chip", async () => {
    mockDashboardResponse();
    renderDashboard();

    await screen.findByText("EGP 9007.2T");

    const sidebar = screen.getByRole("navigation", {
      name: "Primary navigation",
    });
    expect(within(sidebar).getByRole("link", { name: "Executive dashboard" })).toBeTruthy();
    expect(within(sidebar).getByRole("link", { name: "Collection queue" })).toBeTruthy();
    expect(within(sidebar).getByRole("link", { name: "Customers" })).toBeTruthy();
    expect(within(sidebar).getByRole("link", { name: "Disputed invoices" })).toBeTruthy();
    expect(within(sidebar).getByRole("link", { name: "Import receivables" })).toBeTruthy();
    expect(within(sidebar).getByRole("link", { name: "Policies and rules" })).toBeTruthy();
    expect(within(sidebar).getByRole("link", { name: "Settings" })).toBeTruthy();
    expect(within(sidebar).getByRole("link", { name: "Audit log" })).toBeTruthy();
    expect(
      within(sidebar).getAllByRole("link").some((link) => link.textContent === "Tasks"),
    ).toBe(false);

    expect(
      screen.getByRole("heading", { name: "Executive dashboard" }),
    ).toBeTruthy();
    expect(screen.getByText("Role: Owner")).toBeTruthy();
  });

  it("renders live decimal strings, disputed subtotals, and unavailable metrics", async () => {
    mockDashboardResponse();
    renderDashboard();

    await screen.findByText("EGP 9007.2T");
    const exactMoney = screen.getByLabelText("EGP 9007199254740993.05");
    exactMoney.focus();
    expect(document.activeElement).toBe(exactMoney);
    expect(exactMoney.getAttribute("data-exact")).toBe(
      "EGP 9007199254740993.05",
    );
    expect(exactMoney.getAttribute("title")).toBe(
      "EGP 9007199254740993.05",
    );

    expect(screen.getAllByText("EGP 74.85").length).toBeGreaterThan(1);
    expect(screen.getAllByText("EGP 25.25").length).toBeGreaterThan(1);
    expect(screen.getByText("37.5% of receivables")).toBeTruthy();
    expect(screen.getByText("-3 days")).toBeTruthy();

    const overdueBucket = screen.getByRole("row", {
      name: /1–30 days overdue/,
    });
    expect(within(overdueBucket).getByText("EGP 74.85")).toBeTruthy();
    expect(within(overdueBucket).getByText("EGP 25.25")).toBeTruthy();
    expect(
      within(overdueBucket).getByText("Included in total"),
    ).toBeTruthy();

    const topAccount = screen.getByRole("row", { name: /Disputed Customer/ });
    expect(within(topAccount).getByText("EGP 74.85")).toBeTruthy();
    expect(within(topAccount).getByText("EGP 25.25")).toBeTruthy();

    const metrics = within(
      screen.getByRole("region", { name: "Receivables metrics" }),
    );
    expect(metrics.getAllByRole("article")).toHaveLength(4);
    for (const name of [
      "Total receivables",
      "Overdue receivables",
      "High-risk exposure",
      "Average days beyond terms (ADBT)",
    ]) {
      expect(metrics.getByRole("heading", { name })).toBeTruthy();
    }
    // DSO appears as a secondary subtitle inside the ADBT card, not as its own KPI.
    expect(
      withinArticleForHeading("Average days beyond terms (ADBT)"),
    ).toBeTruthy();
    expect(
      withinArticleForHeading("High-risk exposure").getByText("Unavailable"),
    ).toBeTruthy();

    for (const name of ["Next 7 days", "Next 30 days"]) {
      const forecastWindow = withinArticleForHeading(name);
      expect(forecastWindow.getByText("Unavailable")).toBeTruthy();
      expect(forecastWindow.getByText("Range: Unavailable")).toBeTruthy();
      expect(forecastWindow.getByText("Confidence: Unavailable")).toBeTruthy();
    }

    expect(screen.getByText("N/A")).toBeTruthy();
    expect(
      screen.getByText(
        "Opening receivables were unavailable and were assumed to be zero.",
      ),
    ).toBeTruthy();
  });

  it("renders available high-risk exposure and expected-cash values", async () => {
    mockDashboardResponse({
      ...dashboardData,
      kpis: {
        ...dashboardData.kpis,
        dso: {
          value: "45.25",
          opening_ar_assumed: false,
          null_reason: null,
        },
        high_risk_exposure: {
          availability: "available",
          value: "125.50",
          reason: null,
        },
      },
      expected_cash: {
        availability: "available",
        reason: null,
        next_7_days: {
          low: "80.00",
          expected: "100.00",
          high: "120.00",
          confidence: "medium",
        },
        next_30_days: {
          low: "300.00",
          expected: "350.00",
          high: "400.00",
          confidence: "high",
        },
      },
    });
    renderDashboard();

    expect(await screen.findByText("EGP 125.50")).toBeTruthy();
    expect(screen.getByText("EGP 100.00")).toBeTruthy();
    expect(screen.getByText("EGP 350.00")).toBeTruthy();
    expect(
      screen.getByText(
        (_, element) =>
          element?.textContent === "Range: EGP 80.00 – EGP 120.00",
      ),
    ).toBeTruthy();
    expect(
      screen.getByText(
        (_, element) =>
          element?.tagName === "P" &&
          element.textContent === "Confidence: Medium",
      ),
    ).toBeTruthy();
    expect(
      screen.getByRole("img", {
        name: /Expected cash range from EGP 80\.00 to EGP 120\.00/,
      }),
    ).toBeTruthy();
    expect(
      screen.getByRole("img", {
        name: /Aging breakdown chart/,
      }),
    ).toBeTruthy();
  });

  it("shows an empty state while retaining backend-provided zero values", async () => {
    mockDashboardResponse(emptyDashboardData);
    renderDashboard();

    expect(
      await screen.findByText(
        "No receivables were found for this reporting period.",
      ),
    ).toBeTruthy();
    expect(screen.getAllByText("EGP 0.00").length).toBeGreaterThan(0);
  });

  it("uses localized unavailable text for empty Arabic dashboard values", async () => {
    mockDashboardResponse(emptyDashboardData);
    window.localStorage.setItem("tahseel-locale", "ar");
    renderDashboard();

    expect(
      await screen.findByText("لم يتم العثور على مستحقات خلال فترة التقرير هذه."),
    ).toBeTruthy();
    expect(screen.getByText("لا ينطبق من المستحقات")).toBeTruthy();
    expect(
      withinArticleForHeading("متوسط أيام التأخر عن شروط السداد")
        .getByText("غير متاح")
        .hasAttribute("dir"),
    ).toBe(false);
  });

  it("shows a translated service error and retries the BFF request", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ user: authenticatedUser }))
      .mockResolvedValueOnce(
        jsonResponse({ detail: "Dashboard service unavailable" }, 503),
      )
      .mockResolvedValueOnce(jsonResponse(dashboardData));

    renderDashboard();

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(
      "The dashboard service is unavailable. Please try again.",
    );
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(
      await screen.findByText("EGP 9007.2T"),
    ).toBeTruthy();
  });

  it.each([
    [403, "Your account is not permitted to view this dashboard."],
    [400, "The reporting dates are invalid. Review them and try again."],
    [503, "The dashboard service is unavailable. Please try again."],
    [500, "Unable to load the dashboard. Please try again."],
  ])("announces a retryable dashboard error for HTTP %s", async (status, message) => {
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: authenticatedUser }));
      }
      if (url.startsWith("/bff/dashboard/executive?")) {
        return Promise.resolve(jsonResponse({ detail: "Request failed" }, status));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderDashboard();

    expect((await screen.findByRole("alert")).textContent).toBe(message);
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("clears previously loaded data before showing an error for a new date range", async () => {
    let dashboardRequests = 0;
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: authenticatedUser }));
      }
      if (url.startsWith("/bff/dashboard/executive?")) {
        dashboardRequests += 1;
        return Promise.resolve(
          dashboardRequests === 1
            ? jsonResponse(dashboardData)
            : jsonResponse({ detail: "Request failed" }, 500),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderDashboard();
    const exactAmount = "EGP 9007199254740993.05";
    expect(await screen.findByLabelText(exactAmount)).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Report date"), {
      target: { value: "2026-11-30" },
    });
    fireEvent.change(screen.getByLabelText("Period start"), {
      target: { value: "2026-11-01" },
    });
    fireEvent.change(screen.getByLabelText("Period end"), {
      target: { value: "2026-11-30" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Apply dates" }));

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByLabelText(exactAmount)).toBeNull();
  });

  it("returns to the sign-in state after an unauthorized dashboard response", async () => {
    let sessionRequests = 0;
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        sessionRequests += 1;
        return Promise.resolve(
          sessionRequests === 1
            ? jsonResponse({ user: authenticatedUser })
            : jsonResponse({ detail: "Unauthorized" }, 401),
        );
      }
      if (url.startsWith("/bff/dashboard/executive?")) {
        return Promise.resolve(jsonResponse({ detail: "Unauthorized" }, 401));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderDashboard();

    expect(
      await screen.findByText("Sign in to view the executive dashboard."),
    ).toBeTruthy();
    expect(screen.queryByLabelText("EGP 9007199254740993.05")).toBeNull();
  });

  it("preserves Arabic translations and RTL direction", async () => {
    mockDashboardResponse();
    window.localStorage.setItem("tahseel-locale", "ar");
    renderDashboard();

    const main = await screen.findByRole("main");
    await waitFor(() => {
      expect(main.getAttribute("dir")).toBe("rtl");
      expect(main.getAttribute("lang")).toBe("ar");
    });
    expect(
      screen.getByRole("heading", { name: "لوحة المعلومات التنفيذية" }),
    ).toBeTruthy();
    expect((await screen.findAllByText("غير متاح")).length).toBeGreaterThan(0);
  });

  it("translates the Over 90 aging bucket in English and Arabic", async () => {
    const data = {
      ...dashboardData,
      aging: {
        ...dashboardData.aging,
        buckets: [
          {
            key: "Over 90",
            lower_day: 91,
            upper_day: null,
            total: "0.00",
            disputed: "0.00",
          },
        ],
      },
    };
    mockDashboardResponse(data);
    renderDashboard();

    expect(
      (await screen.findAllByText("Over 90 days overdue")).length,
    ).toBeGreaterThanOrEqual(1);
    fireEvent.click(
      screen.getByRole("button", { name: "Switch language to Arabic" }),
    );
    expect(
      (await screen.findAllByText("متأخر لأكثر من 90 يومًا")).length,
    ).toBeGreaterThanOrEqual(1);
  });

  it("does not fetch dashboard data for a collector", async () => {
    mockDashboardResponse(dashboardData, "COLLECTOR");
    renderDashboard();

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(
      "You do not have permission to view this dashboard.",
    );
    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).startsWith("/bff/dashboard/executive?"),
      ),
    ).toBe(false);
  });

  it("shows the collector sidebar with only Collection Queue, Customers, Disputed invoices", async () => {
    mockDashboardResponse(dashboardData, "COLLECTOR");
    renderDashboard();

    await screen.findByText("You do not have permission to view this dashboard.");

    const sidebar = screen.getByRole("navigation", {
      name: "Primary navigation",
    });
    const links = within(sidebar).getAllByRole("link");
    expect(links.map((link) => link.textContent)).toEqual([
      "Collection queue",
      "Customers",
      "Disputed invoices",
    ]);
    expect(links.some((link) => link.textContent === "Executive dashboard")).toBe(false);
    expect(links.some((link) => link.textContent === "Tasks")).toBe(false);
  });

  it("renders clickable top accounts, independent forecast windows, risk distribution, and health report", async () => {
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: authenticatedUser }));
      }
      if (url.startsWith("/bff/dashboard/executive?")) {
        return Promise.resolve(
          jsonResponse({
            ...dashboardData,
            expected_cash: {
              availability: "available",
              reason: null,
              next_7_days: {
                availability: "available",
                low: "80.00",
                expected: "100.00",
                high: "120.00",
                confidence: "medium",
                excluded_disputed_amount: "25.25",
                unforecasted_amount: "10.00",
              },
              next_30_days: {
                availability: "unavailable",
                low: null,
                expected: null,
                high: null,
                confidence: null,
              },
            },
            risk_distribution: {
              low: { count: 2, exposure: "100.00" },
              medium: { count: 1, exposure: "200.00" },
              high: { count: 1, exposure: "300.00" },
              critical: { count: 0, exposure: "0.00" },
            },
          }),
        );
      }
      if (url.startsWith("/bff/receivables/health-report?")) {
        return Promise.resolve(
          jsonResponse({
            report_date: "2026-11-30",
            data_state: "available",
            total_outstanding: "600.00",
            overdue_outstanding: "300.00",
            disputed_subtotal: "25.25",
            aging: {
              availability: "available",
              buckets: [
                {
                  key: "1-30",
                  lower_day: 1,
                  upper_day: 30,
                  total: "300.00",
                  disputed_subtotal: "25.25",
                  account_count: 2,
                  invoice_count: 3,
                },
              ],
              disputed_subtotal: "25.25",
            },
            risk_distribution: { LOW: 2, MEDIUM: 1, HIGH: 1, CRITICAL: 0 },
            top_accounts: {
              availability: "available",
              items: [
                {
                  customer_id: "customer-1",
                  customer_name: "Disputed Customer",
                  tier: "strategic",
                  risk_score: 75,
                  risk_level: "HIGH",
                  overdue_exposure: "300.00",
                  max_days_overdue: 20,
                  priority: 88,
                  suggested_action: "CALL",
                },
              ],
            },
            expected_cash: {
              next_7_days: {
                availability: "available",
                low: "80.00",
                expected: "100.00",
                high: "120.00",
                confidence: "medium",
              },
              next_30_days: {
                availability: "unavailable",
                low: null,
                expected: null,
                high: null,
                confidence: null,
              },
            },
          }),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderDashboard();

    const topAccountLink = await screen.findByRole("link", {
      name: "Disputed Customer",
    });
    expect(topAccountLink.getAttribute("href")).toBe("/customers/customer-1");

    const sevenDays = withinArticleForHeading("Next 7 days");
    expect(sevenDays.getByText("EGP 100.00")).toBeTruthy();
    expect(sevenDays.getByText(/Excluded disputed/)).toBeTruthy();

    const thirtyDays = withinArticleForHeading("Next 30 days");
    expect(thirtyDays.getByText("Unavailable")).toBeTruthy();

    expect(
      screen.getByRole("heading", { name: "Risk distribution" }),
    ).toBeTruthy();
    expect(screen.getByText("2 accounts")).toBeTruthy();
    expect(
      screen.getByRole("img", {
        name: /Risk distribution across Critical, High, Medium, and Low/,
      }),
    ).toBeTruthy();

    fireEvent.click(
      screen.getByRole("button", { name: "Switch language to Arabic" }),
    );
    expect(
      await screen.findByText(
        (_, element) =>
          element?.tagName === "P" &&
          element.textContent === "مستوى الثقة: متوسط",
      ),
    ).toBeTruthy();

    fireEvent.click(
      screen.getByRole("button", { name: "تغيير اللغة إلى الإنجليزية" }),
    );
    await screen.findByText(
      (_, element) =>
        element?.tagName === "P" &&
        element.textContent === "Confidence: Medium",
    );

    fireEvent.click(
      screen.getByRole("button", { name: "Receivables health report" }),
    );
    expect(await screen.findByText("2 accounts · 3 invoices")).toBeTruthy();
  });

  it("does not loop refreshSession endlessly when dashboard keeps returning 401 while /auth/me succeeds", async () => {
    let meCalls = 0;
    let dashCalls = 0;
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        meCalls += 1;
        return Promise.resolve(jsonResponse({ user: authenticatedUser }));
      }
      if (url.startsWith("/bff/dashboard/executive?")) {
        dashCalls += 1;
        return Promise.resolve(jsonResponse({ detail: "Unauthorized" }, 401));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderDashboard();

    expect(
      await screen.findByText("Your session has expired. Sign in again to continue."),
    ).toBeTruthy();
    expect(meCalls).toBe(2);
    expect(dashCalls).toBe(1);
  });
});
