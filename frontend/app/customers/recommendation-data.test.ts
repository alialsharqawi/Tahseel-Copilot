import { describe, expect, it } from "vitest";

import {
  parseGeneratedDraft,
  parseRecommendations,
} from "./recommendation-data";

const customerId = "62a0b0c1-3a4b-4c5d-8e9f-0123456789ab";
const invoiceId = "472ce490-3471-4f5f-87fd-76a519639e59";

const recommendation = {
  id: "c7912eb6-5f87-4a56-a9c2-30c3c0cc2ce3",
  tenant_id: "9f1d7b49-9e82-4c59-a586-793c858b00c8",
  customer_id: customerId,
  agent_run_id: "f142bf27-c404-47c7-b34d-916407bd1e7a",
  action: "CALL",
  reasons: ["Invoice is overdue"],
  citations: [{ document: "Credit policy", section: "4.2" }],
  requires_manager_review: false,
  status: "pending",
  decided_by: null,
  decided_at: null,
  decision_reason: null,
  created_at: "2026-12-04T10:00:00Z",
  drafts: [
    {
      id: "5824e70f-764d-43e8-8680-63128ec13a22",
      tone: "formal",
      original_text: "رسالة أصلية",
      edited_text: null,
      edit_reason: null,
      created_at: "2026-12-04T10:00:00Z",
    },
  ],
};

const generatedDraft = {
  customer_id: customerId,
  invoice_id: invoiceId,
  invoice_number: "INV-1001",
  tone: "friendly",
  tone_source: "requested",
  draft: "رسالة تحصيل",
  balance: "750.00",
  due_date: "2026-11-20",
  days_overdue: 12,
  report_date: "2026-12-04",
  policy_citations: [
    { document: "Collection policy", section: "2.1", page: null },
  ],
  policy_review_required: false,
  agent_run_id: "f142bf27-c404-47c7-b34d-916407bd1e7a",
};

describe("recommendation API response parsing", () => {
  it("accepts the recommendation and linked-draft response fields", () => {
    expect(parseRecommendations([recommendation])).toEqual([
      expect.objectContaining({
        customer_id: customerId,
        status: "pending",
        drafts: [
          expect.objectContaining({
            original_text: "رسالة أصلية",
            tone: "formal",
          }),
        ],
      }),
    ]);
  });

  it("rejects incomplete or unsupported recommendation payloads", () => {
    expect(parseRecommendations({ items: [] })).toBeNull();
    expect(
      parseRecommendations([{ ...recommendation, status: "sent" }]),
    ).toBeNull();
    expect(
      parseRecommendations([
        { ...recommendation, drafts: [{ ...recommendation.drafts[0], tone: "warm" }] },
      ]),
    ).toBeNull();
  });

  it("parses the exact draft response and rejects invented fields", () => {
    expect(parseGeneratedDraft(generatedDraft)).toEqual(generatedDraft);
    expect(
      parseGeneratedDraft({
        ...generatedDraft,
        policy_citations: [{ document: "Collection policy", section: null }],
      }),
    ).toBeNull();
    expect(
      parseGeneratedDraft({
        ...generatedDraft,
        due_date: "2026-02-31",
      }),
    ).toBeNull();
  });
});
