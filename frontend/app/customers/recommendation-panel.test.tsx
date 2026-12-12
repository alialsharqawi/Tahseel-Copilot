import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LocaleProvider } from "../i18n/locale-provider";
import { RecommendationPanel } from "./recommendation-panel";

const { mockRole, mockRefreshSession } = vi.hoisted(() => ({
  mockRole: { value: "finance_manager" },
  mockRefreshSession: vi.fn(),
}));

vi.mock("../components/auth-provider", () => ({
  useAuth: () => ({
    status: "authenticated",
    user: {
      id: "c7444fd9-912c-4a56-9330-a3b6b323a893",
      role: mockRole.value,
    },
    refreshSession: mockRefreshSession,
  }),
}));

const customerId = "62a0b0c1-3a4b-4c5d-8e9f-0123456789ab";
const invoiceId = "472ce490-3471-4f5f-87fd-76a519639e59";
const recommendationId = "c7912eb6-5f87-4a56-a9c2-30c3c0cc2ce3";
const csrfToken = "a".repeat(64);
const fetchMock = vi.fn<typeof fetch>();

const recommendation = {
  id: recommendationId,
  tenant_id: "9f1d7b49-9e82-4c59-a586-793c858b00c8",
  customer_id: customerId,
  agent_run_id: "f142bf27-c404-47c7-b34d-916407bd1e7a",
  action: "CALL",
  reasons: ["Invoice INV-1001 is overdue."],
  citations: [{ document: "Credit policy", section: "4.2" }],
  requires_manager_review: false,
  status: "pending",
  decided_by: null,
  decided_at: null,
  decision_reason: null,
  created_at: "2026-12-04T10:00:00Z",
  drafts: [],
};

const linkedRecommendation = {
  ...recommendation,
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

const invoiceState = {
  status: "loaded" as const,
  data: {
    invoices: [
      {
        id: invoiceId,
        invoice_number: "INV-1001",
        amount: "1000.00",
        paid_amount: "250.00",
        balance: "750.00",
        due_date: "2026-11-20",
        status: "open" as const,
        days_overdue: 12,
      },
      {
        id: "07cf9300-a5be-4638-96aa-95afaf61ab65",
        invoice_number: "INV-1002",
        amount: "300.00",
        paid_amount: "0.00",
        balance: "300.00",
        due_date: "2026-11-21",
        status: "disputed" as const,
        days_overdue: 13,
      },
    ],
  },
};

const generatedDraft = {
  customer_id: customerId,
  invoice_id: invoiceId,
  invoice_number: "INV-1001",
  tone: "friendly",
  tone_source: "requested",
  draft: "يرجى مراجعة الفاتورة INV-1001.",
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

function queueResponse(suggestedAction = "CALL") {
  return {
    report_date: "2026-12-04",
    items: [
      {
        customer_id: customerId,
        customer_name: "Example Customer",
        tier: "regular",
        risk_score: 40,
        risk_level: "MEDIUM",
        overdue_exposure: "750.00",
        max_days_overdue: 12,
        urgency_multiplier: "1.2",
        urgency_reasons: ["follow_up_overdue"],
        priority: 40,
        suggested_action: suggestedAction,
        requires_manager_review: false,
      },
    ],
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPanel(invoices = invoiceState) {
  return render(
    <LocaleProvider>
      <RecommendationPanel
        customerId={customerId}
        invoiceState={invoices}
      />
    </LocaleProvider>,
  );
}

function installResponses(
  recommendations: unknown = [recommendation],
  actionStatus = 200,
  suggestedAction = "CALL",
) {
  fetchMock.mockImplementation((input, init) => {
    const url = String(input);
    if (url === "/bff/collection/recommendations") {
      return Promise.resolve(jsonResponse(recommendations));
    }
    if (url === "/bff/collection/queue") {
      return Promise.resolve(jsonResponse(queueResponse(suggestedAction)));
    }
    if (
      url ===
        `/bff/collection/recommendations/${recommendationId}/approve` &&
      init?.method === "POST"
    ) {
      if (actionStatus !== 200) {
        return Promise.resolve(jsonResponse({ detail: "Decision failed" }, actionStatus));
      }
      const body =
        typeof init.body === "string" ? JSON.parse(init.body) as Record<string, unknown> : {};
      return Promise.resolve(
        jsonResponse({
          ...(body.edited_text
            ? {
                ...linkedRecommendation,
                status: "edited",
                decision_reason: body.reason,
                drafts: [
                  {
                    ...linkedRecommendation.drafts[0],
                    edited_text: body.edited_text,
                    edit_reason: body.reason,
                  },
                ],
              }
            : {
                ...recommendation,
                status: "approved",
                decision_reason: null,
              }),
        }),
      );
    }
    if (
      url ===
        `/bff/collection/recommendations/${recommendationId}/reject` &&
      init?.method === "POST"
    ) {
      if (actionStatus !== 200) {
        return Promise.resolve(jsonResponse({ detail: "Decision failed" }, actionStatus));
      }
      const body =
        typeof init.body === "string" ? JSON.parse(init.body) as Record<string, unknown> : {};
      return Promise.resolve(
        jsonResponse({
          ...recommendation,
          status: "rejected",
          decision_reason: body.reason,
        }),
      );
    }
    if (
      url === `/bff/customers/${customerId}/drafts` &&
      init?.method === "POST"
    ) {
      return Promise.resolve(
        actionStatus === 200
          ? jsonResponse(generatedDraft)
          : jsonResponse({ detail: "Draft failed" }, actionStatus),
      );
    }
    return Promise.reject(new Error(`Unexpected request: ${url}`));
  });
}

beforeEach(() => {
  window.localStorage.clear();
  document.cookie = `tahseel_csrf_token=${csrfToken}; path=/`;
  mockRole.value = "finance_manager";
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  document.cookie = "tahseel_csrf_token=; Max-Age=0; path=/";
  vi.unstubAllGlobals();
});

describe("customer AI recommendation panel", () => {
  it("shows both matching actions without a difference explanation", async () => {
    installResponses();
    renderPanel();

    const comparison = await screen.findByRole("region", {
      name: "Action comparison",
    });
    expect(within(comparison).getByText("AI recommendation")).toBeTruthy();
    expect(within(comparison).getByText("Rule-based suggested action")).toBeTruthy();
    expect(within(comparison).getAllByText("Call")).toHaveLength(2);
    expect(
      screen.queryByText("These actions differ."),
    ).toBeNull();
  });

  it("explains differing actions using both recommendation and queue reasons", async () => {
    installResponses([recommendation], 200, "WAIT");
    renderPanel();

    expect(await screen.findByText("These actions differ.")).toBeTruthy();
    expect(
      screen.getByText(
        "The AI recommendation is explained by its reasons and evidence; the queue action is based on its urgency rules. Compare both explanations before deciding.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("Reasons for the AI recommendation")).toBeTruthy();
    expect(screen.getByText("Invoice INV-1001 is overdue.")).toBeTruthy();
    expect(screen.getByText("Reasons behind the queue action")).toBeTruthy();
    expect(screen.getByText("Follow-up overdue")).toBeTruthy();
  });

  it("filters recommendations by the profile customer and shows truthful evidence states", async () => {
    installResponses([
      recommendation,
      {
        ...recommendation,
        id: "93f7b685-e428-492f-905f-0fb228e4e6d0",
        customer_id: "8d98327f-c346-4cd7-8733-73bb2dd26d28",
        reasons: ["Another customer's reason"],
      },
    ]);

    renderPanel();

    expect(
      await screen.findByText("Invoice INV-1001 is overdue."),
    ).toBeTruthy();
    expect(screen.queryByText("Another customer's reason")).toBeNull();
    expect(
      screen.getByText("Credit policy, 4.2"),
    ).toBeTruthy();
    expect(
      screen.getByText(
        "The API returned citation metadata but no evidence passage text.",
      ),
    ).toBeTruthy();
    expect(
      screen.getByText(
        "The API does not return recommendation-specific memory usage. Customer notes are not proof that this recommendation used them.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("INV-1002")).toBeTruthy();
    expect(screen.getByText("No relevant policy")).toBeTruthy();
    expect(
      screen.getAllByText(
        "The current API does not provide enough data to confirm this condition.",
      ),
    ).toHaveLength(3);
  });

  it("shows loading, empty, and unavailable recommendation states", async () => {
    let resolveList!: (response: Response) => void;
    fetchMock.mockImplementation((input) => {
      if (String(input) === "/bff/collection/recommendations") {
        return new Promise((resolve) => {
          resolveList = resolve;
        });
      }
      return Promise.reject(new Error(`Unexpected request: ${String(input)}`));
    });

    const { unmount } = renderPanel();
    expect(await screen.findByText("Loading recommendations...")).toBeTruthy();
    resolveList(jsonResponse([]));
    expect(
      await screen.findByText(
        "No recommendations are available for this customer.",
      ),
    ).toBeTruthy();
    unmount();

    installResponses([], 503);
    fetchMock.mockImplementation(() =>
      Promise.resolve(jsonResponse({ detail: "Unavailable" }, 503)),
    );
    renderPanel();
    expect(
      await screen.findByText(
        "Recommendation data or the draft service is unavailable or could not be validated. No successful result is shown.",
      ),
    ).toBeTruthy();
  });

  it("approves a pending recommendation and reports that no message was sent", async () => {
    installResponses([recommendation]);
    renderPanel();

    fireEvent.click(await screen.findByRole("button", { name: "Approve" }));

    expect(
      await screen.findByText(
        "Recommendation approved. No message was sent.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("Approved")).toBeTruthy();
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) =>
          String(url) ===
            `/bff/collection/recommendations/${recommendationId}/approve` &&
          init?.method === "POST" &&
          init.body === "{}",
      ),
    ).toBe(true);
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  });

  it("edits only a linked draft and requires a reason", async () => {
    installResponses([linkedRecommendation]);
    renderPanel();

    fireEvent.click(
      await screen.findByRole("button", { name: "Edit linked draft" }),
    );
    fireEvent.change(screen.getByLabelText("Edited Arabic message"), {
      target: { value: "رسالة معدّلة" },
    });
    fireEvent.change(screen.getByLabelText("Reason for edit"), {
      target: { value: "Clarify the request" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save edit" }));

    expect(
      await screen.findByText("Edited recommendation saved. No message was sent."),
    ).toBeTruthy();
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) =>
          String(url) ===
            `/bff/collection/recommendations/${recommendationId}/approve` &&
          init?.method === "POST" &&
          init.body ===
            JSON.stringify({
              edited_text: "رسالة معدّلة",
              reason: "Clarify the request",
            }),
      ),
    ).toBe(true);
  });

  it("moves focus into edit and restores it to the trigger on cancel", async () => {
    installResponses([linkedRecommendation]);
    renderPanel();

    const editButton = await screen.findByRole("button", {
    name: "Edit linked draft",
    });
    fireEvent.click(editButton);

    const editField = screen.getByLabelText("Edited Arabic message");
    await waitFor(() => expect(document.activeElement).toBe(editField));
    expect(editButton.isConnected).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(document.activeElement).toBe(editButton));
  });

  it("requires a rejection reason and rejects with the entered reason", async () => {
    installResponses([recommendation]);
    renderPanel();

    fireEvent.click(await screen.findByRole("button", { name: "Reject" }));
    fireEvent.change(screen.getByLabelText("Reason for rejection"), {
      target: { value: " " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Confirm rejection" }));
    expect(
      await screen.findByText("Enter a reason before rejecting this recommendation."),
    ).toBeTruthy();
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) =>
          String(url).endsWith("/reject") && init?.method === "POST",
      ),
    ).toBe(false);

    fireEvent.change(screen.getByLabelText("Reason for rejection"), {
      target: { value: "Invoice is disputed" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Confirm rejection" }));
    expect(await screen.findByText("Recommendation rejected.")).toBeTruthy();
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) =>
          String(url).endsWith("/reject") &&
          init?.method === "POST" &&
          init.body === JSON.stringify({ reason: "Invoice is disputed" }),
      ),
    ).toBe(true);
  });

  it("moves focus into rejection and restores it to the trigger on cancel", async () => {
    installResponses([recommendation]);
    renderPanel();

    const rejectButton = await screen.findByRole("button", { name: "Reject" });
    fireEvent.click(rejectButton);

    const reasonField = screen.getByLabelText("Reason for rejection");
    await waitFor(() => expect(document.activeElement).toBe(reasonField));

    const confirmRejectButton = screen.getByRole("button", {
      name: "Confirm rejection",
    });
    const cancelRejectButton = screen.getByRole("button", { name: "Cancel" });
    expect(confirmRejectButton.classList.contains("btn-danger")).toBe(true);
    expect(cancelRejectButton.classList.contains("btn-secondary")).toBe(true);
    expect(cancelRejectButton.classList.contains("btn-danger")).toBe(false);

    fireEvent.click(cancelRejectButton);
    await waitFor(() => expect(document.activeElement).toBe(rejectButton));
  });

  it.each([
    [403, "Your account is not permitted to view or decide on this recommendation."],
    [404, "This recommendation or invoice is no longer available. Refresh and check the customer record."],
    [409, "This recommendation already has a decision or changed. Refresh its current status; no new decision was saved."],
    [422, "The request was rejected. Check the required text and try again."],
    [502, "Recommendation data or the draft service is unavailable or could not be validated. No successful result is shown."],
    [503, "Recommendation data or the draft service is unavailable or could not be validated. No successful result is shown."],
  ])("shows an honest error for backend decision status %i", async (status, message) => {
    installResponses([recommendation], status);
    renderPanel();

    fireEvent.click(await screen.findByRole("button", { name: "Approve" }));

    expect((await screen.findByRole("alert")).textContent).toContain(message);
    expect(screen.getByText("Pending")).toBeTruthy();
    expect(screen.queryByText("Recommendation approved. No message was sent.")).toBeNull();
  });

  it("generates a separate draft with a supported tone and shows returned citations", async () => {
    installResponses([recommendation]);
    renderPanel();

    fireEvent.click(
      await screen.findByRole("button", { name: "Custom standalone draft" }),
    );
    fireEvent.change(await screen.findByLabelText("Tone"), {
      target: { value: "friendly" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Generate draft" }));

    expect(
      await screen.findByText("يرجى مراجعة الفاتورة INV-1001."),
    ).toBeTruthy();
    expect(screen.getByText("Collection policy, 2.1")).toBeTruthy();
    expect(
      screen.getAllByText(
        "The API returned citation metadata but no evidence passage text.",
      ).length,
    ).toBeGreaterThan(0);
    expect(
      screen.getAllByText(
        "This draft is generated separately and is not saved or linked to a recommendation.",
      ),
    ).toHaveLength(2);
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) =>
          String(url) === `/bff/customers/${customerId}/drafts` &&
          init?.method === "POST" &&
          init.body === JSON.stringify({ invoice_id: invoiceId, tone: "friendly" }),
      ),
    ).toBe(true);
  });

  it("explains that a 409 draft failure produced no draft", async () => {
    installResponses([recommendation], 409);
    renderPanel();

    fireEvent.click(
      await screen.findByRole("button", { name: "Custom standalone draft" }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Generate draft" }));

    expect(
      await screen.findByText(
        "This invoice is not eligible for draft generation. It must be open with a positive balance. No draft was generated.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText("يرجى مراجعة الفاتورة INV-1001.")).toBeNull();
  });

  it("does not offer edit for a recommendation without a linked draft", async () => {
    installResponses([recommendation]);
    renderPanel();

    expect(
      await screen.findByText(
        "Editing is unavailable because this recommendation has no linked draft. A separately generated draft is not linked automatically.",
      ),
    ).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Edit linked draft" }),
    ).toBeNull();
  });

  it("does not offer decisions for a flagged recommendation to a Collector", async () => {
    mockRole.value = "collector";
    installResponses([{ ...recommendation, requires_manager_review: true }]);
    renderPanel();

    expect(
      await screen.findByText(
        "Only a Finance Manager or Owner can decide on a flagged recommendation. The server enforces this permission.",
      ),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
  });

  it("renders correctly in Arabic RTL", async () => {
    installResponses([linkedRecommendation]);
    window.localStorage.setItem("tahseel-locale", "ar");
    renderPanel();

    expect(
      await screen.findByRole("heading", {
        name: "توصية الذكاء الاصطناعي",
      }),
    ).toBeTruthy();
    await waitFor(() => {
      expect(document.documentElement.dir).toBe("rtl");
    });
    expect(screen.getByText("رسالة أصلية")).toBeTruthy();
  });

  it("generates an AI recommendation, shows live FR-33 guardrails, passages, memories, and notifies queue resolution", async () => {
    const onQueueResolved = vi.fn();
    const enrichedRecommendation = {
      ...linkedRecommendation,
      id: "88888888-8888-4888-8888-888888888888",
      policy_passages: [
        {
          document: "Credit Policy",
          section: "5.1",
          content: "Escalate strategic accounts after 30 days.",
        },
      ],
      memories_used: [
        {
          id: "m-1",
          text: "Client promised transfer by Thursday.",
        },
      ],
      no_relevant_policy_found: false,
      conflicting_policies: true,
      has_disputed_invoices: true,
      reminder_cap_reached: true,
    };

    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === "/bff/collection/recommendations") {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === "/bff/collection/queue") {
        return Promise.resolve(jsonResponse(queueResponse("CALL")));
      }
      if (
        url === `/bff/customers/${customerId}/recommendations/generate` &&
        init?.method === "POST"
      ) {
        return Promise.resolve(jsonResponse(enrichedRecommendation, 201));
      }
      if (
        url === `/bff/customers/${customerId}/drafts` &&
        init?.method === "POST"
      ) {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>;
        if (!body.override_reminder_cap) {
          return Promise.resolve(
            jsonResponse({ detail: "Weekly reminder cap reached." }, 409),
          );
        }
        return Promise.resolve(
          jsonResponse({
            ...generatedDraft,
            reminder_cap_reached: true,
            reminder_cap_overridden: true,
          }),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    render(
      <LocaleProvider>
        <RecommendationPanel
          customerId={customerId}
          invoiceState={invoiceState}
          onQueueResolved={onQueueResolved}
        />
      </LocaleProvider>,
    );

    await waitFor(() => {
      expect(onQueueResolved).toHaveBeenCalledWith(
        expect.objectContaining({
          rank: 1,
          nextCustomerId: null,
        }),
      );
    });

    fireEvent.click(
      screen.getByRole("button", { name: "Generate AI recommendation" }),
    );

    expect(
      await screen.findByText(
        "AI recommendation generated and added for review. No message was sent.",
      ),
    ).toBeTruthy();
    expect(
      screen.getByText("Escalate strategic accounts after 30 days."),
    ).toBeTruthy();
    expect(
      screen.getByText("Client promised transfer by Thursday."),
    ).toBeTruthy();
    expect(screen.getByText("Matching policy found.")).toBeTruthy();
    expect(
      screen.getByText(
        "Conflicting policy clauses detected; manager review required.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("Weekly reminder cap reached.")).toBeTruthy();

    // Draft 409 triggers manager override flow inside modal
    fireEvent.click(
      screen.getByRole("button", { name: "Custom standalone draft" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Generate draft" }));
    const overrideButton = await screen.findByRole("button", {
      name: "Generate draft with manager override",
    });
    fireEvent.click(overrideButton);
    expect(
      await screen.findByText(
        "Generated using an explicit manager reminder-cap override.",
      ),
    ).toBeTruthy();
  });

  it("lets a manager convert an approved recommendation directly into a follow-up task", async () => {
    const approvedRec = {
      ...recommendation,
      status: "approved",
      decided_by: "c7444fd9-912c-4a56-9330-a3b6b323a893",
      decided_at: "2026-12-04T11:00:00Z",
    };
    const postedBodies: Array<Record<string, unknown>> = [];
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === "/bff/collection/recommendations") {
        return Promise.resolve(jsonResponse([approvedRec]));
      }
      if (url === "/bff/collection/queue") {
        return Promise.resolve(jsonResponse(queueResponse("CALL")));
      }
      if (url === "/bff/tasks" && init?.method === "POST") {
        postedBodies.push(JSON.parse(String(init.body)) as Record<string, unknown>);
        return Promise.resolve(
          jsonResponse({ id: "task-1", recommendation_id: recommendationId }, 201),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    render(
      <LocaleProvider>
        <RecommendationPanel customerId={customerId} invoiceState={invoiceState} />
      </LocaleProvider>,
    );

    const convertBtn = await screen.findByRole("button", {
      name: "Convert to follow-up task",
    });
    fireEvent.click(convertBtn);

    fireEvent.change(screen.getByLabelText("Due date"), {
      target: { value: "2026-12-20" },
    });
    fireEvent.change(screen.getByLabelText("Instructions for collector (optional)"), {
      target: { value: "Confirm transfer receipt" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create task" }));

    expect(
      await screen.findByText("Follow-up task created and assigned."),
    ).toBeTruthy();
    expect(
      screen
        .getByRole("link", { name: "View in collection tasks" })
        .getAttribute("href"),
    ).toBe("/queue?tab=tasks");
    expect(postedBodies).toEqual([
      {
        recommendation_id: recommendationId,
        due_at: "2026-12-20T17:00:00Z",
        notes: "Confirm transfer receipt",
      },
    ]);
  });
});
