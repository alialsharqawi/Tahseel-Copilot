import { describe, expect, it } from "vitest";

import { parseCollectionQueue } from "./queue-data";

const item = {
  customer_id: "11111111-1111-4111-8111-111111111111",
  customer_name: "Synthetic Trading",
  tier: "regular",
  risk_score: 70,
  risk_level: "HIGH",
  overdue_exposure: "310000.00",
  max_days_overdue: 52,
  urgency_multiplier: "1.0",
  urgency_reasons: ["default"],
  priority: 100,
  suggested_action: "CALL",
  requires_manager_review: true,
};

const payload = { report_date: "2026-12-03", items: [item] };

describe("parseCollectionQueue", () => {
  it("accepts a valid queue and keeps the server order", () => {
    const second = { ...item, customer_id: "2", customer_name: "Second" };
    const parsed = parseCollectionQueue({
      ...payload,
      items: [item, second],
    });

    expect(parsed?.report_date).toBe("2026-12-03");
    expect(parsed?.items.map((entry) => entry.customer_name)).toEqual([
      "Synthetic Trading",
      "Second",
    ]);
    expect(parsed?.items[0]).toMatchObject({
      risk_level: "HIGH",
      risk_score: 70,
      overdue_exposure: "310000.00",
      urgency_multiplier: "1.0",
      urgency_reasons: ["default"],
      priority: 100,
      requires_manager_review: true,
    });
  });

  it.each([
    ["1.0", ["default"]],
    ["1.5", ["promise_due_soon"]],
    ["2.0", ["broken_promise_recent"]],
  ])("preserves urgency %s and its reasons", (multiplier, reasons) => {
    const parsed = parseCollectionQueue({
      ...payload,
      items: [{ ...item, urgency_multiplier: multiplier, urgency_reasons: reasons }],
    });

    expect(parsed?.items[0]).toMatchObject({
      urgency_multiplier: multiplier,
      urgency_reasons: reasons,
    });
  });

  it("accepts an empty queue", () => {
    expect(parseCollectionQueue({ ...payload, items: [] })?.items).toEqual([]);
  });

  it.each([
    ["a non-object", null],
    ["a missing items array", { report_date: "2026-12-03" }],
    ["an invalid report date", { ...payload, report_date: "2026-13-40" }],
    ["a non-array items value", { ...payload, items: {} }],
  ])("rejects %s", (_name, value) => {
    expect(parseCollectionQueue(value)).toBeNull();
  });

  it.each([
    ["an unknown risk level", { risk_level: "EXTREME" }],
    ["an unknown suggested action", { suggested_action: "SUE" }],
    ["an unknown tier", { tier: "vip" }],
    ["a risk score above 100", { risk_score: 101 }],
    ["a fractional priority", { priority: 9.5 }],
    ["a numeric exposure", { overdue_exposure: 310000 }],
    ["a negative exposure", { overdue_exposure: "-1.00" }],
    ["a numeric urgency multiplier", { urgency_multiplier: 1.5 }],
    ["a zero urgency multiplier", { urgency_multiplier: "0.0" }],
    ["an unknown urgency reason", { urgency_reasons: ["not_a_reason"] }],
    ["a missing urgency reason list", { urgency_reasons: undefined }],
    ["zero days overdue", { max_days_overdue: 0 }],
    ["a missing manager-review flag", { requires_manager_review: "yes" }],
    ["an empty customer name", { customer_name: "" }],
    ["a numeric credit balance", { credit_balance: 500 }],
    ["a negative credit balance", { credit_balance: "-10.00" }],
    ["an unexpected item field", { unrecognized: true }],
  ])("rejects the whole queue for %s", (_name, override) => {
    expect(
      parseCollectionQueue({ ...payload, items: [item, { ...item, ...override }] }),
    ).toBeNull();
  });

  it("accepts and preserves optional credit_balance on queue items", () => {
    const parsed = parseCollectionQueue({
      ...payload,
      items: [{ ...item, credit_balance: "10000.00" }],
    });
    expect(parsed).not.toBeNull();
    expect(parsed?.items[0].credit_balance).toBe("10000.00");
  });

  it("rejects unexpected top-level fields", () => {
    expect(parseCollectionQueue({ ...payload, unexpected: true })).toBeNull();
  });
});
