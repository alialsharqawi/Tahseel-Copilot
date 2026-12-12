// @vitest-environment node

import {
  afterEach,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";

import {
  buildTargetToSourceMapping,
  buildPaymentTargetToSourceMapping,
  getMissingRequiredPaymentImportTargets,
  getMissingRequiredImportTargets,
  getSuggestedPaymentImportAssignments,
  getSuggestedImportAssignments,
  ImportApiError,
  isImportPreviewResponse,
  requestImportConfirmation,
  requestImportPreview,
} from "./import-api";

const preview = {
  row_count: 1,
  valid_rows: 1,
  error_rows: 0,
  errors: [],
  warnings: [],
  mapped_rows: [
    {
      row: 2,
      customer_name: "Synthetic Co",
      invoice_number: "INV-1001",
      invoice_date: "2026-11-01",
      due_date: "2026-12-01",
      invoice_amount: "1000",
    },
  ],
  summary: {
    customers: 1,
    invoices: 1,
    payments: 0,
    outstanding_balance: "1000",
  },
  suggested_mapping: {
    customer_name: "Client",
    invoice_number: "Invoice Number",
    invoice_date: "Invoice Date",
    due_date: "Due Date",
    invoice_amount: "Invoice Amount",
  },
  suggested_payments_mapping: null,
  payments_file: null,
  preview_token: "signed-preview-token",
  expires_in_seconds: 1800,
  source_headers: [
    "Client",
    "Invoice Number",
    "Invoice Date",
    "Due Date",
    "Invoice Amount",
    "Remarks",
  ],
};

describe("import preview response guard", () => {
  it("accepts the T-030 response and preserves original source-header order", () => {
    expect(isImportPreviewResponse(preview)).toBe(true);

    if (isImportPreviewResponse(preview)) {
      expect(preview.source_headers).toEqual([
        "Client",
        "Invoice Number",
        "Invoice Date",
        "Due Date",
        "Invoice Amount",
        "Remarks",
      ]);
      expect(preview.suggested_mapping).not.toHaveProperty("remarks");
      expect(preview.mapped_rows[0].row).toBe(2);
      expect(preview.preview_token).toBe("signed-preview-token");
    }
  });

  it.each([
    ["missing headers", { ...preview, source_headers: undefined }],
    ["non-array headers", { ...preview, source_headers: "Client,Remarks" }],
    ["non-string header", { ...preview, source_headers: ["Client", 42] }],
  ])("rejects %s", (_description, response) => {
    expect(isImportPreviewResponse(response)).toBe(false);
  });

  it("rejects a response missing an existing preview contract field", () => {
    const incomplete: Record<string, unknown> = { ...preview };
    delete incomplete.suggested_mapping;

    expect(isImportPreviewResponse(incomplete)).toBe(false);
  });
});

describe("import column mapping", () => {
  const headers = [
    "Client",
    "Invoice Ref",
    "Issued",
    "Pay By",
    "Unrecognized Amount",
    "Remarks",
  ];

  it("keeps all source headers separate from deterministic suggestions", () => {
    const assignments = getSuggestedImportAssignments(headers, {
      customer_name: "Client",
      invoice_number: "Invoice Ref",
      invoice_date: "Issued",
      due_date: "Pay By",
      unknown_target: "Remarks",
    });

    expect(assignments).toEqual({
      "0": "customer_name",
      "1": "invoice_number",
      "2": "invoice_date",
      "3": "due_date",
    });
    expect(headers).toContain("Unrecognized Amount");
    expect(headers).toContain("Remarks");
  });

  it("builds a complete target-to-source mapping and detects missing required fields", () => {
    const assignments = {
      "0": "customer_name",
      "1": "invoice_number",
      "2": "invoice_date",
      "3": "due_date",
      "4": "invoice_amount",
      "5": "sales_rep",
    };
    const mapping = buildTargetToSourceMapping(headers, assignments);

    expect(mapping).toEqual({
      customer_name: "Client",
      invoice_number: "Invoice Ref",
      invoice_date: "Issued",
      due_date: "Pay By",
      invoice_amount: "Unrecognized Amount",
      sales_rep: "Remarks",
    });
    expect(getMissingRequiredImportTargets(mapping, headers)).toEqual([]);
    expect(
      getMissingRequiredImportTargets(
        { customer_name: "Client" },
        headers,
      ),
    ).toEqual([
      "invoice_number",
      "invoice_date",
      "due_date",
      "invoice_amount",
    ]);
  });

  it("maps the separate payment export and detects missing payment fields", () => {
    const paymentHeaders = ["Invoice Ref", "Paid On", "Amount", "Memo"];
    const assignments = getSuggestedPaymentImportAssignments(paymentHeaders, {
      invoice_number: "Invoice Ref",
      payment_date: "Paid On",
      paid_amount: "Amount",
    });

    expect(assignments).toEqual({
      "0": "invoice_number",
      "1": "payment_date",
      "2": "amount",
    });
    const mapping = buildPaymentTargetToSourceMapping(
      paymentHeaders,
      assignments,
    );
    expect(mapping).toEqual({
      invoice_number: "Invoice Ref",
      payment_date: "Paid On",
      amount: "Amount",
    });
    expect(getMissingRequiredPaymentImportTargets(mapping, paymentHeaders)).toEqual(
      [],
    );
    expect(
      getMissingRequiredPaymentImportTargets(
        { invoice_number: "Invoice Ref" },
        paymentHeaders,
      ),
    ).toEqual(["payment_date", "amount"]);
  });
});

describe("import BFF requests", () => {
  const csrfToken = "c".repeat(64);
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("document", {
      cookie: `tahseel_csrf_token=${csrfToken}`,
    });
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("sends the preview file, report date, and target mapping as multipart fields", async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify(preview), { status: 200 }),
    );
    const file = new File(["Client,Remarks\n"], "receivables.csv", {
      type: "text/csv",
    });

    await requestImportPreview(file, "2026-12-01", {
      customer_name: "Client",
      invoice_number: "Invoice Number",
    });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [path, init] = fetchMock.mock.calls[0];
    expect(path).toBe("/bff/imports/preview");
    expect(init?.credentials).toBe("same-origin");
    expect(init?.headers).toEqual({ "X-CSRF-Token": csrfToken });
    expect(init?.body).toBeInstanceOf(FormData);
    const body = init?.body as FormData;
    expect((body.get("file") as File).name).toBe("receivables.csv");
    expect(body.get("report_date")).toBe("2026-12-01");
    expect(body.get("mapping")).toBe(
      JSON.stringify({
        customer_name: "Client",
        invoice_number: "Invoice Number",
      }),
    );
  });

  it("sends an optional payments file and its mapping as multipart fields", async () => {
    const paymentsPreview = {
      source_headers: ["Invoice Ref", "Paid On", "Amount"],
      row_count: 1,
      mapped_payments: [],
      errors: [],
      warnings: [],
    };
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          ...preview,
          payments_file: paymentsPreview,
          suggested_payments_mapping: {
            invoice_number: "Invoice Ref",
            payment_date: "Paid On",
            paid_amount: "Amount",
          },
        }),
        { status: 200 },
      ),
    );
    const file = new File(["Client,Invoice Number\n"], "receivables.csv", {
      type: "text/csv",
    });
    const paymentsFile = new File(
      ["Invoice Ref,Paid On,Amount\n"],
      "payments.csv",
      { type: "text/csv" },
    );

    await requestImportPreview(file, "2026-12-01", {}, paymentsFile, {
      invoice_number: "Invoice Ref",
      payment_date: "Paid On",
      amount: "Amount",
    });

    const [, init] = fetchMock.mock.calls[0];
    const body = init?.body as FormData;
    expect((body.get("payments_file") as File).name).toBe("payments.csv");
    expect(JSON.parse(String(body.get("payments_mapping")))).toEqual({
      invoice_number: "Invoice Ref",
      payment_date: "Paid On",
      amount: "Amount",
    });
  });

  it("classifies the exact duplicate-header preview error without classifying other 400s", async () => {
    const file = new File(["Client,Client\n"], "receivables.csv", {
      type: "text/csv",
    });
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          detail:
            "Duplicate source headers are not supported. Rename repeated column names and upload the file again.",
        }),
        { status: 400 },
      ),
    );

    await expect(
      requestImportPreview(file, "2026-12-01", {}),
    ).rejects.toMatchObject({ code: "duplicate_headers" });

    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Invalid file." }), {
        status: 400,
      }),
    );

    await expect(
      requestImportPreview(file, "2026-12-01", {}),
    ).rejects.toMatchObject({ code: "invalid" });
  });

  it("sends explicit confirmation JSON with unchanged source row numbers", async () => {
    const result = {
      customers_created: 1,
      invoices_created: 2,
      payments_created: 0,
      rows_skipped: 1,
      payment_rows_skipped: 0,
    };
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify(result), { status: 200 }),
    );

    await requestImportConfirmation("latest-preview-token", [2, 8], [3, 5]);

    expect(fetchMock).toHaveBeenCalledWith(
      "/bff/imports/confirm",
      expect.objectContaining({
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify({
          preview_token: "latest-preview-token",
          skip_rows: [2, 8],
          skip_payment_rows: [3, 5],
        }),
      }),
    );
  });

  it("recognizes the exact backend invalid or expired preview-token response", async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({ detail: "Preview token is invalid or expired." }),
        { status: 400 },
      ),
    );

    await expect(
      requestImportConfirmation("expired-preview-token", []),
    ).rejects.toMatchObject({ code: "preview_invalid" });
  });

  it("keeps unrelated confirmation 400 responses as ordinary validation errors", async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({ detail: "Invalid import confirmation request." }),
        { status: 400 },
      ),
    );

    await expect(
      requestImportConfirmation("current-preview-token", []),
    ).rejects.toMatchObject({ code: "invalid" });
  });

  it("maps a tagged BFF CSRF rejection separately from other 403 errors", async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Invalid CSRF token" }), {
        status: 403,
        headers: { "X-Tahseel-Error-Code": "csrf_invalid" },
      }),
    );

    await expect(
      requestImportConfirmation("current-preview-token", []),
    ).rejects.toMatchObject({ code: "csrf" });

    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Not permitted" }), {
        status: 403,
      }),
    );

    await expect(
      requestImportConfirmation("current-preview-token", []),
    ).rejects.toMatchObject({ code: "forbidden" });
  });

  it("rejects success responses that do not match the confirmation contract", async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "unexpected" }), { status: 200 }),
    );

    await expect(
      requestImportConfirmation("latest-preview-token", []),
    ).rejects.toMatchObject({ code: "invalid_response" });
  });

  it("does not submit without a valid CSRF cookie", async () => {
    vi.stubGlobal("document", { cookie: "tahseel_csrf_token=invalid" });

    await expect(
      requestImportConfirmation("latest-preview-token", []),
    ).rejects.toBeInstanceOf(ImportApiError);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("preserves optional phone, email, and status target suggestions", () => {
    const allHeaders = [
      "Client",
      "Phone",
      "Email",
      "Status",
    ];
    expect(
      getSuggestedImportAssignments(allHeaders, {
        customer_name: "Client",
        phone: "Phone",
        email: "Email",
        status: "Status",
      }),
    ).toEqual({
      "0": "customer_name",
      "1": "phone",
      "2": "email",
      "3": "status",
    });
  });
});
