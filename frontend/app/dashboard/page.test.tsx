import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ExecutiveDashboardPage from "./page";
import { LocaleProvider } from "../i18n/locale-provider";
import {
  DashboardAuthError,
  type ExecutiveDashboardResponse,
} from "./dashboard-api";

const dashboardApiMocks = vi.hoisted(() => ({
  fetchExecutiveDashboard: vi.fn(),
  getAccessToken: vi.fn(),
}));

vi.mock("./dashboard-api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./dashboard-api")>();
  return {
    ...actual,
    fetchExecutiveDashboard: dashboardApiMocks.fetchExecutiveDashboard,
    getAccessToken: dashboardApiMocks.getAccessToken,
  };
});

function dashboardData(): ExecutiveDashboardResponse {
  return {
    report_date: "2026-11-28",
    period_start: "2026-11-01",
    period_end: "2026-11-28",
    data_state: "available",
    kpis: {
      availability: "available",
      total_receivables: "1200.00",
      overdue_receivables: "300.00",
      overdue_ratio: "0.25",
      disputed_outstanding: "50.00",
      adbt_days: "4.5",
      dso: {
        value: "30",
        opening_ar_assumed: true,
        null_reason: null,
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
      next_7_days: { low: null, expected: null, high: null, confidence: null },
      next_30_days: { low: null, expected: null, high: null, confidence: null },
    },
    aging: {
      availability: "available",
      buckets: [
        { key: "Current", lower_day: null, upper_day: null, total: "900.00", disputed: "0" },
        { key: "1-30", lower_day: 1, upper_day: 30, total: "200.00", disputed: "50.00" },
      ],
    },
    top_accounts: {
      availability: "available",
      ordering: "overdue_amount_descending",
      items: [
        {
          customer_id: "customer-1",
          customer_name: "Customer One",
          overdue_amount: "300.00",
          disputed_overdue_amount: "50.00",
        },
      ],
    },
  };
}

function renderDashboard() {
  return render(
    <LocaleProvider>
      <ExecutiveDashboardPage />
    </LocaleProvider>,
  );
}

beforeEach(() => {
  window.localStorage.clear();
  dashboardApiMocks.getAccessToken.mockReturnValue("test-session-token");
  dashboardApiMocks.fetchExecutiveDashboard.mockReset();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

describe("executive dashboard", () => {
  it("shows a loading state while the API request is pending", () => {
    dashboardApiMocks.fetchExecutiveDashboard.mockReturnValue(new Promise(() => {}));

    renderDashboard();

    expect(screen.getByRole("status").textContent).toContain("Loading dashboard");
  });

  it("renders API values, report dates, aging, accounts, and explicit unavailable reasons", async () => {
    dashboardApiMocks.fetchExecutiveDashboard.mockResolvedValue(dashboardData());

    renderDashboard();

    expect(await screen.findByText("Customer One")).toBeTruthy();
    expect(
      screen.getByText(
        (_text, element) =>
          element?.tagName === "BDI" && element.textContent?.includes("1,200.00") === true,
      ),
    ).toBeTruthy();
    expect(screen.getByText("25%")).toBeTruthy();
    expect(screen.getByText("Nov 28, 2026")).toBeTruthy();
    expect(screen.getByText(/risk_service_not_implemented/)).toBeTruthy();
    expect(screen.getByText(/forecast_service_not_implemented/)).toBeTruthy();
    expect(screen.getByText("1–30 days overdue")).toBeTruthy();
  });

  it("renders available 7-day and 30-day cash windows and risk exposure", async () => {
    const data = dashboardData();
    data.expected_cash = {
      availability: "available",
      reason: null,
      next_7_days: {
        low: "80.00",
        expected: "100.00",
        high: "120.00",
        confidence: "medium",
      },
      next_30_days: {
        low: "250.00",
        expected: "300.00",
        high: "350.00",
        confidence: "high",
      },
    };
    data.kpis.high_risk_exposure = {
      availability: "available",
      value: "72.40",
      reason: null,
    };
    dashboardApiMocks.fetchExecutiveDashboard.mockResolvedValue(data);

    renderDashboard();

    expect(await screen.findByText("Next 7 days")).toBeTruthy();
    expect(screen.getByText("Next 30 days")).toBeTruthy();
    expect(screen.getByText("medium")).toBeTruthy();
    expect(screen.getByText("high")).toBeTruthy();
    expect(
      screen.getByText(
        (_text, element) =>
          element?.tagName === "BDI" && element.textContent?.includes("72.40") === true,
      ),
    ).toBeTruthy();
  });

  it("shows an empty-data state without hiding API-returned values", async () => {
    const data = dashboardData();
    data.data_state = "empty";
    data.top_accounts.items = [];
    data.kpis.total_receivables = "0";
    data.kpis.overdue_receivables = "0";
    data.kpis.overdue_ratio = null;
    data.kpis.disputed_outstanding = "0";
    data.kpis.adbt_days = null;
    data.kpis.dso.value = null;
    data.kpis.dso.null_reason = "zero_credit_sales";
    data.aging.buckets = data.aging.buckets.map((bucket) => ({
      ...bucket,
      total: "0",
      disputed: "0",
    }));
    dashboardApiMocks.fetchExecutiveDashboard.mockResolvedValue(data);

    renderDashboard();

    expect(await screen.findByText(/No receivables were found/)).toBeTruthy();
    expect(screen.getByText("No overdue accounts were returned.")).toBeTruthy();
    const totalReceivablesLabel = screen.getByText("Total receivables");
    expect(totalReceivablesLabel.parentElement?.querySelector("dd")?.textContent).toContain(
      "0.00",
    );
  });

  it("renders API errors and offers retry", async () => {
    dashboardApiMocks.fetchExecutiveDashboard.mockRejectedValue(new Error("network error"));

    renderDashboard();

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByText("The dashboard could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => {
      expect(dashboardApiMocks.fetchExecutiveDashboard).toHaveBeenCalledTimes(2);
    });
  });

  it("renders Arabic text and RTL direction after changing the locale", async () => {
    dashboardApiMocks.fetchExecutiveDashboard.mockResolvedValue(dashboardData());

    renderDashboard();

    expect(await screen.findByText("Customer One")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Switch language to Arabic" }));

    expect(screen.getByRole("main").getAttribute("lang")).toBe("ar");
    expect(screen.getByRole("main").getAttribute("dir")).toBe("rtl");
    expect(screen.getByRole("heading", { name: "لوحة المعلومات التنفيذية" })).toBeTruthy();
    expect(screen.getByText("العميل")).toBeTruthy();
    const localizedAmount = screen.getByText(
      (_text, element) =>
        element?.tagName === "BDI" && element.textContent?.includes("1,200.00") === true,
    );
    expect(localizedAmount.textContent).toMatch(/[0-9]/);
    expect(localizedAmount.textContent).not.toMatch(/[٠-٩۰-۹]/);
  });

  it("shows an authentication-required state when no bearer token is available", async () => {
    dashboardApiMocks.getAccessToken.mockReturnValue(null);
    dashboardApiMocks.fetchExecutiveDashboard.mockRejectedValue(new DashboardAuthError());

    renderDashboard();

    expect(await screen.findByText("Sign in to view the executive dashboard")).toBeTruthy();
  });

  it("translates the Over 90 aging bucket in both locales", async () => {
    const data = dashboardData();
    data.aging.buckets = [
      { key: "Over 90", lower_day: 91, upper_day: null, total: "300.00", disputed: "0" },
    ];
    dashboardApiMocks.fetchExecutiveDashboard.mockResolvedValue(data);

    renderDashboard();

    expect(await screen.findByText("Over 90 days overdue")).toBeTruthy();
    expect(screen.queryByText("Over 90")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Switch language to Arabic" }));
    expect(await screen.findByText("متأخر لأكثر من 90 يومًا")).toBeTruthy();
  });
});
