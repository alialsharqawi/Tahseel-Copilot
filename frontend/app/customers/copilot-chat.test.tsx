import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LocaleProvider } from "../i18n/locale-provider";
import { CopilotChat } from "./copilot-chat";

const { mockRefreshSession } = vi.hoisted(() => ({
  mockRefreshSession: vi.fn(),
}));

vi.mock("../components/auth-provider", () => ({
  useAuth: () => ({
    status: "authenticated",
    user: { id: "user-1", role: "collector", name: "Collector One" },
    refreshSession: mockRefreshSession,
  }),
}));

const customerId = "62a0b0c1-3a4b-4c5d-8e9f-0123456789ab";
const conversationId = "11111111-1111-4111-8111-111111111111";
const csrfToken = "e".repeat(64);
const fetchMock = vi.fn<typeof fetch>();

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderChat() {
  return render(
    <LocaleProvider>
      <CopilotChat customerId={customerId} reportDate="2026-12-01" />
    </LocaleProvider>,
  );
}

beforeEach(() => {
  window.localStorage.clear();
  document.cookie = `tahseel_csrf_token=${csrfToken}; path=/`;
  fetchMock.mockReset();
  mockRefreshSession.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  document.cookie = "tahseel_csrf_token=; Max-Age=0; path=/";
  vi.unstubAllGlobals();
});

describe("CopilotChat", () => {
  it("loads threads, resumes a conversation with summary turns, and preserves conversation_id on follow-ups", async () => {
    const askBodies: Array<Record<string, unknown>> = [];
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === `/bff/customers/${customerId}/copilot/conversations`) {
        return Promise.resolve(
          jsonResponse([
            {
              id: conversationId,
              customer_id: customerId,
              created_at: "2026-12-01T09:00:00Z",
              message_count: 2,
              last_message_preview: "Previous inquiry",
            },
          ]),
        );
      }
      if (
        url ===
        `/bff/customers/${customerId}/copilot/conversations/${conversationId}`
      ) {
        return Promise.resolve(
          jsonResponse({
            id: conversationId,
            customer_id: customerId,
            created_at: "2026-12-01T09:00:00Z",
            messages: [
              {
                id: "m-0",
                role: "assistant",
                content: "Summary of earlier turns.",
                is_summary: true,
                created_at: "2026-12-01T09:01:00Z",
              },
              {
                id: "m-1",
                role: "user",
                content: "Draft a reminder",
                is_summary: false,
                created_at: "2026-12-01T09:02:00Z",
              },
            ],
          }),
        );
      }
      if (
        url === `/bff/customers/${customerId}/copilot/ask` &&
        init?.method === "POST"
      ) {
        askBodies.push(JSON.parse(String(init.body)) as Record<string, unknown>);
        return Promise.resolve(
          jsonResponse({
            answer: "Here is a softer Arabic reminder.",
            status: "completed",
            agent_run_id: "33333333-3333-4333-8333-333333333333",
            conversation_id: conversationId,
            tools_used: ["get_customer_invoices", "search_policy"],
            policy_citations: [
              { document: "Collection Policy", section: "3.1", page: 4 },
            ],
            memories_used: [
              { id: "n-1", text: "Customer requested a softer tone." },
            ],
            requires_human_review: true,
            no_relevant_policy_found: false,
          }),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderChat();

    const threadButton = await screen.findByRole("button", {
      name: /Previous inquiry/,
    });
    fireEvent.click(threadButton);

    expect(
      await screen.findByText(
        "Short-term summary of earlier turns in this conversation.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("Draft a reminder")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Ask the copilot"), {
      target: { value: "make the message softer" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    expect(
      await screen.findByText("Here is a softer Arabic reminder."),
    ).toBeTruthy();
    expect(screen.getByText("get_customer_invoices")).toBeTruthy();
    expect(screen.getByText("Collection Policy, 3.1, page 4")).toBeTruthy();
    expect(screen.getByText("Human review required")).toBeTruthy();
    expect(
      screen.getByText("Customer requested a softer tone."),
    ).toBeTruthy();
    expect(askBodies).toEqual([
      {
        query: "make the message softer",
        language: "English",
        report_date: "2026-12-01",
        conversation_id: conversationId,
      },
    ]);
  });

  it("shows honest status alerts and preserves typed input on 401", async () => {
    let askCount = 0;
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === `/bff/customers/${customerId}/copilot/conversations`) {
        return Promise.resolve(jsonResponse([]));
      }
      if (
        url === `/bff/customers/${customerId}/copilot/ask` &&
        init?.method === "POST"
      ) {
        askCount += 1;
        if (askCount === 1) {
          return Promise.resolve(
            jsonResponse({
              answer: "Approximate balance.",
              status: "unverified_numbers",
              agent_run_id: "44444444-4444-4444-8444-444444444444",
              conversation_id: conversationId,
              tools_used: [],
              policy_citations: [],
              memories_used: [],
              requires_human_review: false,
              no_relevant_policy_found: true,
            }),
          );
        }
        return Promise.resolve(jsonResponse({ detail: "Expired" }, 401));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderChat();

    const chip = await screen.findByRole("button", {
      name: "What should we do with this customer?",
    });
    fireEvent.click(chip);

    expect(
      await screen.findByText(
        "Some numbers could not be independently verified. Double-check amounts before acting.",
      ),
    ).toBeTruthy();
    expect(
      screen.getByText("No matching company policy was found for this question."),
    ).toBeTruthy();

    const textarea = screen.getByLabelText("Ask the copilot");
    fireEvent.change(textarea, {
      target: { value: "Keep my typed question" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    expect(
      await screen.findByText(
        "Your session has expired. Sign in again to continue.",
      ),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
    await waitFor(() => {
      expect(mockRefreshSession).toHaveBeenCalledWith({
        preserveOnUnauthorized: true,
      });
    });
    expect((textarea as HTMLTextAreaElement).value).toBe(
      "Keep my typed question",
    );
  });

  it("renders assistant Markdown headings, bold text, bullets, and code cleanly", async () => {
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === `/bff/customers/${customerId}/copilot/conversations`) {
        return Promise.resolve(jsonResponse([]));
      }
      if (
        url === `/bff/customers/${customerId}/copilot/ask` &&
        init?.method === "POST"
      ) {
        return Promise.resolve(
          jsonResponse({
            answer:
              "### الإجراء المقترح\n- **الإجراء**: `TALK_TO_SALES_REP`\n---\nيرجى التنسيق أولاً.",
            status: "completed",
            agent_run_id: "55555555-5555-4555-8555-555555555555",
            conversation_id: conversationId,
            tools_used: ["calculate_priority", "retrieve_policy"],
            policy_citations: [],
            memories_used: [],
            requires_human_review: false,
            no_relevant_policy_found: false,
          }),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderChat();
    const chip = await screen.findByRole("button", {
      name: "What should we do with this customer?",
    });
    fireEvent.click(chip);

    expect(
      await screen.findByRole("heading", { level: 4, name: "الإجراء المقترح" }),
    ).toBeTruthy();
    expect(screen.getByText("TALK_TO_SALES_REP").tagName).toBe("CODE");
    expect(screen.getByText("Priority & urgency")).toBeTruthy();
    expect(screen.getByText("Company policies")).toBeTruthy();
  });
});
