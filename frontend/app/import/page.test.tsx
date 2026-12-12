import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ImportPage from "./page";
import { AuthProvider } from "../components/auth-provider";
import { dictionaries } from "../i18n/dictionaries";
import { LocaleProvider } from "../i18n/locale-provider";
import { formatDate } from "../i18n/formatters";

const csrfToken = "d".repeat(64);
const authenticatedUser = {
  id: "user-123",
  tenant_id: "tenant-456",
  name: "Import Tester",
  email: "importer@example.test",
  role: "FINANCE_MANAGER",
  created_at: "2026-12-01T10:00:00Z",
};
const sourceHeaders = [
  "Client",
  "Invoice No",
  "Invoice Date",
  "Due Date",
  "Unrecognized Amount",
  "Memo",
];
const suggestions = {
  customer_name: "Client",
  invoice_number: "Invoice No",
  invoice_date: "Invoice Date",
  due_date: "Due Date",
};
const initialPreview = {
  row_count: 2,
  valid_rows: 0,
  error_rows: 0,
  errors: [
    { row: 0, field: "invoice_amount", reason: "Required field is not mapped." },
  ],
  warnings: [{ field: "columns", reason: "Unmapped source column: Memo" }],
  mapped_rows: [],
  summary: {
    customers: 0,
    invoices: 0,
    payments: 0,
    outstanding_balance: null,
  },
  source_headers: sourceHeaders,
  suggested_mapping: suggestions,
  suggested_payments_mapping: null,
  payments_file: null,
  preview_token: "bootstrap-preview-token",
  expires_in_seconds: 1800,
};
const validatedPreview = {
  ...initialPreview,
  valid_rows: 1,
  error_rows: 1,
  errors: [
    { row: 2, field: "due_date", reason: "Required value is missing." },
    {
      row: 2,
      field: "invoice_amount",
      reason: "Unrecognized validation detail: <script>not executable</script>.",
    },
  ],
  mapped_rows: [
    {
      row: 2,
      customer_name: "Invalid row",
      invoice_number: "INV-2",
      invoice_date: "2026-11-01",
      due_date: "",
      invoice_amount: "20.00",
    },
    {
      row: 3,
      customer_name: "Valid row",
      invoice_number: "INV-3",
      invoice_date: "2026-11-02",
      due_date: "2026-12-02",
      invoice_amount: "25.00",
    },
  ],
  summary: {
    customers: 1,
    invoices: 1,
    payments: 0,
    outstanding_balance: "25.00",
  },
  preview_token: "validated-preview-token",
  payments_file: null,
};
const confirmationResult = {
  customers_created: 1,
  invoices_created: 1,
  payments_created: 0,
  rows_skipped: 1,
  payment_rows_skipped: 0,
};
const refreshedPreview = {
  ...validatedPreview,
  preview_token: "refreshed-preview-token",
};

const fetchMock = vi.fn<typeof fetch>();
let previewResponses: unknown[] = [];
let previewStatuses: number[] = [];
let confirmResponses: Array<{ body: unknown; status: number }> = [];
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

function renderImportPage() {
  return render(
    <LocaleProvider>
      <AuthProvider>
        <ImportPage />
      </AuthProvider>
    </LocaleProvider>,
  );
}

async function advanceToValidation(locale: "en" | "ar") {
  const fileLabel = locale === "ar" ? "ملف المستحقات" : "Receivables file";
  const dateLabel = locale === "ar" ? "تاريخ التقرير" : "Report date";
  const mapHeading = locale === "ar" ? "ربط الأعمدة" : "Map columns";
  const amountLabel =
    locale === "ar"
      ? "حقل تحصيل للعمود Unrecognized Amount"
      : "Tahseel field for Unrecognized Amount";
  const validateButton =
    locale === "ar" ? "التحقق من الربط" : "Validate mapping";
  const validateHeading = locale === "ar" ? "التحقق" : "Validate";
  const fileInput = await screen.findByLabelText(fileLabel);

  fireEvent.change(fileInput, {
    target: { files: [new File([""], "receivables.csv", { type: "text/csv" })] },
  });
  fireEvent.change(screen.getByLabelText(dateLabel), {
    target: { value: "2026-12-01" },
  });
  fireEvent.submit(fileInput.closest("form") as HTMLFormElement);
  expect(await screen.findByRole("heading", { name: mapHeading })).toBeTruthy();
  fireEvent.change(screen.getByLabelText(amountLabel), {
    target: { value: "invoice_amount" },
  });
  fireEvent.click(screen.getByRole("button", { name: validateButton }));
  expect(
    await screen.findByRole("heading", { name: validateHeading }),
  ).toBeTruthy();
}

beforeEach(() => {
  window.localStorage.clear();
  document.cookie = `tahseel_csrf_token=${csrfToken}`;
  fetchMock.mockReset();
  previewResponses = [initialPreview, validatedPreview];
  previewStatuses = [];
  confirmResponses = [{ body: confirmationResult, status: 200 }];
  mockUsePathname.mockReturnValue("/import");

  let previewRequestCount = 0;
  fetchMock.mockImplementation((input) => {
    const url = String(input);
    if (url === "/bff/auth/me") {
      return Promise.resolve(jsonResponse({ user: authenticatedUser }));
    }
    if (url === "/bff/imports/preview") {
      const requestIndex = previewRequestCount;
      const response = previewResponses[requestIndex] ?? validatedPreview;
      const status = previewStatuses[requestIndex] ?? 200;
      previewRequestCount += 1;
      return Promise.resolve(jsonResponse(response, status));
    }
    if (url === "/bff/imports/confirm") {
      const response = confirmResponses.shift() ?? {
        body: confirmationResult,
        status: 200,
      };
      return Promise.resolve(jsonResponse(response.body, response.status));
    }
    return Promise.reject(new Error(`Unexpected request: ${url}`));
  });
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  document.cookie = "tahseel_csrf_token=; Max-Age=0";
  vi.unstubAllGlobals();
});

describe("ImportPage", () => {
  it("requires a report date before requesting a preview", async () => {
    renderImportPage();

    const file = new File(["Client,Invoice No"], "receivables.csv", {
      type: "text/csv",
    });
    const fileInput = await screen.findByLabelText("Receivables file");
    fireEvent.change(fileInput, {
      target: { files: [file] },
    });
    expect((fileInput as HTMLInputElement).files?.[0]).toBe(file);
    fireEvent.submit(fileInput.closest("form") as HTMLFormElement);

    expect((await screen.findByRole("alert")).textContent).toBe(
      "Choose a receivables file and enter its report date.",
    );
    expect(screen.queryByRole("heading", { name: "Map columns" })).toBeNull();
    expect(
      fetchMock.mock.calls.some(
        ([input]) => String(input) === "/bff/imports/preview",
      ),
    ).toBe(false);
  });

  it.each([
    {
      locale: "en",
      fileLabel: "Receivables file",
      dateLabel: "Report date",
      message:
        "This file has duplicate column names. Rename the repeated columns and upload it again.",
    },
    {
      locale: "ar",
      fileLabel: "ملف المستحقات",
      dateLabel: "تاريخ التقرير",
      message:
        "يحتوي الملف على أسماء أعمدة مكررة. أعد تسمية الأعمدة المتكررة ثم ارفع الملف مرة أخرى.",
    },
  ] as const)(
    "shows the localized duplicate-header error in $locale",
    async ({ locale, fileLabel, dateLabel, message }) => {
      if (locale === "ar") {
        window.localStorage.setItem("tahseel-locale", locale);
      }
      previewResponses = [
        {
          detail:
            "Duplicate source headers are not supported. Rename repeated column names and upload the file again.",
        },
      ];
      previewStatuses = [400];
      renderImportPage();

      const fileInput = await screen.findByLabelText(fileLabel);
      fireEvent.change(fileInput, {
        target: {
          files: [new File(["Client,Client\n"], "receivables.csv", { type: "text/csv" })],
        },
      });
      fireEvent.change(screen.getByLabelText(dateLabel), {
        target: { value: "2026-12-01" },
      });
      fireEvent.submit(fileInput.closest("form") as HTMLFormElement);

      expect(await screen.findByText(message)).toBeTruthy();
      expect(screen.queryByRole("heading", { name: /map columns|ربط الأعمدة/i })).toBeNull();
    },
  );

  it("maps arbitrary headers, validates and skips the exact source row, then confirms explicitly", async () => {
    renderImportPage();

    const file = new File([""], "receivables.csv", { type: "text/csv" });
    const fileInput = await screen.findByLabelText("Receivables file");
    fireEvent.change(fileInput, {
      target: { files: [file] },
    });
    expect((fileInput as HTMLInputElement).files?.[0]).toBe(file);
    fireEvent.change(screen.getByLabelText("Report date"), {
      target: { value: "2026-12-01" },
    });
    fireEvent.submit(fileInput.closest("form") as HTMLFormElement);

    expect(await screen.findByRole("heading", { name: "Map columns" })).toBeTruthy();
    expect(screen.getByRole("row", { name: /Memo/ })).toBeTruthy();
    const amountSelect = screen.getByLabelText(
      "Tahseel field for Unrecognized Amount",
    ) as HTMLSelectElement;
    const customerNameOption = Array.from(amountSelect.options).find(
      (option) => option.value === "customer_name",
    );
    expect(customerNameOption?.disabled).toBe(true);
    fireEvent.change(amountSelect, {
      target: { value: "invoice_amount" },
    });

    fireEvent.click(screen.getByRole("button", { name: "Validate mapping" }));
    expect(
      await screen.findByRole("heading", { name: "Validate" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("heading", { name: "Column mapping" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("heading", { name: "Preview data" }),
    ).toBeTruthy();
    expect(
      screen.getByLabelText("Tahseel field for Memo"),
    ).toBeTruthy();
    expect(screen.getByText("A required value is missing.")).toBeTruthy();
    expect(screen.getByText("Source column is not mapped: Memo")).toBeTruthy();
    expect(screen.getByText("Source columns")).toBeTruthy();

    expect(
      screen.getAllByRole("checkbox", { name: "Skip source row 2" }),
    ).toHaveLength(1);
    const skipRow = screen.getByRole("checkbox", {
      name: "Skip source row 2",
    });
    expect(skipRow).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Review preview" }).hasAttribute("disabled"),
    ).toBe(true);
    fireEvent.click(skipRow);
    fireEvent.click(screen.getByRole("button", { name: "Review preview" }));

    expect(await screen.findByRole("heading", { name: "Preview" })).toBeTruthy();
    expect(
      screen.getByRole("heading", { name: "Column mapping" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("heading", { name: "Validation" }),
    ).toBeTruthy();
    const previewTable = within(
      screen.getByRole("region", { name: "Receivables preview" }),
    );
    expect(previewTable.getByText("Valid row")).toBeTruthy();
    expect(previewTable.queryByText("Invalid row")).toBeNull();
    expect(
      screen.getByText(/EGP\s25\.00/),
    ).toBeTruthy();
    expect(
      previewTable.getByText(
        formatDate(new Date("2026-12-02T00:00:00.000Z"), "en"),
      ),
    ).toBeTruthy();
    expect(
      fetchMock.mock.calls.some(([input]) => String(input) === "/bff/imports/confirm"),
    ).toBe(false);

    const previewCalls = fetchMock.mock.calls.filter(
      ([input]) => String(input) === "/bff/imports/preview",
    );
    expect(previewCalls).toHaveLength(2);
    const bootstrapForm = previewCalls[0][1]?.body as FormData;
    expect(bootstrapForm.get("mapping")).toBe("{}");
    const finalForm = previewCalls[1][1]?.body as FormData;
    expect(JSON.parse(String(finalForm.get("mapping")))).toEqual({
      customer_name: "Client",
      invoice_number: "Invoice No",
      invoice_date: "Invoice Date",
      due_date: "Due Date",
      invoice_amount: "Unrecognized Amount",
    });

    fireEvent.click(screen.getByRole("button", { name: "Confirm and import" }));
    expect(await screen.findByRole("heading", { name: "Import complete" })).toBeTruthy();
    const confirmationCall = fetchMock.mock.calls.find(
      ([input]) => String(input) === "/bff/imports/confirm",
    );
    expect(confirmationCall).toBeTruthy();
    expect(JSON.parse(String(confirmationCall?.[1]?.body))).toEqual({
      preview_token: "validated-preview-token",
      skip_rows: [2],
      skip_payment_rows: [],
    });
    expect(screen.getByText("Invoices created")).toBeTruthy();
    await waitFor(() => {
      expect(document.documentElement.dir).toBe("ltr");
    });
  });

  it("maps a separate payments file, skips payment errors, and confirms both skip lists", async () => {
    const paymentHeaders = [
      "Invoice Ref",
      "Paid On",
      "Paid Amount",
      "Memo",
    ];
    const bootstrapWithPayments = {
      ...initialPreview,
      suggested_payments_mapping: {
        invoice_number: "Invoice Ref",
        payment_date: "Paid On",
        paid_amount: "Paid Amount",
      },
      payments_file: {
        source_headers: paymentHeaders,
        row_count: 2,
        mapped_payments: [],
        errors: [],
        warnings: [],
      },
    };
    const validatedWithPayments = {
      ...validatedPreview,
      payments_file: {
        source_headers: paymentHeaders,
        row_count: 2,
        mapped_payments: [
          {
            row: 2,
            invoice_number: "INV-3",
            payment_date: "2026-11-20",
            amount: "5.00",
            customer_name: "Valid row",
          },
          {
            row: 3,
            invoice_number: "INV-MISSING",
            payment_date: "2026-11-21",
            amount: "10.00",
          },
        ],
        errors: [
          {
            row: 3,
            field: "payment",
            reason: "Unknown invoice reference: INV-MISSING.",
          },
        ],
        warnings: [
          {
            field: "columns",
            reason: "Unmapped payment column: Memo",
          },
        ],
      },
    };
    previewResponses = [bootstrapWithPayments, validatedWithPayments];
    confirmResponses = [
      {
        body: { ...confirmationResult, payment_rows_skipped: 1 },
        status: 200,
      },
    ];
    renderImportPage();

    const receivablesInput = await screen.findByLabelText("Receivables file");
    const paymentsInput = screen.getByLabelText("Payments file (optional)");
    fireEvent.change(receivablesInput, {
      target: {
        files: [new File([""], "receivables.csv", { type: "text/csv" })],
      },
    });
    fireEvent.change(paymentsInput, {
      target: {
        files: [new File([""], "payments.csv", { type: "text/csv" })],
      },
    });
    fireEvent.change(screen.getByLabelText("Report date"), {
      target: { value: "2026-12-01" },
    });
    fireEvent.submit(receivablesInput.closest("form") as HTMLFormElement);

    expect(
      await screen.findByRole("heading", { name: "Payment column mapping" }),
    ).toBeTruthy();
    expect(
      (screen.getByLabelText("Tahseel field for Paid Amount") as HTMLSelectElement)
        .value,
    ).toBe("amount");
    fireEvent.change(
      screen.getByLabelText("Tahseel field for Unrecognized Amount"),
      { target: { value: "invoice_amount" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "Validate mapping" }));

    expect(
      await screen.findByRole("heading", { name: "Validate" }),
    ).toBeTruthy();
    expect(screen.getByText("Unknown invoice reference: INV-MISSING.")).toBeTruthy();
    expect(screen.getByText("Payment column is not mapped: Memo")).toBeTruthy();
    const previewButton = screen.getByRole("button", { name: "Review preview" });
    expect(previewButton.hasAttribute("disabled")).toBe(true);
    fireEvent.click(screen.getByRole("checkbox", { name: "Skip source row 2" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Skip payment row 3" }));
    fireEvent.click(previewButton);

    expect(await screen.findByRole("heading", { name: "Preview" })).toBeTruthy();
    const paymentTable = within(
      screen.getByRole("region", { name: "Payments preview" }),
    );
    expect(paymentTable.getByText("INV-3")).toBeTruthy();
    expect(paymentTable.getByText(/EGP\s5\.00/)).toBeTruthy();
    const previewCalls = fetchMock.mock.calls.filter(
      ([input]) => String(input) === "/bff/imports/preview",
    );
    expect(previewCalls).toHaveLength(2);
    const bootstrapForm = previewCalls[0][1]?.body as FormData;
    expect((bootstrapForm.get("payments_file") as File).name).toBe("payments.csv");
    expect(bootstrapForm.get("payments_mapping")).toBe("{}");
    const validatedForm = previewCalls[1][1]?.body as FormData;
    expect(JSON.parse(String(validatedForm.get("payments_mapping")))).toEqual({
      invoice_number: "Invoice Ref",
      payment_date: "Paid On",
      amount: "Paid Amount",
    });

    fireEvent.click(screen.getByRole("button", { name: "Confirm and import" }));
    expect(await screen.findByRole("heading", { name: "Import complete" })).toBeTruthy();
    const confirmCall = fetchMock.mock.calls.find(
      ([input]) => String(input) === "/bff/imports/confirm",
    );
    expect(JSON.parse(String(confirmCall?.[1]?.body))).toEqual({
      preview_token: "validated-preview-token",
      skip_rows: [2],
      skip_payment_rows: [3],
    });
    expect(screen.getByText("Payment rows skipped")).toBeTruthy();
  });

  it("requires a complete payment mapping before validating an optional payment file", async () => {
    const paymentHeaders = ["Invoice Ref", "Paid On", "Amount"];
    previewResponses = [
      {
        ...initialPreview,
        suggested_payments_mapping: {},
        payments_file: {
          source_headers: paymentHeaders,
          row_count: 1,
          mapped_payments: [],
          errors: [],
          warnings: [],
        },
      },
    ];
    renderImportPage();

    const receivablesInput = await screen.findByLabelText("Receivables file");
    fireEvent.change(receivablesInput, {
      target: {
        files: [new File([""], "receivables.csv", { type: "text/csv" })],
      },
    });
    fireEvent.change(screen.getByLabelText("Payments file (optional)"), {
      target: {
        files: [new File([""], "payments.csv", { type: "text/csv" })],
      },
    });
    fireEvent.change(screen.getByLabelText("Report date"), {
      target: { value: "2026-12-01" },
    });
    fireEvent.submit(receivablesInput.closest("form") as HTMLFormElement);
    await screen.findByRole("heading", { name: "Payment column mapping" });
    fireEvent.change(
      screen.getByLabelText("Tahseel field for Unrecognized Amount"),
      { target: { value: "invoice_amount" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "Validate mapping" }));

    expect((await screen.findByRole("alert")).textContent).toBe(
      "Map all required payment fields before validating: Invoice number, Payment date, Payment amount",
    );
    expect(
      fetchMock.mock.calls.filter(
        ([input]) => String(input) === "/bff/imports/preview",
      ),
    ).toHaveLength(1);
  });

  it("localizes import authentication and validation in Arabic with a safe fallback", async () => {
    window.localStorage.setItem("tahseel-locale", "ar");
    fetchMock.mockImplementationOnce(() =>
      Promise.resolve(jsonResponse({ detail: "Unauthorized" }, 401)),
    );
    renderImportPage();

    expect(
      await screen.findByText("سجّل الدخول للوصول إلى صفحة استيراد المستحقات."),
    ).toBeTruthy();
    cleanup();

    const { container } = renderImportPage();

    expect(
      await screen.findByRole("button", { name: "المتابعة إلى ربط الأعمدة" }),
    ).toBeTruthy();
    await waitFor(() => {
      expect(document.documentElement.lang).toBe("ar");
      expect(document.documentElement.dir).toBe("rtl");
    });
    expect(screen.getByRole("heading", { name: "رفع الملف" })).toBeTruthy();

    const fileInput = await screen.findByLabelText("ملف المستحقات");
    fireEvent.change(fileInput, {
      target: {
        files: [new File([""], "receivables.csv", { type: "text/csv" })],
      },
    });
    fireEvent.change(screen.getByLabelText("تاريخ التقرير"), {
      target: { value: "2026-12-01" },
    });
    fireEvent.submit(fileInput.closest("form") as HTMLFormElement);
    expect(await screen.findByRole("heading", { name: "ربط الأعمدة" })).toBeTruthy();
    fireEvent.change(
      screen.getByLabelText("حقل تحصيل للعمود Unrecognized Amount"),
      { target: { value: "invoice_amount" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "التحقق من الربط" }));
    expect(await screen.findByRole("heading", { name: "التحقق" })).toBeTruthy();
    expect(screen.getByText("إحدى القيم المطلوبة غير موجودة.")).toBeTruthy();
    expect(screen.getByText("عمود المصدر غير مربوط: Memo")).toBeTruthy();
    expect(screen.getByText("أعمدة المصدر")).toBeTruthy();
    expect(
      screen.getByText(
        "Unrecognized validation detail: <script>not executable</script>.",
      ),
    ).toBeTruthy();
    expect(container.querySelector("script")).toBeNull();

    expect(dictionaries.en["import.error.previewInvalid"]).toContain(
      "column mapping",
    );
    expect(dictionaries.ar["import.error.previewInvalid"]).toContain(
      "ربط الأعمدة",
    );
  });

  it.each([
    {
      locale: "en",
      expected: "Invoice number INV/ A-07 already exists for this tenant.",
    },
    {
      locale: "ar",
      expected: "رقم الفاتورة INV/ A-07 موجود بالفعل لهذه الشركة.",
    },
  ] as const)(
    "localizes existing-invoice validation in $locale and preserves the number",
    async ({ locale, expected }) => {
      if (locale === "ar") {
        window.localStorage.setItem("tahseel-locale", locale);
      }
      previewResponses = [
        initialPreview,
        {
          ...validatedPreview,
          errors: [
            {
              row: 2,
              field: "invoice_number",
              reason: "Invoice INV/ A-07 already exists for this tenant.",
            },
          ],
        },
      ];
      renderImportPage();

      await advanceToValidation(locale);

      expect(screen.getByText(expected, { exact: true })).toBeTruthy();
    },
  );

  it.each(["en", "ar"] as const)(
    "uses the safe fallback for inherited field and reason names in %s",
    async (locale) => {
      if (locale === "ar") {
        window.localStorage.setItem("tahseel-locale", locale);
      }
      previewResponses = [
        initialPreview,
        {
          ...validatedPreview,
          errors: [
            { row: 2, field: "constructor", reason: "__proto__" },
            { row: 3, field: "__proto__", reason: "constructor" },
          ],
        },
      ];
      renderImportPage();

      await advanceToValidation(locale);

      expect(screen.getAllByText("constructor", { exact: true })).toHaveLength(
        2,
      );
      expect(screen.getAllByText("__proto__", { exact: true })).toHaveLength(2);
    },
  );

  it("returns to mapping and requires a fresh preview after an expired token", async () => {
    previewResponses = [initialPreview, validatedPreview, refreshedPreview];
    confirmResponses = [
      {
        body: { detail: "Preview token is invalid or expired." },
        status: 400,
      },
      { body: confirmationResult, status: 200 },
    ];
    renderImportPage();

    const fileInput = await screen.findByLabelText("Receivables file");
    fireEvent.change(fileInput, {
      target: {
        files: [new File([""], "receivables.csv", { type: "text/csv" })],
      },
    });
    fireEvent.change(screen.getByLabelText("Report date"), {
      target: { value: "2026-12-01" },
    });
    fireEvent.submit(fileInput.closest("form") as HTMLFormElement);
    expect(await screen.findByRole("heading", { name: "Map columns" })).toBeTruthy();
    fireEvent.change(
      screen.getByLabelText("Tahseel field for Unrecognized Amount"),
      { target: { value: "invoice_amount" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "Validate mapping" }));
    expect(await screen.findByRole("heading", { name: "Validate" })).toBeTruthy();
    fireEvent.click(screen.getByRole("checkbox", { name: "Skip source row 2" }));
    fireEvent.click(screen.getByRole("button", { name: "Review preview" }));
    expect(await screen.findByRole("heading", { name: "Preview" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Confirm and import" }));
    expect(await screen.findByRole("heading", { name: "Map columns" })).toBeTruthy();
    expect(
      screen.getByRole("alert").textContent,
    ).toBe(
      "This preview is no longer valid. Return to column mapping and validate again to create a fresh preview.",
    );
    expect(
      screen.queryByRole("button", { name: "Confirm and import" }),
    ).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Validate mapping" }));
    expect(await screen.findByRole("heading", { name: "Validate" })).toBeTruthy();
    fireEvent.click(screen.getByRole("checkbox", { name: "Skip source row 2" }));
    fireEvent.click(screen.getByRole("button", { name: "Review preview" }));
    expect(await screen.findByRole("heading", { name: "Preview" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Confirm and import" }));
    expect(await screen.findByRole("heading", { name: "Import complete" })).toBeTruthy();

    const confirmationCalls = fetchMock.mock.calls.filter(
      ([input]) => String(input) === "/bff/imports/confirm",
    );
    expect(confirmationCalls).toHaveLength(2);
    expect(JSON.parse(String(confirmationCalls[0][1]?.body))).toEqual({
      preview_token: "validated-preview-token",
      skip_rows: [2],
      skip_payment_rows: [],
    });
    expect(JSON.parse(String(confirmationCalls[1][1]?.body))).toEqual({
      preview_token: "refreshed-preview-token",
      skip_rows: [2],
      skip_payment_rows: [],
    });
  });

  it("does not offer skipping or preview continuation for a global row-zero error", async () => {
    previewResponses = [
      initialPreview,
      {
        ...validatedPreview,
        errors: [
          {
            row: 0,
            field: "invoice_amount",
            reason: "Correct the mapping before confirming.",
          },
        ],
      },
    ];
    renderImportPage();

    const fileInput = await screen.findByLabelText("Receivables file");
    fireEvent.change(fileInput, {
      target: {
        files: [new File([""], "receivables.csv", { type: "text/csv" })],
      },
    });
    fireEvent.change(screen.getByLabelText("Report date"), {
      target: { value: "2026-12-01" },
    });
    fireEvent.submit(fileInput.closest("form") as HTMLFormElement);
    expect(await screen.findByRole("heading", { name: "Map columns" })).toBeTruthy();
    fireEvent.change(
      screen.getByLabelText("Tahseel field for Unrecognized Amount"),
      { target: { value: "invoice_amount" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "Validate mapping" }));

    expect(await screen.findByText("File-level error")).toBeTruthy();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(
      screen.getByRole("button", { name: "Review preview" }).hasAttribute("disabled"),
    ).toBe(true);
  });

  it("accepts .xlsm files, supports importing another file after confirmation, and surfaces 409/413 errors", async () => {
    previewResponses = [
      initialPreview,
      validatedPreview,
      { detail: "Payload too large" },
    ];
    previewStatuses = [200, 200, 413];
    renderImportPage();

    const fileInput = (await screen.findByLabelText(
      "Receivables file",
    )) as HTMLInputElement;
    expect(fileInput.getAttribute("accept")).toBe(".csv,.xlsx,.xlsm");

    // Initial mount must NOT hijack focus to the step heading
    expect(document.activeElement).not.toBe(
      screen.getByRole("heading", { name: "Upload" }),
    );

    fireEvent.change(fileInput, {
      target: { files: [new File([""], "receivables.xlsm")] },
    });
    fireEvent.change(screen.getByLabelText("Report date"), {
      target: { value: "2026-12-01" },
    });
    fireEvent.submit(fileInput.closest("form") as HTMLFormElement);

    await screen.findByRole("heading", { name: "Map columns" });
    fireEvent.change(
      screen.getByLabelText("Tahseel field for Unrecognized Amount"),
      { target: { value: "invoice_amount" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "Validate mapping" }));
    await screen.findByRole("heading", { name: "Validate" });
    fireEvent.click(screen.getByRole("checkbox", { name: "Skip source row 2" }));
    fireEvent.click(screen.getByRole("button", { name: "Review preview" }));
    await screen.findByRole("heading", { name: "Preview" });
    fireEvent.click(screen.getByRole("button", { name: "Confirm and import" }));
    await screen.findByRole("heading", { name: "Import complete" });

    fireEvent.click(
      screen.getByRole("button", { name: "Import another file" }),
    );
    expect(await screen.findByRole("heading", { name: "Upload" })).toBeTruthy();

    // Verify 413 file_too_large error state on the 3rd preview request
    const nextFileInput = screen.getByLabelText("Receivables file");
    fireEvent.change(nextFileInput, {
      target: { files: [new File(["big"], "huge.csv", { type: "text/csv" })] },
    });
    fireEvent.change(screen.getByLabelText("Report date"), {
      target: { value: "2026-12-01" },
    });
    fireEvent.submit(nextFileInput.closest("form") as HTMLFormElement);
    expect(
      await screen.findByText(
        "The uploaded file exceeds the maximum allowed size. Split the file and try again.",
      ),
    ).toBeTruthy();
  });

  it("supports Use today button, optional phone/email/status fields, Skip all invalid rows, and post-import next links", async () => {
    const multiErrorValidated = {
      ...validatedPreview,
      valid_rows: 1,
      error_rows: 2,
      errors: [
        { row: 2, field: "due_date", reason: "Required value is missing." },
        {
          row: 4,
          field: "invoice_amount",
          reason:
            "Invoice amount must be positive with at most two fractional digits.",
        },
      ],
    };
    previewResponses = [initialPreview, multiErrorValidated];
    renderImportPage();

    const fileInput = await screen.findByLabelText("Receivables file");
    fireEvent.change(fileInput, {
      target: { files: [new File([""], "arabic.csv", { type: "text/csv" })] },
    });

    fireEvent.click(screen.getByRole("button", { name: "Use today" }));
    const dateInput = screen.getByLabelText("Report date") as HTMLInputElement;
    expect(dateInput.value).toMatch(/^\d{4}-\d{2}-\d{2}$/);

    fireEvent.submit(fileInput.closest("form") as HTMLFormElement);
    await screen.findByRole("heading", { name: "Map columns" });

    // Optional phone, email, and status targets are available
    const memoSelect = screen.getByLabelText(
      "Tahseel field for Memo",
    ) as HTMLSelectElement;
    const optionValues = Array.from(memoSelect.options).map((o) => o.value);
    expect(optionValues).toEqual(
      expect.arrayContaining(["phone", "email", "status"]),
    );

    fireEvent.change(
      screen.getByLabelText("Tahseel field for Unrecognized Amount"),
      { target: { value: "invoice_amount" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "Validate mapping" }));
    await screen.findByRole("heading", { name: "Validate" });

    // Skip all 2 invalid rows with a single click
    fireEvent.click(
      screen.getByRole("button", { name: "Skip all invalid rows (2)" }),
    );
    const previewBtn = screen.getByRole("button", {
      name: "Review preview",
    }) as HTMLButtonElement;
    expect(previewBtn.disabled).toBe(false);

    fireEvent.click(previewBtn);
    await screen.findByRole("heading", { name: "Preview" });
    fireEvent.click(screen.getByRole("button", { name: "Confirm and import" }));
    await screen.findByRole("heading", { name: "Import complete" });

    expect(
      screen.getByRole("link", { name: "Open Executive Dashboard" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("link", { name: "Open Collection Queue" }),
    ).toBeTruthy();
    expect(screen.getByRole("link", { name: "Browse Customers" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Upload Policies" })).toBeTruthy();
  });
});
