export type ImportRowError = {
  row: number;
  field: string;
  reason: string;
};

export type ImportWarning = {
  field: string;
  reason: string;
};

export type ImportMappedRow = {
  row: number;
  [field: string]: number | string;
};

export type ImportPaymentPreview = {
  source_headers: string[];
  row_count: number;
  mapped_payments: ImportMappedRow[];
  errors: ImportRowError[];
  warnings: ImportWarning[];
};

export type ImportPreviewResponse = {
  row_count: number;
  valid_rows: number;
  error_rows: number;
  errors: ImportRowError[];
  warnings: ImportWarning[];
  mapped_rows: ImportMappedRow[];
  summary: {
    customers: number;
    invoices: number;
    payments: number;
    outstanding_balance: string | null;
  };
  source_headers: string[];
  suggested_mapping: Record<string, string>;
  suggested_payments_mapping: Record<string, string> | null;
  payments_file: ImportPaymentPreview | null;
  preview_token: string;
  expires_in_seconds: number;
};

export const requiredImportTargets = [
  "customer_name",
  "invoice_number",
  "invoice_date",
  "due_date",
  "invoice_amount",
] as const;

export const optionalImportTargets = [
  "paid_amount",
  "payment_date",
  "sales_rep",
  "payment_terms",
  "phone",
  "email",
  "status",
] as const;

export const importTargetFields = [
  ...requiredImportTargets,
  ...optionalImportTargets,
] as const;

export type ImportTargetField = (typeof importTargetFields)[number];

export const requiredPaymentImportTargets = [
  "invoice_number",
  "payment_date",
  "amount",
] as const;

export type PaymentImportTargetField =
  (typeof requiredPaymentImportTargets)[number];

export function isImportTargetField(
  value: string,
): value is ImportTargetField {
  return importTargetFields.some((field) => field === value);
}

export function isPaymentImportTargetField(
  value: string,
): value is PaymentImportTargetField {
  return requiredPaymentImportTargets.some((field) => field === value);
}

export function getSuggestedImportAssignments(
  headers: string[],
  suggestions: Record<string, string>,
): Record<string, string> {
  const assignments: Record<string, string> = {};

  for (const [targetValue, source] of Object.entries(suggestions)) {
    if (
      !isImportTargetField(targetValue) ||
      Object.values(assignments).includes(targetValue)
    ) {
      continue;
    }

    const sourceIndex = headers.findIndex(
      (header, index) =>
        header === source && !Object.hasOwn(assignments, String(index)),
    );
    if (sourceIndex >= 0) {
      assignments[String(sourceIndex)] = targetValue;
    }
  }

  return assignments;
}

export function buildTargetToSourceMapping(
  headers: string[],
  assignments: Record<string, string>,
): Record<string, string> {
  const mapping: Record<string, string> = {};

  for (const [sourceIndex, targetValue] of Object.entries(assignments)) {
    if (!isImportTargetField(targetValue)) {
      continue;
    }

    const source = headers[Number(sourceIndex)];
    if (source !== undefined) {
      mapping[targetValue] = source;
    }
  }

  return mapping;
}

export function getMissingRequiredImportTargets(
  mapping: Record<string, string>,
  headers: string[],
): ImportTargetField[] {
  return requiredImportTargets.filter(
    (field) =>
      mapping[field] === undefined ||
      mapping[field] === "" ||
      !headers.includes(mapping[field]),
  );
}

export function getSuggestedPaymentImportAssignments(
  headers: string[],
  suggestions: Record<string, string>,
): Record<string, string> {
  const paymentSuggestions = {
    invoice_number: suggestions.invoice_number,
    payment_date: suggestions.payment_date,
    amount:
      suggestions.amount ??
      suggestions.paid_amount ??
      suggestions.invoice_amount,
  };
  const assignments: Record<string, string> = {};

  for (const field of requiredPaymentImportTargets) {
    const source = paymentSuggestions[field];
    if (!source) {
      continue;
    }

    const sourceIndex = headers.findIndex(
      (header, index) =>
        header === source && !Object.hasOwn(assignments, String(index)),
    );
    if (sourceIndex >= 0) {
      assignments[String(sourceIndex)] = field;
    }
  }

  return assignments;
}

export function buildPaymentTargetToSourceMapping(
  headers: string[],
  assignments: Record<string, string>,
): Record<string, string> {
  const mapping: Record<string, string> = {};

  for (const [sourceIndex, targetValue] of Object.entries(assignments)) {
    if (!isPaymentImportTargetField(targetValue)) {
      continue;
    }

    const source = headers[Number(sourceIndex)];
    if (source !== undefined) {
      mapping[targetValue] = source;
    }
  }

  return mapping;
}

export function getMissingRequiredPaymentImportTargets(
  mapping: Record<string, string>,
  headers: string[],
): PaymentImportTargetField[] {
  return requiredPaymentImportTargets.filter(
    (field) =>
      mapping[field] === undefined ||
      mapping[field] === "" ||
      !headers.includes(mapping[field]),
  );
}

export type ImportConfirmationResponse = {
  customers_created: number;
  invoices_created: number;
  payments_created: number;
  rows_skipped: number;
  payment_rows_skipped: number;
};

export type ImportApiErrorCode =
  | "csrf"
  | "unauthorized"
  | "forbidden"
  | "invalid"
  | "conflict"
  | "file_too_large"
  | "unavailable"
  | "invalid_response"
  | "network"
  | "request"
  | "preview_invalid"
  | "duplicate_headers";

export class ImportApiError extends Error {
  constructor(readonly code: ImportApiErrorCode) {
    super(code);
    this.name = "ImportApiError";
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNonNegativeInteger(value: unknown): value is number {
  return Number.isInteger(value) && typeof value === "number" && value >= 0;
}

function isStringRecord(value: unknown): value is Record<string, string> {
  return (
    isRecord(value) &&
    Object.values(value).every((item) => typeof item === "string")
  );
}

function isRowError(value: unknown): value is ImportRowError {
  return (
    isRecord(value) &&
    isNonNegativeInteger(value.row) &&
    typeof value.field === "string" &&
    typeof value.reason === "string"
  );
}

function isWarning(value: unknown): value is ImportWarning {
  return (
    isRecord(value) &&
    typeof value.field === "string" &&
    typeof value.reason === "string"
  );
}

function isMappedRow(value: unknown): value is ImportMappedRow {
  return (
    isRecord(value) &&
    isNonNegativeInteger(value.row) &&
    Object.entries(value).every(
      ([field, item]) =>
        field === "row" ? isNonNegativeInteger(item) : typeof item === "string",
    )
  );
}

function isPaymentPreview(value: unknown): value is ImportPaymentPreview {
  return (
    isRecord(value) &&
    Array.isArray(value.source_headers) &&
    value.source_headers.every((header) => typeof header === "string") &&
    isNonNegativeInteger(value.row_count) &&
    Array.isArray(value.mapped_payments) &&
    value.mapped_payments.every(isMappedRow) &&
    Array.isArray(value.errors) &&
    value.errors.every(isRowError) &&
    Array.isArray(value.warnings) &&
    value.warnings.every(isWarning)
  );
}

export function isImportPreviewResponse(
  value: unknown,
): value is ImportPreviewResponse {
  if (
    !isRecord(value) ||
    !isNonNegativeInteger(value.row_count) ||
    !isNonNegativeInteger(value.valid_rows) ||
    !isNonNegativeInteger(value.error_rows) ||
    !Array.isArray(value.errors) ||
    !value.errors.every(isRowError) ||
    !Array.isArray(value.warnings) ||
    !value.warnings.every(isWarning) ||
    !Array.isArray(value.mapped_rows) ||
    !value.mapped_rows.every(isMappedRow) ||
    !isRecord(value.summary) ||
    !isNonNegativeInteger(value.summary.customers) ||
    !isNonNegativeInteger(value.summary.invoices) ||
    !isNonNegativeInteger(value.summary.payments) ||
    (value.summary.outstanding_balance !== null &&
      typeof value.summary.outstanding_balance !== "string") ||
    !Array.isArray(value.source_headers) ||
    !value.source_headers.every((header) => typeof header === "string") ||
    !isStringRecord(value.suggested_mapping) ||
    (value.suggested_payments_mapping !== null &&
      !isStringRecord(value.suggested_payments_mapping)) ||
    (value.payments_file !== null && !isPaymentPreview(value.payments_file)) ||
    typeof value.preview_token !== "string" ||
    !value.preview_token ||
    !isNonNegativeInteger(value.expires_in_seconds)
  ) {
    return false;
  }

  return true;
}

function isImportConfirmationResponse(
  value: unknown,
): value is ImportConfirmationResponse {
  return (
    isRecord(value) &&
    isNonNegativeInteger(value.customers_created) &&
    isNonNegativeInteger(value.invoices_created) &&
    isNonNegativeInteger(value.payments_created) &&
    isNonNegativeInteger(value.rows_skipped) &&
    isNonNegativeInteger(value.payment_rows_skipped)
  );
}

function readCsrfToken(): string | null {
  if (typeof document === "undefined") {
    return null;
  }

  const cookie = document.cookie
    .split("; ")
    .find((item) => item.startsWith("tahseel_csrf_token="));
  const token = cookie?.slice("tahseel_csrf_token=".length);

  return token && /^[a-f0-9]{64}$/.test(token) ? token : null;
}

function importErrorCodeForStatus(status: number): ImportApiErrorCode {
  if (status === 401) {
    return "unauthorized";
  }
  if (status === 403) {
    return "forbidden";
  }
  if (status === 409) {
    return "conflict";
  }
  if (status === 413) {
    return "file_too_large";
  }
  if (status === 400 || status === 422) {
    return "invalid";
  }
  if (status >= 500) {
    return "unavailable";
  }
  return "request";
}

async function readImportResponse<T>(
  response: Response,
  isValid: (value: unknown) => value is T,
  options: {
    recognizeInvalidPreviewToken?: boolean;
    recognizeDuplicateHeaders?: boolean;
  } = {},
): Promise<T> {
  if (!response.ok) {
    if (response.headers.get("x-tahseel-error-code") === "csrf_invalid") {
      throw new ImportApiError("csrf");
    }

    if (response.status === 404 && options.recognizeInvalidPreviewToken) {
      throw new ImportApiError("preview_invalid");
    }

    if (
      response.status === 400 &&
      (options.recognizeInvalidPreviewToken ||
        options.recognizeDuplicateHeaders)
    ) {
      let errorBody: unknown;
      try {
        errorBody = await response.clone().json();
      } catch {
        errorBody = null;
      }

      if (
        options.recognizeInvalidPreviewToken &&
        isRecord(errorBody) &&
        errorBody.detail === "Preview token is invalid or expired."
      ) {
        throw new ImportApiError("preview_invalid");
      }

      if (
        options.recognizeDuplicateHeaders &&
        isRecord(errorBody) &&
        errorBody.detail ===
          "Duplicate source headers are not supported. Rename repeated column names and upload the file again."
      ) {
        throw new ImportApiError("duplicate_headers");
      }
    }

    throw new ImportApiError(importErrorCodeForStatus(response.status));
  }

  let value: unknown;
  try {
    value = await response.json();
  } catch {
    throw new ImportApiError("invalid_response");
  }

  if (!isValid(value)) {
    throw new ImportApiError("invalid_response");
  }

  return value;
}

export async function requestImportPreview(
  file: File,
  reportDate: string,
  mapping: Record<string, string>,
  paymentsFile?: File | null,
  paymentsMapping: Record<string, string> = {},
): Promise<ImportPreviewResponse> {
  const csrfToken = readCsrfToken();
  if (!csrfToken) {
    throw new ImportApiError("csrf");
  }

  const body = new FormData();
  body.append("file", file, file.name);
  body.append("report_date", reportDate);
  body.append("mapping", JSON.stringify(mapping));
  if (paymentsFile) {
    body.append("payments_file", paymentsFile, paymentsFile.name);
    body.append("payments_mapping", JSON.stringify(paymentsMapping));
  }

  let response: Response;
  try {
    response = await fetch("/bff/imports/preview", {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: { "X-CSRF-Token": csrfToken },
      body,
    });
  } catch {
    throw new ImportApiError("network");
  }

  return readImportResponse(response, isImportPreviewResponse, {
    recognizeDuplicateHeaders: true,
  });
}

export async function requestImportConfirmation(
  previewToken: string,
  skipRows: number[],
  skipPaymentRows: number[] = [],
): Promise<ImportConfirmationResponse> {
  const csrfToken = readCsrfToken();
  if (!csrfToken) {
    throw new ImportApiError("csrf");
  }

  let response: Response;
  try {
    response = await fetch("/bff/imports/confirm", {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrfToken,
      },
      body: JSON.stringify({
        preview_token: previewToken,
        skip_rows: skipRows,
        skip_payment_rows: skipPaymentRows,
      }),
    });
  } catch {
    throw new ImportApiError("network");
  }

  return readImportResponse(
    response,
    isImportConfirmationResponse,
    { recognizeInvalidPreviewToken: true },
  );
}
