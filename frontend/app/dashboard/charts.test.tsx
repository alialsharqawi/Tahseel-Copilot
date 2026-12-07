import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import {
  AgingBarChart,
  ExpectedCashRangeBar,
  RiskDistributionChart,
} from "./charts";

afterEach(() => {
  cleanup();
});

describe("Executive dashboard SVG charts", () => {
  it("renders AgingBarChart with HTML bucket headers and compact SVG bars with disputed overlay", () => {
    const { container } = render(
      <AgingBarChart
        buckets={[
          { key: "Current", label: "Current", total: "1000.00", disputed: "0.00" },
          {
            key: "1-30",
            label: "1–30 days overdue",
            total: "500.00",
            disputed: "200.00",
          },
          {
            key: "Over 90",
            label: "Over 90 days overdue",
            total: "0.00",
            disputed: "0.00",
          },
        ]}
        currency="EGP"
        ariaLabel="Aging breakdown chart"
        totalLegend="Outstanding (non-disputed)"
        disputedLegend="Disputed (included in total)"
      />,
    );

    const chart = screen.getByRole("img", { name: "Aging breakdown chart" });
    expect(chart).toBeTruthy();
    expect(container.querySelectorAll(".aging-bar-row")).toHaveLength(3);
    expect(container.querySelectorAll("svg.aging-bar-svg")).toHaveLength(3);
    expect(container.querySelector("svg text")).toBeNull();
    expect(screen.getByText("Outstanding (non-disputed)")).toBeTruthy();
    expect(screen.getByText("Disputed (included in total)")).toBeTruthy();
    // Disputed stripe pattern defined and applied inside the 1-30 bucket bar
    const pattern = container.querySelector("pattern");
    expect(pattern).not.toBeNull();
    const disputedBar = container.querySelector('rect[stroke="#b45309"]');
    expect(disputedBar).not.toBeNull();
    expect(Number(disputedBar?.getAttribute("width"))).toBeGreaterThan(0);
  });

  it("renders AgingBarChart RTL bars anchored to end edge with BiDi-isolated Arabic currency headers", () => {
    const { container } = render(
      <AgingBarChart
        buckets={[
          {
            key: "1-30",
            label: "1–30 يومًا من التأخير",
            total: "500.00",
            disputed: "100.00",
          },
        ]}
        currency="ج.م."
        ariaLabel="رسم بياني لأعمار المستحقات"
        totalLegend="مستحق"
        disputedLegend="متنازع عليه"
        rtl
      />,
    );

    const header = container.querySelector(".aging-bar-row-header");
    expect(header?.textContent).toContain("1–30 يومًا من التأخير");
    expect(header?.textContent).toContain("\u2066500.00\u2069 ج.م.");
    expect(header?.textContent).toContain("\u2066100.00\u2069 ج.م.");
    const disputedBar = container.querySelector('rect[stroke="#b45309"]');
    expect(Number(disputedBar?.getAttribute("x"))).toBeGreaterThan(0);
  });

  it("renders RiskDistributionChart with stacked segments and tier breakdown", () => {
    const { container } = render(
      <RiskDistributionChart
        tiers={[
          {
            key: "critical",
            label: "Critical",
            count: 1,
            accountsLabel: "1 accounts",
            exposure: "400.00",
          },
          {
            key: "high",
            label: "High",
            count: 2,
            accountsLabel: "2 accounts",
            exposure: "300.00",
          },
          {
            key: "medium",
            label: "Medium",
            count: 3,
            accountsLabel: "3 accounts",
            exposure: "200.00",
          },
          {
            key: "low",
            label: "Low",
            count: 4,
            accountsLabel: "4 accounts",
            exposure: "100.00",
          },
        ]}
        currency="EGP"
        ariaLabel="Risk distribution chart"
      />,
    );

    expect(
      screen.getByRole("img", { name: "Risk distribution chart" }),
    ).toBeTruthy();
    expect(screen.getByText("Critical")).toBeTruthy();
    expect(screen.getByText("4 accounts")).toBeTruthy();
    expect(screen.getByLabelText("EGP 400.00")).toBeTruthy();
    // 1 track rect + 4 non-zero tier segment rects = 5 rects
    expect(container.querySelectorAll("svg rect")).toHaveLength(5);
  });

  it("renders ExpectedCashRangeBar with diamond expected marker in LTR and RTL", () => {
    const { container, rerender } = render(
      <ExpectedCashRangeBar
        low="100.00"
        expected="175.00"
        high="200.00"
        lowLabel="Low"
        expectedLabel="Expected"
        highLabel="High"
        ariaLabel="Expected cash range"
      />,
    );

    expect(screen.getByRole("img", { name: "Expected cash range" })).toBeTruthy();
    const ltrPolygon = container.querySelector("polygon")?.getAttribute("points");
    expect(ltrPolygon).toBeTruthy();

    rerender(
      <ExpectedCashRangeBar
        low="100.00"
        expected="175.00"
        high="200.00"
        lowLabel="الحد الأدنى"
        expectedLabel="المتوقع"
        highLabel="الحد الأعلى"
        ariaLabel="نطاق النقد المتوقع"
        rtl
      />,
    );

    const rtlPolygon = container.querySelector("polygon")?.getAttribute("points");
    expect(rtlPolygon).toBeTruthy();
    expect(rtlPolygon).not.toBe(ltrPolygon);
  });
});
