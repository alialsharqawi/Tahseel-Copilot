import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import CustomersPage from "./page";
import { AuthProvider } from "../../components/auth-provider";
import { LocaleProvider } from "../../i18n/locale-provider";

const user = {
  id: "user-123",
  tenant_id: "tenant-456",
  name: "Synthetic Collector",
  email: "collector@example.test",
  role: "COLLECTOR",
  created_at: "2026-12-01T10:00:00Z",
};
const customers = [
  { id: "123e4567-e89b-12d3-a456-426614174001", name: "Customer One" },
  { id: "123e4567-e89b-12d3-a456-426614174002", name: "Customer Two" },
];
const noteId = "223e4567-e89b-12d3-a456-426614174003";
const csrfToken = "a".repeat(64);
const fetchMock = vi.fn<typeof fetch>();
const { mockUsePathname, mockRouterReplace } = vi.hoisted(() => ({
  mockUsePathname: vi.fn(),
  mockRouterReplace: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: mockUsePathname,
  useRouter: () => ({ replace: mockRouterReplace }),
}));

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function answer(customerId: string, text: string) {
  return {
    answer: `Relevant customer notes:\n- ${text}`,
    status: "completed",
    agent_run_id: "323e4567-e89b-12d3-a456-426614174004",
    memories_used: [
      {
        id: noteId,
        customer_id: customerId,
        text,
        note_type: "collector",
        author_id: user.id,
        source: "ui",
        created_at: "2026-12-01T10:00:00Z",
        relevance: 0.9,
        is_recent: true,
        citation: { type: "customer_note", note_id: noteId },
      },
    ],
  };
}

function renderCustomersPage() {
  return render(
    <LocaleProvider>
      <AuthProvider>
        <CustomersPage />
      </AuthProvider>
    </LocaleProvider>,
  );
}

function mockAuthenticatedCustomers(list: unknown = customers) {
  fetchMock.mockImplementation((input) => {
    const url = String(input);
    if (url === "/bff/auth/me") {
      return Promise.resolve(jsonResponse({ user }));
    }
    if (url === "/bff/customers") {
      return Promise.resolve(jsonResponse(list));
    }
    return Promise.reject(new Error(`Unexpected request: ${url}`));
  });
}

beforeEach(() => {
  window.localStorage.clear();
  document.cookie = "tahseel_csrf_token=; Max-Age=0; path=/";
  document.cookie = `tahseel_csrf_token=${csrfToken}; path=/`;
  fetchMock.mockReset();
  mockUsePathname.mockReturnValue("/customers/recall");
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  document.cookie = "tahseel_csrf_token=; Max-Age=0; path=/";
  vi.unstubAllGlobals();
});

describe("CustomersPage", () => {
  it("shows loading and empty states", async () => {
    let resolveCustomers!: (response: Response) => void;
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ user }))
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveCustomers = resolve;
          }),
      );

    renderCustomersPage();

    expect(await screen.findByText("Loading your customers…")).toBeTruthy();
    await waitFor(() => expect(resolveCustomers).toBeTypeOf("function"));
    resolveCustomers(jsonResponse([]));
    expect(await screen.findByText("No accessible customers are available.")).toBeTruthy();
  });

  it("shows a customer-list error and retries successfully", async () => {
    let customerRequests = 0;
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") return Promise.resolve(jsonResponse({ user }));
      if (url === "/bff/customers") {
        customerRequests += 1;
        return Promise.resolve(
          customerRequests === 1
            ? jsonResponse({ detail: "Unavailable" }, 503)
            : jsonResponse(customers),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderCustomersPage();

    expect(await screen.findByText("Customers could not be loaded. Try again.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("option", { name: "Customer One" })).toBeTruthy();
  });

  it("asks the selected customer and displays only its valid cited memory", async () => {
    let askCount = 0;
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === "/bff/auth/me") return Promise.resolve(jsonResponse({ user }));
      if (url === "/bff/customers") {
        return Promise.resolve(jsonResponse(customers));
      }
      if (url === `/bff/customers/${customers[1].id}/agent/ask`) {
        askCount += 1;
        expect(JSON.parse(String(init?.body))).toEqual({
          query: "What did we agree?",
          language: askCount === 1 ? "English" : "Arabic",
        });
        expect(new Headers(init?.headers).get("X-CSRF-Token")).toBe(csrfToken);
        return Promise.resolve(
          jsonResponse(answer(customers[1].id, "Agreed to pay on Friday.")),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderCustomersPage();
    await screen.findByRole("option", { name: "Customer Two" });
    expect(screen.getByRole("main").getAttribute("dir")).toBe("ltr");
    fireEvent.change(screen.getByLabelText("Customer"), {
      target: { value: customers[1].id },
    });
    fireEvent.change(screen.getByLabelText("Ask about a previous agreement"), {
      target: { value: "What did we agree?" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask the agent" }));

    await waitFor(() => {
      expect(document.querySelector(".memory-answer-text")?.textContent).toContain(
        "Agreed to pay on Friday.",
      );
    });
    expect(document.querySelector(".memory-citation")?.textContent).toContain(noteId);
    expect(
      screen
        .getByRole("link", { name: `Customer note: ${noteId}` })
        .getAttribute("href"),
    ).toBe(`#note-${noteId}`);

    fireEvent.click(screen.getByRole("button", { name: "Switch language to Arabic" }));
    await waitFor(() => {
      expect(screen.getByRole("main").getAttribute("dir")).toBe("rtl");
      expect(screen.getByRole("main").getAttribute("lang")).toBe("ar");
    });
    expect(
      screen
        .getByRole("link", { name: `ملاحظة عميل: ${noteId}` })
        .getAttribute("href"),
    ).toBe(`#note-${noteId}`);
    expect(
      document.querySelector(".memory-sources time")?.textContent ?? "",
    ).not.toMatch(/[٠-٩]/);
    fireEvent.click(screen.getByRole("button", { name: "اسأل المساعد" }));
    await waitFor(() => expect(askCount).toBe(2));
  });

  it("ignores an in-flight answer after switching customers", async () => {
    let resolveFirst!: (response: Response) => void;
    let resolveSecond!: (response: Response) => void;
    const askSignals: AbortSignal[] = [];
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === "/bff/auth/me") return Promise.resolve(jsonResponse({ user }));
      if (url === "/bff/customers") return Promise.resolve(jsonResponse(customers));
      if (url.endsWith("/agent/ask")) {
        askSignals.push(init?.signal as AbortSignal);
        return new Promise((resolve) => {
          if (url.includes(customers[0].id)) resolveFirst = resolve;
          else resolveSecond = resolve;
        });
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderCustomersPage();
    await screen.findByRole("option", { name: "Customer Two" });
    fireEvent.change(screen.getByLabelText("Ask about a previous agreement"), {
      target: { value: "What did we agree?" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask the agent" }));

    fireEvent.change(screen.getByLabelText("Customer"), {
      target: { value: customers[1].id },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask the agent" }));
    expect(askSignals[0].aborted).toBe(true);

    resolveSecond(jsonResponse(answer(customers[1].id, "Customer Two note.")));
    await waitFor(() => {
      expect(document.querySelector(".memory-answer-text")?.textContent).toContain(
        "Customer Two note.",
      );
    });
    resolveFirst(jsonResponse(answer(customers[0].id, "Stale Customer One note.")));
    await waitFor(() => {
      expect(document.querySelector(".memory-answer-text")?.textContent).not.toContain(
        "Stale Customer One note.",
      );
    });
  });

  it("returns to the sign-in view after a customer request returns 401", async () => {
    let sessionRequests = 0;
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        sessionRequests += 1;
        return Promise.resolve(
          sessionRequests === 1
            ? jsonResponse({ user })
            : jsonResponse({ detail: "Unauthorized" }, 401),
        );
      }
      if (url === "/bff/customers") {
        return Promise.resolve(jsonResponse({ detail: "Unauthorized" }, 401));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderCustomersPage();

    expect(
      await screen.findByText("Sign in to view the executive dashboard."),
    ).toBeTruthy();
  });

  it("shows a clear authorization error when customer memory returns 403", async () => {
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") return Promise.resolve(jsonResponse({ user }));
      if (url === "/bff/customers") return Promise.resolve(jsonResponse(customers));
      if (url.endsWith("/agent/ask")) {
        return Promise.resolve(jsonResponse({ detail: "Forbidden" }, 403));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderCustomersPage();
    await screen.findByRole("option", { name: "Customer Two" });
    fireEvent.change(screen.getByLabelText("Ask about a previous agreement"), {
      target: { value: "What did we agree?" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask the agent" }));

    expect(await screen.findByText("You do not have access to this customer.")).toBeTruthy();
  });

  it.each(["customer", "note"])(
    "rejects citations for a different %s",
    async (invalidPart) => {
      mockAuthenticatedCustomers();
      const forged = answer(customers[0].id, "Forged citation content.");
      if (invalidPart === "customer") {
        forged.memories_used[0].customer_id = customers[1].id;
      } else {
        forged.memories_used[0].citation.note_id =
          "323e4567-e89b-12d3-a456-426614174005";
      }
      fetchMock.mockImplementation((input) => {
        const url = String(input);
        if (url === "/bff/auth/me") {
          return Promise.resolve(jsonResponse({ user }));
        }
        if (url === "/bff/customers") {
          return Promise.resolve(jsonResponse(customers));
        }
        if (url.endsWith("/agent/ask")) {
          return Promise.resolve(jsonResponse(forged));
        }
        return Promise.reject(new Error(`Unexpected request: ${url}`));
      });

      renderCustomersPage();
      await screen.findByRole("option", { name: "Customer Two" });
      fireEvent.change(screen.getByLabelText("Ask about a previous agreement"), {
        target: { value: "What did we agree?" },
      });
      fireEvent.click(screen.getByRole("button", { name: "Ask the agent" }));

      expect(await screen.findByRole("alert")).toBeTruthy();
      expect(screen.queryByText("Forged citation content.")).toBeNull();
    },
  );

  it("shows a back link, surfaces missing CSRF error, warns on non-completed status, and avoids false empty state on 401", async () => {
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") return Promise.resolve(jsonResponse({ user }));
      if (url === "/bff/customers") return Promise.resolve(jsonResponse(customers));
      if (url.endsWith("/agent/ask")) {
        return Promise.resolve(
          jsonResponse({
            ...answer(customers[0].id, "Partial note"),
            status: "unverified_numbers",
          }),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderCustomersPage();
    const backLink = await screen.findByRole("link", {
      name: "Back to customers",
    });
    expect(backLink.getAttribute("href")).toBe("/customers");

    // Missing CSRF should show error instead of silently dropping
    const questionInput = await screen.findByLabelText(
      "Ask about a previous agreement",
    );
    document.cookie = "tahseel_csrf_token=; Max-Age=0; path=/";
    fireEvent.change(questionInput, {
      target: { value: "Check payment" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask the agent" }));
    expect(
      await screen.findByText(
        "Your security token is missing or could not be verified. Refresh the page and try again.",
      ),
    ).toBeTruthy();

    // Restore CSRF and verify non-completed status warning
    document.cookie = `tahseel_csrf_token=${csrfToken}; path=/`;
    fireEvent.click(screen.getByRole("button", { name: "Ask the agent" }));
    expect(
      await screen.findByText(
        "Some figures in this answer could not be verified automatically.",
      ),
    ).toBeTruthy();
    cleanup();

    // 401 on customer list while /auth/me remains 200 should show unauthorized error, not empty state
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") return Promise.resolve(jsonResponse({ user }));
      if (url === "/bff/customers") {
        return Promise.resolve(jsonResponse({ detail: "Unauthorized" }, 401));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });
    renderCustomersPage();
    expect(
      await screen.findByText("Your session has expired. Sign in again to continue."),
    ).toBeTruthy();
    expect(
      screen.queryByText("No accessible customers are available."),
    ).toBeNull();
  });
});
