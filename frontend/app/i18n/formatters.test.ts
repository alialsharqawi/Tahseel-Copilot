// @vitest-environment node

import { describe, expect, it } from "vitest";

import {
  formatCurrency,
  formatDate,
  formatDateTime,
  formatExactCurrency,
  formatNumber,
} from "./formatters";

describe("locale formatters", () => {
  it("uses Western digits for Arabic numbers, dates, and EGP currency", () => {
    const formattedValues = [
      formatNumber(1234567.89, "ar"),
      formatDate(new Date("2026-01-02T00:00:00.000Z"), "ar"),
      formatDateTime(new Date("2026-01-02T12:30:00.000Z"), "ar"),
      formatCurrency(310000, "ar"),
    ];

    for (const formattedValue of formattedValues) {
      expect(formattedValue).toMatch(/[0-9]/);
      expect(formattedValue).not.toMatch(/[\u0660-\u0669\u06f0-\u06f9]/);
    }
  });

  it("uses Intl locale formatting for numbers, dates, and EGP", () => {
    expect(formatNumber(1234567.89, "en")).toBe(
      new Intl.NumberFormat("en-EG", { numberingSystem: "latn" }).format(1234567.89),
    );
    expect(formatDate(new Date("2026-01-02T00:00:00.000Z"), "ar")).toBe(
      new Intl.DateTimeFormat("ar-EG", {
        numberingSystem: "latn",
        dateStyle: "medium",
      }).format(new Date("2026-01-02T00:00:00.000Z")),
    );
    expect(
      formatDateTime(new Date("2026-01-02T12:30:00.000Z"), "en"),
    ).toBe(
      new Intl.DateTimeFormat("en-EG", {
        numberingSystem: "latn",
        dateStyle: "medium",
        timeStyle: "short",
      }).format(new Date("2026-01-02T12:30:00.000Z")),
    );
    expect(formatCurrency(310000, "ar")).toBe(
      new Intl.NumberFormat("ar-EG", {
        numberingSystem: "latn",
        style: "currency",
        currency: "EGP",
      }).format(310000),
    );
  });

  it("formats arbitrary-precision decimal strings as EGP without Number precision loss", () => {
    expect(formatExactCurrency("750.00", "en")).toBe(formatCurrency(750, "en"));
    expect(formatExactCurrency("649683.35", "en")).toBe(
      formatCurrency(649683.35, "en"),
    );
    expect(formatExactCurrency("12.345", "en")).toBe(formatCurrency(12.35, "en"));
    expect(formatExactCurrency("-0.001", "en")).toBe(formatCurrency(0, "en"));

    const largeExactEn = formatExactCurrency("9007199254740993.05", "en");
    expect(largeExactEn).toContain("9,007,199,254,740,993.05");

    const largeExactAr = formatExactCurrency("9007199254740993.05", "ar");
    expect(largeExactAr).toContain("9,007,199,254,740,993.05");
    expect(largeExactAr).not.toMatch(/[\u0660-\u0669\u06f0-\u06f9]/);
  });
});
