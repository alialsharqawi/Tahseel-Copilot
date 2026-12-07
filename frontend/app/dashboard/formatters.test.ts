import { describe, expect, it } from "vitest";

import {
  formatMoneyCompact,
  formatPercentage,
  formatWholeDecimal,
} from "./formatters";

describe("dashboard decimal formatters", () => {
  it.each([
    ["0", "EGP 0.00"],
    ["0.005", "EGP 0.01"],
    ["12.345", "EGP 12.35"],
    ["-0.005", "EGP -0.01"],
    ["-0.001", "EGP 0.00"],
    ["999.999", "EGP 1000.00"],
    ["1000", "EGP 1.0K"],
    ["999949.99", "EGP 999.9K"],
    ["999999.9", "EGP 1.0M"],
    ["999999.99", "EGP 1.0M"],
    ["1000000.05", "EGP 1.0M"],
    ["999999999.99", "EGP 1.0B"],
    ["-1234.56", "EGP -1.2K"],
    ["9007199254740993.05", "EGP 9007.2T"],
  ])("formats exact money %s as %s", (value, expected) => {
    expect(formatMoneyCompact(value, "EGP")).toBe(expected);
  });

  it.each([
    ["500.00", "\u2066500.00\u2069 ج.م."],
    ["310000.00", "\u2066310.0K\u2069 ج.م."],
    ["198500000.00", "\u2066198.5M\u2069 ج.م."],
    ["-1234.56", "\u2066-1.2K\u2069 ج.م."],
  ])("isolates compact numeric suffix for Arabic currency %s as %s", (value, expected) => {
    expect(formatMoneyCompact(value, "ج.م.")).toBe(expected);
  });

  it.each([
    ["0", "0%"],
    ["0.375", "37.5%"],
    ["0.3756", "37.6%"],
    ["0.7049855044748016138551298826", "70.5%"],
    ["1", "100%"],
    ["-0.125", "-12.5%"],
    ["0.000001", "0.0001%"],
    ["12345678901234567890.123", "1234567890123456789012.3%"],
  ])("formats readable percentage %s as %s", (value, expected) => {
    expect(formatPercentage(value)).toBe(expected);
  });

  it("uses the established unavailable label for a missing percentage", () => {
    expect(formatPercentage(null)).toBeNull();
  });

  it.each([
    ["12.4", "12"],
    ["12.9", "13"],
    ["38.9", "39"],
    ["-2.5", "-3"],
    ["-0.9", "-1"],
    ["-0.4", "0"],
    ["999999999999999999999.9", "1000000000000000000000"],
  ])("rounds decimal day values half-up without number conversion", (value, expected) => {
    expect(formatWholeDecimal(value)).toBe(expected);
  });
});
