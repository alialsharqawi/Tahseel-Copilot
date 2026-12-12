import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthProvider } from "../components/auth-provider";
import { LocaleProvider } from "../i18n/locale-provider";
import { customerErrorKey } from "./customer-api";
import CustomersPage from "./page";
import CustomerProfileRoute from "./[customerId]/page";

const customerId = "62a0b0c1-3a4b-4c5d-8e9f-0123456789ab";
const authenticatedUser = {
  id: "c7444fd9-912c-4a56-9330-a3b6b323a893",
  tenant_id: "9f1d7b49-9e82-4c59-a586-793c858b00c8",
  name: "Test Collector",
  email: "collector@example.com",
  role: "COLLECTOR",
  created_at: "2026-11-29T10:00:00Z",
};

const customer = {
  id: customerId,
  tenant_id: authenticatedUser.tenant_id,
  name: "Northstar Supplies",
  phone: "+201000000000",
  email: "accounts@example.test",
  credit_limit: "125000.00",
  payment_terms: "30 days",
  tier: "strategic",
  sales_rep: "Mariam Hassan",
  assigned_collector: authenticatedUser.id,
  preferred_channel: "whatsapp",
  contact_person: "Omar Ali",
  status: "active",
  created_at: "2026-01-03T08:30:00Z",
};

const risk = {
  id: "df6d1bc8-5035-4db4-bf1a-6ad38b852b07",
  tenant_id: authenticatedUser.tenant_id,
  customer_id: customerId,
  score: 42,
  level: "MEDIUM",
  factors: [
    {
      factor: "days_overdue",
      points: 12,
      detail: "oldest overdue invoice is 20 days overdue",
    },
    {
      factor: "historical_delay",
      points: 8,
      detail: "historical average delay 11 days",
    },
  ],
  calculated_at: "2026-11-29T10:00:00Z",
};

const note = {
  id: "45d61b5b-ddb0-4b9d-9c9b-e6dc5c09ed71",
  tenant_id: authenticatedUser.tenant_id,
  customer_id: customerId,
  note_type: "collector",
  text: "Asked for an updated payment date.",
  author_id: authenticatedUser.id,
  source: "ui",
  created_at: "2026-11-28T15:15:00Z",
  deleted_at: null,
};

const callResult = {
  ...note,
  id: "8a320ac3-4f66-45a1-b3bf-ae2c6fa84165",
  note_type: "call_outcome",
  text: "Customer will confirm with finance.",
};

const promise = {
  id: "61b81a37-3a85-420d-a6bf-6befa26c7aa8",
  tenant_id: authenticatedUser.tenant_id,
  customer_id: customerId,
  invoice_id: "472ce490-3471-4f5f-87fd-76a519639e59",
  promised_amount: "500.00",
  promise_date: "2026-12-10",
  status: "pending",
  source: "ui",
  recorded_by: authenticatedUser.id,
  created_at: "2026-11-28T15:30:00Z",
  resolved_at: null,
  deleted_at: null,
};

const invoiceList = {
  report_date: "2026-12-02",
  total_outstanding: "750.00",
  overdue_amount: "750.00",
  invoices: [
    {
      id: "472ce490-3471-4f5f-87fd-76a519639e59",
      invoice_number: "INV-1001",
      amount: "1000.00",
      paid_amount: "250.00",
      balance: "750.00",
      due_date: "2026-11-20",
      status: "open",
      days_overdue: 12,
    },
  ],
};

const paymentHistory = [
  {
    id: "a7aa9515-891a-416f-853e-28bd7a3a0012",
    invoice_id: "472ce490-3471-4f5f-87fd-76a519639e59",
    invoice_number: "INV-1001",
    amount: "250.00",
    payment_date: "2026-11-25",
    method: "bank_transfer",
  },
];

const csrfToken = "a".repeat(64);
const fetchMock = vi.fn<typeof fetch>();
const { mockUsePathname, mockUseParams, mockRouterReplace } = vi.hoisted(() => ({
  mockUsePathname: vi.fn(),
  mockUseParams: vi.fn(),
  mockRouterReplace: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: mockUsePathname,
  useParams: mockUseParams,
  useRouter: () => ({ replace: mockRouterReplace }),
}));

function jsonResponse(
  body: unknown,
  status = 200,
  headers: Record<string, string> = {},
): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

function renderPage(page: "directory" | "profile" = "profile") {
  return render(
    <LocaleProvider>
      <AuthProvider>
        {page === "directory" ? <CustomersPage /> : <CustomerProfileRoute />}
      </AuthProvider>
    </LocaleProvider>,
  );
}

function installProfileResponses(
  options: {
    role?: string;
    customerValue?: unknown;
    riskValue?: unknown;
    riskStatus?: number;
    notesValue?: unknown;
    callsValue?: unknown;
    promisesValue?: unknown;
    invoicesValue?: unknown;
    paymentsValue?: unknown;
    queueValue?: unknown;
    createFailure?: { status: number; code?: string };
  } = {},
) {
  fetchMock.mockImplementation((input, init) => {
    const url = String(input);
    if (url === "/bff/auth/me") {
      return Promise.resolve(
        jsonResponse({
          user: { ...authenticatedUser, role: options.role ?? authenticatedUser.role },
        }),
      );
    }
    if (url === "/bff/customers") {
      return Promise.resolve(
        jsonResponse([options.customerValue ?? customer]),
      );
    }
    if (url === "/bff/collection/recommendations") {
      return Promise.resolve(jsonResponse([]));
    }
    if (url === "/bff/collection/queue") {
      return Promise.resolve(
        jsonResponse(
          options.queueValue ?? {
            report_date: "2026-12-02",
            items: [],
          },
        ),
      );
    }
    if (url === `/bff/customers/${customerId}/copilot/conversations`) {
      return Promise.resolve(jsonResponse([]));
    }
    if (url === `/bff/customers/${customerId}`) {
      if (init?.method === "PATCH") {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>;
        return Promise.resolve(
          jsonResponse({
            ...((options.customerValue ?? customer) as Record<string, unknown>),
            ...body,
          }),
        );
      }
      return Promise.resolve(jsonResponse(options.customerValue ?? customer));
    }
    if (url.startsWith(`/bff/customers/${customerId}/risk/recalculate`)) {
      return Promise.resolve(
        jsonResponse({
          ...((options.riskValue ?? risk) as Record<string, unknown>),
          score: 58,
          level: "HIGH",
          is_live: false,
        }),
      );
    }
    if (url === `/bff/customers/${customerId}/risk`) {
      if (options.riskStatus) {
        return Promise.resolve(
          jsonResponse({ detail: "Not found" }, options.riskStatus),
        );
      }
      return Promise.resolve(jsonResponse(options.riskValue ?? risk));
    }
    if (url === `/bff/customers/${customerId}/invoices`) {
      return Promise.resolve(jsonResponse(options.invoicesValue ?? invoiceList));
    }
    if (
      url.startsWith(`/bff/customers/${customerId}/invoices/`) &&
      url.endsWith("/dispute") &&
      init?.method === "PATCH"
    ) {
      const body = JSON.parse(String(init.body)) as {
        disputed: boolean;
        reason?: string;
      };
      return Promise.resolve(
        jsonResponse({
          ...invoiceList.invoices[0],
          status: body.disputed ? "disputed" : "open",
          dispute_reason: body.disputed ? (body.reason ?? null) : null,
        }),
      );
    }
    if (url === `/bff/customers/${customerId}/payments`) {
      return Promise.resolve(
        jsonResponse(options.paymentsValue ?? paymentHistory),
      );
    }
    if (url === `/bff/customers/${customerId}/notes/${note.id}` && init?.method === "DELETE") {
      return Promise.resolve(jsonResponse({ deleted: true }));
    }
    if (url === `/bff/customers/${customerId}/notes`) {
      if (init?.method === "POST") {
        if (options.createFailure) {
          const headers: Record<string, string> = {};
          if (options.createFailure.code) {
            headers["X-Tahseel-Error-Code"] = options.createFailure.code;
          }
          return Promise.resolve(
            jsonResponse(
              { detail: "Request rejected" },
              options.createFailure.status,
              headers,
            ),
          );
        }
        return Promise.resolve(jsonResponse(note));
      }
      return Promise.resolve(jsonResponse(options.notesValue ?? [note]));
    }
    if (url === `/bff/customers/${customerId}/call-results`) {
      if (init?.method === "POST") {
        if (options.createFailure) {
          const headers: Record<string, string> = {};
          if (options.createFailure.code) {
            headers["X-Tahseel-Error-Code"] = options.createFailure.code;
          }
          return Promise.resolve(
            jsonResponse(
              { detail: "Request rejected" },
              options.createFailure.status,
              headers,
            ),
          );
        }
        return Promise.resolve(jsonResponse(callResult));
      }
      return Promise.resolve(jsonResponse(options.callsValue ?? [callResult]));
    }
    if (url === `/bff/customers/${customerId}/promises`) {
      if (init?.method === "POST") {
        return Promise.resolve(
          jsonResponse({
            ...promise,
            id: "c1b33b8d-22d1-48cb-9f7d-e4d4fae0aa20",
            source: "ui",
          }),
        );
      }
      return Promise.resolve(jsonResponse(options.promisesValue ?? [promise]));
    }
    return Promise.reject(new Error(`Unexpected request: ${url}`));
  });
}

beforeEach(() => {
  window.localStorage.clear();
  document.cookie = `tahseel_csrf_token=${csrfToken}; path=/`;
  fetchMock.mockReset();
  mockUsePathname.mockReturnValue(`/customers/${customerId}`);
  mockUseParams.mockReturnValue({ customerId });
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  document.cookie = "tahseel_csrf_token=; Max-Age=0; path=/";
  vi.unstubAllGlobals();
});

describe("customer directory and profile", () => {
  it("shows loading and empty states in the customer directory", async () => {
    let resolveCustomers!: (response: Response) => void;
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: authenticatedUser }));
      }
      if (url === "/bff/customers") {
        return new Promise((resolve) => {
          resolveCustomers = resolve;
        });
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });

    renderPage("directory");
    expect(await screen.findByText("Loading customers...")).toBeTruthy();
    await waitFor(() =>
      expect(typeof resolveCustomers).toBe("function"),
    );

    resolveCustomers(jsonResponse([]));
    expect(
      await screen.findByText("No customers are available for your account."),
    ).toBeTruthy();
  });

  it("renders a scoped customer link from the customer list", async () => {
    installProfileResponses();
    renderPage("directory");

    const customerLinks = await screen.findAllByRole("link", {
      name: /Northstar Supplies/,
    });
    expect(customerLinks[0].getAttribute("href")).toBe(`/customers/${customerId}`);
    expect(screen.getAllByText("Strategic").length).toBeGreaterThan(0);
  });

  it("renders financial records, risk, promise history, and gated values across workspace tabs", async () => {
    installProfileResponses();
    renderPage();

    expect(
      await screen.findByRole("heading", { name: "Northstar Supplies" }),
    ).toBeTruthy();
    expect(screen.getByText("Active")).toBeTruthy();
    expect(screen.getAllByText("Strategic").length).toBeGreaterThan(0);
    expect(screen.getByText("WhatsApp")).toBeTruthy();
    expect(screen.getByText(/^EGP 125/)).toBeTruthy();
    expect(screen.getAllByText(/EGP\s?750\.00/).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("The oldest overdue invoice is 20 days overdue.")).toBeTruthy();
    expect(screen.getByRole("meter", { name: "Days overdue: 12 points" })).toBeTruthy();
    expect(screen.getAllByText("Test Collector").length).toBeGreaterThan(0);
    expect(
      screen.getByRole("link", {
        name: "Check the Collection Queue for this customer's current priority.",
      }).getAttribute("href"),
    ).toBe("/queue");

    // Financials tab
    fireEvent.click(screen.getByRole("tab", { name: /Invoices & payments/ }));
    expect(screen.getAllByText("INV-1001").length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText("Bank transfer").length).toBeGreaterThan(0);

    // Activity & promises tab
    fireEvent.click(screen.getByRole("tab", { name: /Activity & promises/ }));
    expect(screen.getByText("Human entry")).toBeTruthy();
    expect(screen.getByText("Customer will confirm with finance.")).toBeTruthy();
    expect(screen.getByText("Pending")).toBeTruthy();
    expect(
      screen.getByLabelText("Details").getAttribute("maxlength"),
    ).toBe("5000");

    fireEvent.click(screen.getByRole("button", { name: "Promise to pay" }));
    expect(
      screen.getByRole("button", { name: "Save promise" }),
    ).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalledWith(
      `/bff/customers/${customerId}/risk/recalculate`,
      expect.anything(),
    );
  });

  it("records a promise against a selected invoice without client-supplied provenance", async () => {
    installProfileResponses();
    renderPage();

    await screen.findByRole("heading", { name: "Northstar Supplies" });
    fireEvent.click(screen.getByRole("tab", { name: /Activity & promises/ }));
    fireEvent.click(screen.getByRole("button", { name: "Promise to pay" }));

    const formHeading = await screen.findByRole("heading", {
      name: "Record a payment promise",
    });
    const form = formHeading.closest("form");
    expect(form).toBeTruthy();
    await within(form as HTMLFormElement).findByRole("option", {
      name: /INV-1001/,
    });
    fireEvent.change(within(form as HTMLFormElement).getByLabelText("Invoice"), {
      target: { value: invoiceList.invoices[0].id },
    });
    fireEvent.change(screen.getByLabelText("Promised amount"), {
      target: { value: "500.00" },
    });
    fireEvent.change(screen.getByLabelText("Promise date"), {
      target: { value: "2026-12-10" },
    });
    fireEvent.submit(form as HTMLFormElement);

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        `/bff/customers/${customerId}/promises`,
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({
            invoice_id: invoiceList.invoices[0].id,
            promised_amount: "500.00",
            promise_date: "2026-12-10",
          }),
        }),
      );
    });
    expect(await screen.findByText("Promise recorded.")).toBeTruthy();
  });

  it("shows empty history and an unavailable risk state without inventing values", async () => {
    installProfileResponses({
      riskStatus: 404,
      notesValue: [],
      callsValue: [],
      promisesValue: [],
      invoicesValue: {
        ...invoiceList,
        total_outstanding: "0.00",
        overdue_amount: "0.00",
        invoices: [],
      },
      paymentsValue: [],
    });
    renderPage();

    expect(
      await screen.findByText(
        "No saved risk score is available. The Collection Queue calculates risk for the current queue without saving it to this profile.",
      ),
    ).toBeTruthy();
    expect(
      screen.getByText("No notes or call results have been recorded."),
    ).toBeTruthy();
    expect(screen.getByText("No promises to pay have been recorded.")).toBeTruthy();
  });

  it("does not label an invoice outside the report date as paid", async () => {
    installProfileResponses({
      invoicesValue: {
        ...invoiceList,
        invoices: [
          {
            ...invoiceList.invoices[0],
            paid_amount: "0.00",
            balance: null,
            status: "paid",
            days_overdue: null,
          },
        ],
      },
    });
    renderPage();

    await screen.findByRole("heading", { name: "Northstar Supplies" });
    fireEvent.click(screen.getByRole("tab", { name: /Invoices & payments/ }));

    const invoiceTable = await screen.findByRole("region", {
      name: "Invoices",
    });
    const invoiceRow = within(invoiceTable).getByRole("row", {
      name: /INV-1001/,
    });
    expect(within(invoiceRow).getAllByText("Not included yet")).toHaveLength(2);
    expect(within(invoiceRow).queryByText("Paid")).toBeNull();
  });

  it("submits a trimmed call result with CSRF and shows the returned memory", async () => {
    installProfileResponses();
    renderPage();

    await screen.findByRole("heading", { name: "Northstar Supplies" });
    fireEvent.click(screen.getByRole("tab", { name: /Activity & promises/ }));

    const select = await screen.findByLabelText("Entry type");
    fireEvent.change(select, { target: { value: "call-result" } });
    fireEvent.change(screen.getByLabelText("Details"), {
      target: { value: "  Confirmed by finance  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save entry" }));

    expect(await screen.findByText("Call result saved.")).toBeTruthy();
    expect(
      fetchMock.mock.calls.some(([url, init]) => {
        const headers = new Headers(init?.headers);
        return (
          String(url) === `/bff/customers/${customerId}/call-results` &&
          init?.method === "POST" &&
          headers.get("X-CSRF-Token") === csrfToken &&
          init.body === JSON.stringify({ text: "Confirmed by finance" })
        );
      }),
    ).toBe(true);
    expect(screen.getByText("Customer will confirm with finance.")).toBeTruthy();
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) =>
          String(url) === `/bff/customers/${customerId}/promises` &&
          init?.method === "POST",
      ),
    ).toBe(false);
  });

  it("reports CSRF rejection separately from customer-access permission failures", async () => {
    installProfileResponses({
      createFailure: { status: 403, code: "csrf_invalid" },
    });
    renderPage();

    await screen.findByRole("heading", { name: "Northstar Supplies" });
    fireEvent.click(screen.getByRole("tab", { name: /Activity & promises/ }));

    const textarea = await screen.findByLabelText("Details");
    fireEvent.change(textarea, { target: { value: "A customer update" } });
    fireEvent.click(screen.getByRole("button", { name: "Save entry" }));

    expect(
      await screen.findByText(
        "Your security token is missing or could not be verified. Refresh the page and try again.",
      ),
    ).toBeTruthy();
    expect(customerErrorKey(403)).toBe("customers.error.forbidden");
    expect(customerErrorKey(403, "csrf_invalid")).toBe(
      "customers.form.error.csrf",
    );
  });

  it("explains a missing CSRF cookie and does not send the memory write", async () => {
    installProfileResponses();
    renderPage();

    await screen.findByRole("heading", { name: "Northstar Supplies" });
    fireEvent.click(screen.getByRole("tab", { name: /Activity & promises/ }));

    const textarea = await screen.findByLabelText("Details");
    document.cookie = "tahseel_csrf_token=; Max-Age=0; path=/";
    fireEvent.change(textarea, { target: { value: "A customer update" } });
    fireEvent.click(screen.getByRole("button", { name: "Save entry" }));

    expect(
      await screen.findByText(
        "Your security token is missing or could not be verified. Refresh the page and try again.",
      ),
    ).toBeTruthy();
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) =>
          String(url) === `/bff/customers/${customerId}/notes` &&
          init?.method === "POST",
      ),
    ).toBe(false);
  });

  it("keeps profile actions tabbable and in a predictable keyboard order", async () => {
    installProfileResponses();
    renderPage();

    await screen.findByRole("heading", { name: "Northstar Supplies" });
    fireEvent.click(screen.getByRole("tab", { name: /Activity & promises/ }));

    const backLink = await screen.findByRole("link", {
      name: "Back to customers",
    });
    const entryType = await screen.findByLabelText("Entry type");
    const details = screen.getByLabelText("Details");
    const saveButton = screen.getByRole("button", { name: "Save entry" });
    const controls = [backLink, entryType, details, saveButton];

    expect(controls.map((control) => control.tabIndex)).toEqual([
      0, 0, 0, 0,
    ]);
    for (const control of controls) {
      control.focus();
      expect(document.activeElement).toBe(control);
    }
    for (let index = 0; index < controls.length - 1; index += 1) {
      expect(
        Boolean(
          controls[index].compareDocumentPosition(controls[index + 1]) &
            Node.DOCUMENT_POSITION_FOLLOWING,
        ),
      ).toBe(true);
    }
  });

  it("rejects whitespace-only entries and preserves text after an API failure", async () => {
    installProfileResponses();
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: authenticatedUser }));
      }
      if (url === `/bff/customers/${customerId}/notes` && init?.method === "POST") {
        return Promise.resolve(jsonResponse({ detail: "Invalid entry" }, 422));
      }
      if (url === "/bff/customers") {
        return Promise.resolve(jsonResponse([customer]));
      }
      if (url === "/bff/collection/recommendations") {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === "/bff/collection/queue") {
        return Promise.resolve(jsonResponse({ report_date: "2026-12-02", items: [] }));
      }
      if (url === `/bff/customers/${customerId}/copilot/conversations`) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === `/bff/customers/${customerId}`) {
        return Promise.resolve(jsonResponse(customer));
      }
      if (url === `/bff/customers/${customerId}/risk`) {
        return Promise.resolve(jsonResponse(risk));
      }
      if (url === `/bff/customers/${customerId}/notes/${note.id}` && init?.method === "DELETE") {
      return Promise.resolve(jsonResponse({ deleted: true }));
    }
    if (url === `/bff/customers/${customerId}/notes`) {
        return Promise.resolve(jsonResponse([note]));
      }
      if (url === `/bff/customers/${customerId}/call-results`) {
        return Promise.resolve(jsonResponse([callResult]));
      }
      if (url === `/bff/customers/${customerId}/promises`) {
        return Promise.resolve(jsonResponse([promise]));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });
    renderPage();

    const textarea = await screen.findByLabelText("Details");
    const form = textarea.closest("form");
    if (!form) {
      throw new Error("Expected customer memory form");
    }
    fireEvent.change(textarea, { target: { value: "   " } });
    fireEvent.submit(form);
    expect(await screen.findByText("Enter details before saving.")).toBeTruthy();
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) =>
          String(url) === `/bff/customers/${customerId}/notes` &&
          init?.method === "POST",
      ),
    ).toBe(false);

    fireEvent.change(textarea, { target: { value: "Keep this after failure" } });
    fireEvent.submit(form);
    expect(
      await screen.findByText(
        "The request could not be validated. Check the information and try again.",
      ),
    ).toBeTruthy();
    expect(textarea).toHaveProperty("value", "Keep this after failure");
  });

  it("prevents duplicate submissions while a note request is pending", async () => {
    installProfileResponses();
    let resolvePost!: (response: Response) => void;
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === "/bff/auth/me") {
        return Promise.resolve(jsonResponse({ user: authenticatedUser }));
      }
      if (url === `/bff/customers/${customerId}/notes` && init?.method === "POST") {
        return new Promise((resolve) => {
          resolvePost = resolve;
        });
      }
      if (url === "/bff/customers") {
        return Promise.resolve(jsonResponse([customer]));
      }
      if (url === "/bff/collection/recommendations") {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === "/bff/collection/queue") {
        return Promise.resolve(jsonResponse({ report_date: "2026-12-02", items: [] }));
      }
      if (url === `/bff/customers/${customerId}/copilot/conversations`) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === `/bff/customers/${customerId}`) {
        return Promise.resolve(jsonResponse(customer));
      }
      if (url === `/bff/customers/${customerId}/risk`) {
        return Promise.resolve(jsonResponse(risk));
      }
      if (url === `/bff/customers/${customerId}/notes/${note.id}` && init?.method === "DELETE") {
      return Promise.resolve(jsonResponse({ deleted: true }));
    }
    if (url === `/bff/customers/${customerId}/notes`) {
        return Promise.resolve(jsonResponse([note]));
      }
      if (url === `/bff/customers/${customerId}/call-results`) {
        return Promise.resolve(jsonResponse([callResult]));
      }
      if (url === `/bff/customers/${customerId}/promises`) {
        return Promise.resolve(jsonResponse([promise]));
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`));
    });
    renderPage();

    await screen.findByRole("heading", { name: "Northstar Supplies" });
    fireEvent.click(screen.getByRole("tab", { name: /Activity & promises/ }));

    const textarea = await screen.findByLabelText("Details");
    fireEvent.change(textarea, { target: { value: "Add a note" } });
    const form = textarea.closest("form");
    if (!form) {
      throw new Error("Expected customer memory form");
    }
    fireEvent.submit(form);

    const pendingButton = await screen.findByRole("button", {
      name: "Saving...",
    });
    expect(pendingButton.hasAttribute("disabled")).toBe(true);
    fireEvent.submit(form);
    expect(
      fetchMock.mock.calls.filter(
        ([url, init]) =>
          String(url) === `/bff/customers/${customerId}/notes` &&
          init?.method === "POST",
      ),
    ).toHaveLength(1);

    resolvePost(jsonResponse(note));
    expect(await screen.findByText("Note saved.")).toBeTruthy();
  });

  it("switches the profile to Arabic and RTL", async () => {
    installProfileResponses();
    renderPage();
    await screen.findByRole("heading", { name: "Northstar Supplies" });

    fireEvent.click(
      screen.getByRole("button", { name: "Switch language to Arabic" }),
    );

    expect(
      screen.getByRole("heading", { name: "ملف العميل" }),
    ).toBeTruthy();
    expect(screen.getAllByText("استراتيجي").length).toBeGreaterThan(0);
    expect(screen.getByText("نشط")).toBeTruthy();
    expect(screen.getByText("واتساب")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: /الفواتير والمدفوعات/ }));
    expect(screen.getByText("طريقة السداد")).toBeTruthy();
    expect(
      screen
        .getByRole("heading", { name: "ملف العميل" })
        .closest(".app-shell")
        ?.getAttribute("dir"),
    ).toBe("rtl");
    expect(
      within(screen.getByRole("navigation", { name: "التنقل الرئيسي" }))
        .getByRole("link", { name: "العملاء" })
        .getAttribute("aria-current"),
    ).toBe("page");
  });

  it("displays human names, live queue rank + next link, inline dispute, risk recalculate, and customer edit for managers", async () => {
    const nextCustomerId = "77777777-7777-4777-8777-777777777777";
    installProfileResponses({
      role: "FINANCE_MANAGER",
      customerValue: {
        ...customer,
        assigned_collector_name: "Nadia Collector",
      },
      riskValue: {
        ...risk,
        is_live: true,
        factors: [
          {
            factor: "days_overdue",
            points: 12,
            max_points: 40,
            detail: "oldest overdue invoice is 20 days overdue",
          },
        ],
      },
      notesValue: [{ ...note, author_name: "Samira Finance" }],
      promisesValue: [{ ...promise, recorded_by_name: "Karim Ops" }],
      queueValue: {
        report_date: "2026-12-02",
        items: [
          {
            customer_id: customerId,
            customer_name: customer.name,
            tier: "strategic",
            risk_score: 42,
            risk_level: "MEDIUM",
            overdue_exposure: "750.00",
            max_days_overdue: 12,
            urgency_multiplier: "1.0",
            urgency_reasons: ["default"],
            priority: 87,
            suggested_action: "CALL",
            requires_manager_review: false,
          },
          {
            customer_id: nextCustomerId,
            customer_name: "Next Co",
            tier: "regular",
            risk_score: 30,
            risk_level: "LOW",
            overdue_exposure: "300.00",
            max_days_overdue: 5,
            urgency_multiplier: "1.0",
            urgency_reasons: ["default"],
            priority: 40,
            suggested_action: "EMAIL",
            requires_manager_review: false,
          },
        ],
      },
    });

    renderPage();

    expect(await screen.findByText("Nadia Collector")).toBeTruthy();
    expect(screen.getByText("Assigned collector")).toBeTruthy();
    expect(screen.getByText("Samira Finance")).toBeTruthy();
    expect(screen.getByText("Karim Ops")).toBeTruthy();
    expect(await screen.findByText("87")).toBeTruthy();
    expect(screen.getByText("Rank #1")).toBeTruthy();
    expect(
      screen
        .getByRole("link", { name: "Next customer in queue" })
        .getAttribute("href"),
    ).toBe(`/customers/${nextCustomerId}`);
    expect(screen.getByText("Live calculation")).toBeTruthy();
    expect(
      screen.getByText(
        "Each bar shows points earned out of that factor's configured maximum weight.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("12 / 40 points")).toBeTruthy();
    expect(screen.getByText("No disputed invoices")).toBeTruthy();

    // Recalculate & save risk
    fireEvent.click(
      screen.getByRole("button", { name: "Recalculate & save risk" }),
    );
    expect(
      await screen.findByText("Risk score recalculated and saved."),
    ).toBeTruthy();
    expect(screen.getByText("Saved score")).toBeTruthy();

    // Inline dispute & clear dispute (on Financials tab)
    fireEvent.click(screen.getByRole("tab", { name: /Invoices & payments/ }));
    fireEvent.click(screen.getByRole("button", { name: "Dispute" }));
    fireEvent.change(screen.getByLabelText("Dispute reason"), {
      target: { value: "Wrong quantity billed" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Mark disputed" }));
    expect(await screen.findByText("Invoice marked as disputed.")).toBeTruthy();
    expect(screen.getByText("Wrong quantity billed")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Clear dispute" }));
    expect(await screen.findByText("Invoice dispute cleared.")).toBeTruthy();

    // Manager soft delete on Activity tab
    fireEvent.click(screen.getByRole("tab", { name: /Activity & promises/ }));
    const deleteButtons = screen.getAllByRole("button", { name: "Delete" });
    fireEvent.click(deleteButtons[0]);
    fireEvent.click(screen.getByRole("button", { name: "Confirm delete" }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        `/bff/customers/${customerId}/notes/${note.id}`,
        expect.objectContaining({ method: "DELETE" }),
      );
    });

    // Edit customer (header button switches back to Overview tab automatically)
    fireEvent.click(screen.getByRole("button", { name: "Edit customer" }));
    fireEvent.change(screen.getByLabelText("Payment terms"), {
      target: { value: "Net 60" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Save customer changes" }),
    );
    expect(await screen.findByText("Customer details updated.")).toBeTruthy();
    expect(screen.getByText("Net 60")).toBeTruthy();
  });

  it("filters customer invoices by status and paginates 20 per page", async () => {
    const manyInvoices = Array.from({ length: 24 }, (_, index) => ({
      id: `30000000-0000-4000-8000-${String(index + 1).padStart(12, "0")}`,
      invoice_number: `INV-${String(2001 + index)}`,
      invoice_date: "2026-10-01",
      due_date: "2026-11-01",
      amount: "1000.00",
      paid_amount: index === 0 ? "1000.00" : "0.00",
      balance: index === 0 ? "0.00" : "1000.00",
      status: index === 0 ? "paid" : index === 1 ? "disputed" : "open",
      dispute_reason: index === 1 ? "Quantity mismatch" : null,
      days_overdue: index === 0 ? null : index === 2 ? 0 : 15,
    }));

    installProfileResponses({
      invoicesValue: {
        report_date: "2026-12-03",
        total_outstanding: "23000.00",
        overdue_amount: "21000.00",
        disputed_invoice_count: 1,
        disputed_outstanding: "1000.00",
        invoices: manyInvoices,
      },
    });
    renderPage();

    await screen.findByRole("heading", { name: "Northstar Supplies" });
    fireEvent.click(screen.getByRole("tab", { name: /Invoices & payments/ }));

    const invoicesRegion = await screen.findByRole("region", {
      name: "Invoices",
    });
    expect(within(invoicesRegion).getByText("INV-2001")).toBeTruthy();
    expect(screen.getByText("Showing 1–20 of 24")).toBeTruthy();
    expect(within(invoicesRegion).queryByText("INV-2021")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("Showing 21–24 of 24")).toBeTruthy();
    expect(within(invoicesRegion).getByText("INV-2021")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /^Disputed/ }));
    expect(within(invoicesRegion).getByText("INV-2002")).toBeTruthy();
    expect(within(invoicesRegion).queryByText("INV-2001")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /^Paid/ }));
    expect(within(invoicesRegion).getByText("INV-2001")).toBeTruthy();
    expect(within(invoicesRegion).queryByText("INV-2002")).toBeNull();
  });
});
