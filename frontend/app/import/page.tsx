"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";

import { CustomerPageFrame } from "../customers/customer-page-frame";
import { useAuth } from "../components/auth-provider";
import { useLocale } from "../i18n/locale-provider";
import type { TranslationKey } from "../i18n/dictionaries";
import {
  formatDate,
  formatExactCurrency,
  formatNumber,
} from "../i18n/formatters";
import {
  buildPaymentTargetToSourceMapping,
  buildTargetToSourceMapping,
  getMissingRequiredPaymentImportTargets,
  getMissingRequiredImportTargets,
  getSuggestedPaymentImportAssignments,
  getSuggestedImportAssignments,
  ImportApiError,
  isImportTargetField,
  isPaymentImportTargetField,
  optionalImportTargets,
  requiredImportTargets,
  requiredPaymentImportTargets,
  requestImportConfirmation,
  requestImportPreview,
  type ImportApiErrorCode,
  type ImportConfirmationResponse,
  type ImportMappedRow,
  type ImportPreviewResponse,
  type ImportRowError,
  type ImportTargetField,
  type ImportWarning,
  type PaymentImportTargetField,
} from "./import-api";

type Step = 1 | 2 | 3 | 4;
type LocalError =
  | "upload_required"
  | "required_mapping"
  | "required_payment_mapping";
type MappingTargetField = ImportTargetField | PaymentImportTargetField;

const stepKeys: Record<Step, TranslationKey> = {
  1: "import.step.upload",
  2: "import.step.map",
  3: "import.step.validate",
  4: "import.step.preview",
};

const fieldLabelKeys: Record<MappingTargetField, TranslationKey> = {
  customer_name: "import.field.customerName",
  invoice_number: "import.field.invoiceNumber",
  invoice_date: "import.field.invoiceDate",
  due_date: "import.field.dueDate",
  invoice_amount: "import.field.invoiceAmount",
  paid_amount: "import.field.paidAmount",
  payment_date: "import.field.paymentDate",
  amount: "import.field.paymentAmount",
  sales_rep: "import.field.salesRep",
  payment_terms: "import.field.paymentTerms",
  phone: "import.field.phone",
  email: "import.field.email",
  status: "import.field.status",
};

const validationFieldKeys = new Map<string, TranslationKey>([
  ["columns", "import.validation.field.columns"],
  ["record", "import.validation.field.record"],
  ["mapping", "import.validation.field.mapping"],
  ["payment", "import.validation.field.payment"],
]);

const validationReasonKeys = new Map<string, TranslationKey>([
  ["Unknown target field.", "import.validation.reason.unknownTargetField"],
  [
    "Required field is not mapped.",
    "import.validation.reason.requiredFieldNotMapped",
  ],
  ["Required value is missing.", "import.validation.reason.requiredValueMissing"],
  [
    "Customer name and invoice number must not be blank.",
    "import.validation.reason.blankCustomerInvoice",
  ],
  [
    "Invoice amount must be positive with at most two fractional digits.",
    "import.validation.reason.invoiceAmountInvalid",
  ],
  [
    "Due date cannot precede invoice date.",
    "import.validation.reason.dueDatePrecedesInvoiceDate",
  ],
  [
    "Payment amount and payment date must both be provided.",
    "import.validation.reason.paymentPairRequired",
  ],
  [
    "Payment amount must be positive with at most two fractional digits.",
    "import.validation.reason.paymentAmountInvalid",
  ],
  [
    "Payment date cannot precede invoice date.",
    "import.validation.reason.paymentDatePrecedesInvoiceDate",
  ],
  [
    "Required payment field is not mapped.",
    "import.validation.reason.requiredPaymentFieldNotMapped",
  ],
  [
    "Only invoice_number, payment_date, and amount can be mapped from a payments file.",
    "import.validation.reason.onlyPaymentFields",
  ],
  ["Invalid value.", "import.validation.reason.invalidValue"],
]);

const dynamicValidationReasons: Array<{
  prefix: string;
  suffix: string;
  key: TranslationKey;
}> = [
  {
    prefix: "Duplicate invoice number: ",
    suffix: ".",
    key: "import.validation.reason.duplicateInvoiceNumber",
  },
  {
    prefix: "Invoice ",
    suffix: " already exists for this tenant.",
    key: "import.validation.reason.invoiceAlreadyExists",
  },
  {
    prefix: "Unmapped source column: ",
    suffix: "",
    key: "import.validation.reason.unmappedSourceColumn",
  },
  {
    prefix: "Unmapped payment column: ",
    suffix: "",
    key: "import.validation.reason.unmappedPaymentColumn",
  },
  {
    prefix: "Missing payment fields: ",
    suffix: ".",
    key: "import.validation.reason.missingPaymentFields",
  },
  {
    prefix: "Unknown invoice reference: ",
    suffix: ".",
    key: "import.validation.reason.unknownInvoiceReference",
  },
  {
    prefix: "Customer ",
    suffix:
      " has different sales representatives; the last valid row will be kept.",
    key: "import.validation.reason.salesRepresentativeConflict",
  },
];

const apiErrorKeys: Record<ImportApiErrorCode, TranslationKey> = {
  csrf: "import.error.csrf",
  unauthorized: "import.error.unauthorized",
  forbidden: "import.error.forbidden",
  invalid: "import.error.invalid",
  conflict: "import.error.conflict",
  file_too_large: "import.error.fileTooLarge",
  unavailable: "import.error.unavailable",
  invalid_response: "import.error.invalidResponse",
  network: "import.error.network",
  request: "import.error.generic",
  preview_invalid: "import.error.previewInvalid",
  duplicate_headers: "import.error.duplicateHeaders",
};

function getImportErrorCode(error: unknown): ImportApiErrorCode {
  return error instanceof ImportApiError ? error.code : "network";
}

function getTargetLabel(
  fieldName: string,
  translate: (key: TranslationKey) => string,
): string {
  if (isImportTargetField(fieldName)) {
    return translate(fieldLabelKeys[fieldName]);
  }
  if (isPaymentImportTargetField(fieldName)) {
    return translate(fieldLabelKeys[fieldName]);
  }

  const key = validationFieldKeys.get(fieldName);
  return key ? translate(key) : fieldName;
}

function getValidationReason(
  reason: string,
  translate: (key: TranslationKey) => string,
): string {
  const key = validationReasonKeys.get(reason);
  if (key) {
    return translate(key);
  }

  for (const pattern of dynamicValidationReasons) {
    if (!reason.startsWith(pattern.prefix) || !reason.endsWith(pattern.suffix)) {
      continue;
    }

    const value = reason.slice(
      pattern.prefix.length,
      reason.length - pattern.suffix.length,
    );
    if (value) {
      return translate(pattern.key).replace("{value}", () => value);
    }
  }

  return reason;
}

function ImportWorkspace() {
  const { user, refreshSession } = useAuth();
  const { locale, t } = useLocale();
  const [step, setStep] = useState<Step>(1);
  const [file, setFile] = useState<File | null>(null);
  const [paymentsFile, setPaymentsFile] = useState<File | null>(null);
  const [reportDate, setReportDate] = useState("");
  const [sourceHeaders, setSourceHeaders] = useState<string[]>([]);
  const [paymentSourceHeaders, setPaymentSourceHeaders] = useState<string[]>(
    [],
  );
  const [suggestedMapping, setSuggestedMapping] = useState<
    Record<string, string>
  >({});
  const [assignments, setAssignments] = useState<Record<string, string>>({});
  const [suggestedPaymentMapping, setSuggestedPaymentMapping] = useState<
    Record<string, string>
  >({});
  const [paymentAssignments, setPaymentAssignments] = useState<
    Record<string, string>
  >({});
  const [preview, setPreview] = useState<ImportPreviewResponse | null>(null);
  const [skipRows, setSkipRows] = useState<number[]>([]);
  const [skipPaymentRows, setSkipPaymentRows] = useState<number[]>([]);
  const [localError, setLocalError] = useState<LocalError | null>(null);
  const [apiError, setApiError] = useState<ImportApiErrorCode | null>(null);
  const [busy, setBusy] = useState<"preview" | "confirm" | null>(null);
  const [confirmation, setConfirmation] =
    useState<ImportConfirmationResponse | null>(null);
  const [draggingZone, setDraggingZone] = useState<
    "receivables" | "payments" | null
  >(null);
  const stepHeadingRef = useRef<HTMLHeadingElement>(null);
  const receivablesInputRef = useRef<HTMLInputElement>(null);
  const paymentsInputRef = useRef<HTMLInputElement>(null);
  const shouldFocusStepRef = useRef(false);
  const previewInFlightRef = useRef(false);
  const confirmInFlightRef = useRef(false);

  useEffect(() => {
    if (!shouldFocusStepRef.current) {
      return;
    }
    shouldFocusStepRef.current = false;
    stepHeadingRef.current?.focus();
  }, [step]);

  function transitionToStep(nextStep: Step) {
    shouldFocusStepRef.current = true;
    setStep(nextStep);
  }

  const mapping = useMemo(
    () => buildTargetToSourceMapping(sourceHeaders, assignments),
    [assignments, sourceHeaders],
  );
  const paymentMapping = useMemo(
    () =>
      buildPaymentTargetToSourceMapping(
        paymentSourceHeaders,
        paymentAssignments,
      ),
    [paymentAssignments, paymentSourceHeaders],
  );
  const missingRequired = getMissingRequiredImportTargets(
    mapping,
    sourceHeaders,
  );
  const missingPaymentRequired = getMissingRequiredPaymentImportTargets(
    paymentMapping,
    paymentSourceHeaders,
  );
  const globalErrors = preview?.errors.filter((error) => error.row === 0) ?? [];
  const rowErrors =
    preview?.errors.filter((error) => error.row > 0) ?? [];
  const skippableRows = Array.from(
    new Set(rowErrors.filter((error) => error.row >= 2).map((error) => error.row)),
  ).sort((left, right) => left - right);
  const unsupportedRowErrors = rowErrors.filter((error) => error.row < 2);
  const paymentErrors = preview?.payments_file?.errors ?? [];
  const globalPaymentErrors = paymentErrors.filter((error) => error.row === 0);
  const paymentRowErrors = paymentErrors.filter((error) => error.row > 0);
  const skippablePaymentRows = Array.from(
    new Set(
      paymentRowErrors
        .filter((error) => error.row >= 2)
        .map((error) => error.row),
    ),
  ).sort((left, right) => left - right);
  const unsupportedPaymentRowErrors = paymentRowErrors.filter(
    (error) => error.row < 2,
  );
  const allErrorsHandled =
    globalErrors.length === 0 &&
    unsupportedRowErrors.length === 0 &&
    skippableRows.every((row) => skipRows.includes(row)) &&
    globalPaymentErrors.length === 0 &&
    unsupportedPaymentRowErrors.length === 0 &&
    skippablePaymentRows.every((row) => skipPaymentRows.includes(row));

  function resetPreviewState() {
    setSourceHeaders([]);
    setPaymentSourceHeaders([]);
    setSuggestedMapping({});
    setSuggestedPaymentMapping({});
    setAssignments({});
    setPaymentAssignments({});
    setPreview(null);
    setSkipRows([]);
    setSkipPaymentRows([]);
    setConfirmation(null);
    setLocalError(null);
    setApiError(null);
  }

  function resetForNewImport() {
    setFile(null);
    setPaymentsFile(null);
    setReportDate("");
    if (receivablesInputRef.current) {
      receivablesInputRef.current.value = "";
    }
    if (paymentsInputRef.current) {
      paymentsInputRef.current.value = "";
    }
    resetPreviewState();
    transitionToStep(1);
  }

  function handleUseToday() {
    const now = new Date();
    const year = now.getFullYear();
    const month = String(now.getMonth() + 1).padStart(2, "0");
    const day = String(now.getDate()).padStart(2, "0");
    resetPreviewState();
    setReportDate(`${year}-${month}-${day}`);
  }

  function handleDownloadTemplate() {
    const headers = [
      "customer_name",
      "invoice_number",
      "invoice_date",
      "due_date",
      "invoice_amount",
      "paid_amount",
      "payment_date",
      "sales_rep",
      "payment_terms",
      "phone",
      "email",
      "status",
    ].join(",");
    const sample = [
      "شركة النيل للتجارة",
      "INV-2026-001",
      "2026-11-01",
      "2026-12-01",
      "25000",
      "10000",
      "2026-11-20",
      "أحمد سالم",
      "Net 30",
      "+201001234567",
      "accounts@nile-trade.example",
      "open",
    ].join(",");
    const csv = `\uFEFF${headers}\n${sample}\n`;
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "tahseel-receivables-template.csv";
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  }

  async function loadPreview(
    mappingToSubmit: Record<string, string>,
    nextStep: 2 | 3,
  ) {
    if (previewInFlightRef.current) {
      return;
    }
    if (!file || !reportDate) {
      setLocalError("upload_required");
      return;
    }

    previewInFlightRef.current = true;
    setApiError(null);
    setLocalError(null);
    setBusy("preview");
    try {
      const response = await requestImportPreview(
        file,
        reportDate,
        mappingToSubmit,
        paymentsFile,
        nextStep === 2 ? {} : paymentMapping,
      );
      setPreview(response);
      setSourceHeaders(response.source_headers);
      setPaymentSourceHeaders(response.payments_file?.source_headers ?? []);
      setSuggestedMapping(response.suggested_mapping);
      setSuggestedPaymentMapping(response.suggested_payments_mapping ?? {});
      setSkipRows([]);
      setSkipPaymentRows([]);
      setConfirmation(null);
      if (nextStep === 2) {
        setAssignments(
          getSuggestedImportAssignments(
            response.source_headers,
            response.suggested_mapping,
          ),
        );
        setPaymentAssignments(
          response.payments_file && response.suggested_payments_mapping
            ? getSuggestedPaymentImportAssignments(
                response.payments_file.source_headers,
                response.suggested_payments_mapping,
              )
            : {},
        );
      }
      transitionToStep(nextStep);
    } catch (error) {
      const code = getImportErrorCode(error);
      if (code === "unauthorized") {
        setApiError(code);
        await refreshSession({ preserveOnUnauthorized: true });
      } else {
        setApiError(code);
      }
    } finally {
      previewInFlightRef.current = false;
      setBusy(null);
    }
  }

  function submitUpload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file || !reportDate) {
      setLocalError("upload_required");
      return;
    }
    resetPreviewState();
    void loadPreview({}, 2);
  }

  function submitMapping() {
    if (missingRequired.length > 0) {
      setLocalError("required_mapping");
      setApiError(null);
      return;
    }
    if (paymentsFile && missingPaymentRequired.length > 0) {
      setLocalError("required_payment_mapping");
      setApiError(null);
      return;
    }

    setPreview(null);
    void loadPreview(mapping, 3);
  }

  function changeAssignment(sourceIndex: number, targetValue: string) {
    setAssignments((current) => {
      const next = { ...current };
      if (targetValue) {
        next[String(sourceIndex)] = targetValue;
      } else {
        delete next[String(sourceIndex)];
      }
      return next;
    });
    setPreview(null);
    setSkipRows([]);
    setSkipPaymentRows([]);
    setLocalError(null);
    setApiError(null);
    setStep(2);
  }

  function changePaymentAssignment(sourceIndex: number, targetValue: string) {
    setPaymentAssignments((current) => {
      const next = { ...current };
      if (targetValue) {
        next[String(sourceIndex)] = targetValue;
      } else {
        delete next[String(sourceIndex)];
      }
      return next;
    });
    setPreview(null);
    setSkipRows([]);
    setSkipPaymentRows([]);
    setLocalError(null);
    setApiError(null);
    setStep(2);
  }

  function toggleSkippedRow(row: number) {
    setSkipRows((current) =>
      current.includes(row)
        ? current.filter((value) => value !== row)
        : [...current, row].sort((left, right) => left - right),
    );
  }

  function toggleSkippedPaymentRow(row: number) {
    setSkipPaymentRows((current) =>
      current.includes(row)
        ? current.filter((value) => value !== row)
        : [...current, row].sort((left, right) => left - right),
    );
  }

  async function confirmImport() {
    if (confirmInFlightRef.current || !preview || !allErrorsHandled || confirmation) {
      return;
    }

    confirmInFlightRef.current = true;
    setApiError(null);
    setBusy("confirm");
    try {
      const result = await requestImportConfirmation(
        preview.preview_token,
        [...skipRows].sort((left, right) => left - right),
        [...skipPaymentRows].sort((left, right) => left - right),
      );
      setConfirmation(result);
    } catch (error) {
      const code = getImportErrorCode(error);
      if (code === "unauthorized") {
        setApiError(code);
        await refreshSession({ preserveOnUnauthorized: true });
      } else if (code === "preview_invalid") {
        setPreview(null);
        setSkipRows([]);
        setSkipPaymentRows([]);
        transitionToStep(2);
        setApiError(code);
      } else {
        setApiError(code);
      }
    } finally {
      confirmInFlightRef.current = false;
      setBusy(null);
    }
  }

  if (!user || (user.role !== "owner" && user.role !== "finance_manager")) {
    return (
      <section className="import-message" role="alert">
        {t("import.accessDenied")}
      </section>
    );
  }

  const displayRows =
    preview?.mapped_rows
      .filter((row) => !skipRows.includes(row.row))
      .slice(0, 5) ?? [];
  const displayPaymentRows =
    preview?.payments_file?.mapped_payments
      .filter((row) => !skipPaymentRows.includes(row.row))
      .slice(0, 5) ?? [];

  function rowValue(row: ImportMappedRow, field: string): string {
    const value = row[field];
    return typeof value === "string" ? value : "";
  }

  function formatImportDate(value: string): string {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) {
      return value;
    }

    const parsed = new Date(`${value}T00:00:00.000Z`);
    if (
      Number.isNaN(parsed.getTime()) ||
      parsed.toISOString().slice(0, 10) !== value
    ) {
      return value;
    }

    return formatDate(parsed, locale);
  }

  function formatImportAmount(value: string): string {
    return /^-?\d+(?:\.\d+)?$/.test(value.trim())
      ? formatExactCurrency(value, locale)
      : value;
  }

  function getPaymentSuggestionsForUi(): Record<string, string> {
    return {
      invoice_number: suggestedPaymentMapping.invoice_number ?? "",
      payment_date: suggestedPaymentMapping.payment_date ?? "",
      amount:
        suggestedPaymentMapping.amount ??
        suggestedPaymentMapping.paid_amount ??
        suggestedPaymentMapping.invoice_amount ??
        "",
    };
  }

  function renderMappingPanel(options: {
    idPrefix: string;
    titleKey: TranslationKey;
    tableLabelKey: TranslationKey;
    filename: string;
    filenameLabelKey: TranslationKey;
    instructionsKey: TranslationKey;
    headers: string[];
    assignments: Record<string, string>;
    suggestions: Record<string, string>;
    requiredTargets: readonly MappingTargetField[];
    optionalTargets?: readonly MappingTargetField[];
    onChange: (sourceIndex: number, targetValue: string) => void;
  }) {
    const assignedSourceIndicesByTarget = new Map<string, Set<string>>();
    for (const [sourceIndex, target] of Object.entries(options.assignments)) {
      if (!target) {
        continue;
      }

      let assignedSourceIndices = assignedSourceIndicesByTarget.get(target);
      if (!assignedSourceIndices) {
        assignedSourceIndices = new Set<string>();
        assignedSourceIndicesByTarget.set(target, assignedSourceIndices);
      }
      assignedSourceIndices.add(sourceIndex);
    }

    const isAssignedElsewhere = (sourceKey: string, field: string) => {
      const assignedSourceIndices = assignedSourceIndicesByTarget.get(field);
      return (
        assignedSourceIndices !== undefined &&
        (assignedSourceIndices.size > 1 || !assignedSourceIndices.has(sourceKey))
      );
    };

    return (
      <section
        className="import-panel"
        aria-labelledby={`${options.idPrefix}-panel-title`}
      >
        <h3 id={`${options.idPrefix}-panel-title`}>{t(options.titleKey)}</h3>
        <p className="import-file-name">
          <strong>{t(options.filenameLabelKey)}</strong>{" "}
          <span dir="auto">{options.filename}</span>
        </p>
        <p className="import-hint">{t(options.instructionsKey)}</p>
        <div
          className="import-table-scroll"
          role="region"
          aria-label={t(options.tableLabelKey)}
          tabIndex={0}
        >
          <table className="import-source-table">
            <thead>
              <tr>
                <th scope="col">{t("import.map.sourceColumn")}</th>
                <th scope="col">{t("import.map.targetField")}</th>
                <th scope="col">{t("import.map.suggestion")}</th>
              </tr>
            </thead>
            <tbody>
              {options.headers.map((header, sourceIndex) => {
                const sourceKey = String(sourceIndex);
                const selectedTarget = options.assignments[sourceKey] ?? "";
                const suggestedTarget = Object.entries(options.suggestions).find(
                  ([target, source]) =>
                    source === header && selectedTarget === target,
                )?.[0];
                const labelHeader =
                  header || t("import.map.blankHeader");

                return (
                  <tr key={`${sourceIndex}-${header}`}>
                    <th scope="row" dir="auto">
                      {labelHeader}
                    </th>
                    <td>
                      <label
                        className="sr-only"
                        htmlFor={`${options.idPrefix}-target-${sourceIndex}`}
                      >
                        {t("import.map.targetFor")} {labelHeader}
                      </label>
                      <select
                        id={`${options.idPrefix}-target-${sourceIndex}`}
                        value={selectedTarget}
                        disabled={busy !== null || confirmation !== null}
                        onChange={(event) =>
                          options.onChange(sourceIndex, event.target.value)
                        }
                      >
                        <option value="">{t("import.map.unmapped")}</option>
                        {options.requiredTargets.length > 0 && (
                          <optgroup label={t("import.map.requiredGroup")}>
                          {options.requiredTargets.map((field) => {
                            const assignedElsewhere = isAssignedElsewhere(
                              sourceKey,
                              field,
                            );
                            return (
                              <option
                                key={field}
                                value={field}
                                disabled={assignedElsewhere}
                              >
                                {t(fieldLabelKeys[field])}
                              </option>
                            );
                          })}
                          </optgroup>
                        )}
                        {(options.optionalTargets?.length ?? 0) > 0 && (
                          <optgroup label={t("import.map.optionalGroup")}>
                          {options.optionalTargets?.map((field) => {
                            const assignedElsewhere = isAssignedElsewhere(
                              sourceKey,
                              field,
                            );
                            return (
                              <option
                                key={field}
                                value={field}
                                disabled={assignedElsewhere}
                              >
                                {t(fieldLabelKeys[field])}
                              </option>
                            );
                          })}
                          </optgroup>
                        )}
                      </select>
                    </td>
                    <td>
                      {selectedTarget && suggestedTarget === selectedTarget && (
                        <span className="import-suggestion">
                          {t("import.map.suggested")}
                        </span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {options.headers.length === 0 && (
          <p className="import-hint" role="status">
            {t("import.map.noHeaders")}
          </p>
        )}
      </section>
    );
  }

  function renderMappingPanels() {
    return (
      <>
        {renderMappingPanel({
          idPrefix: "import-map",
          titleKey: "import.map.panelTitle",
          tableLabelKey: "import.map.tableLabel",
          filename: file?.name ?? "",
          filenameLabelKey: "import.upload.fileName",
          instructionsKey: "import.map.instructions",
          headers: sourceHeaders,
          assignments,
          suggestions: suggestedMapping,
          requiredTargets: requiredImportTargets,
          optionalTargets: optionalImportTargets,
          onChange: changeAssignment,
        })}
        {paymentsFile &&
          renderMappingPanel({
            idPrefix: "import-payment-map",
            titleKey: "import.map.paymentPanelTitle",
            tableLabelKey: "import.map.paymentTableLabel",
            filename: paymentsFile.name,
            filenameLabelKey: "import.upload.paymentsFileName",
            instructionsKey: "import.map.paymentInstructions",
            headers: paymentSourceHeaders,
            assignments: paymentAssignments,
            suggestions: getPaymentSuggestionsForUi(),
            requiredTargets: requiredPaymentImportTargets,
            onChange: changePaymentAssignment,
          })}
      </>
    );
  }

  function renderValidationPanel() {
    if (!preview) {
      return null;
    }

    function renderErrors(
      errors: ImportRowError[],
      selectedRows: number[],
      toggleRow: (row: number) => void,
      skipLabel: TranslationKey,
    ) {
      if (errors.length === 0) {
        return (
          <p className="import-success-note" role="status">
            {t("import.validation.noErrors")}
          </p>
        );
      }

      const rowsWithSkipControl = new Set<number>();
      return (
        <ul className="import-findings">
          {errors.map((error, index) => {
            const hasSkipControl = rowsWithSkipControl.has(error.row);
            if (error.row >= 2) {
              rowsWithSkipControl.add(error.row);
            }

            return (
              <li key={`${error.row}-${error.field}-${index}`}>
                <div>
                  <strong>
                    {error.row === 0
                      ? t("import.validation.fileError")
                      : `${t("import.validation.sourceRow")} ${error.row}`}
                  </strong>
                  <span>{getTargetLabel(error.field, t)}</span>
                  <span dir="auto">
                    {getValidationReason(error.reason, t)}
                  </span>
                </div>
                {error.row >= 2 &&
                  !hasSkipControl &&
                  confirmation === null && (
                    <label className="import-skip-row">
                      <input
                        type="checkbox"
                        checked={selectedRows.includes(error.row)}
                        disabled={busy !== null}
                        onChange={() => toggleRow(error.row)}
                      />
                      {t(skipLabel)} {error.row}
                    </label>
                  )}
              </li>
            );
          })}
        </ul>
      );
    }

    function renderWarnings(warnings: ImportWarning[]) {
      if (warnings.length === 0) {
        return <p>{t("import.validation.noWarnings")}</p>;
      }

      return (
        <ul className="import-findings">
          {warnings.map((warning, index) => (
            <li key={`${warning.field}-${index}`}>
              <strong dir="auto">{getTargetLabel(warning.field, t)}</strong>
              <span dir="auto">
                {getValidationReason(warning.reason, t)}
              </span>
            </li>
          ))}
        </ul>
      );
    }

    return (
      <section className="import-panel" aria-labelledby="import-validation-title">
        <h3 id="import-validation-title">{t("import.validation.title")}</h3>
        <div className="import-validation">
          <div className="policies-subpanel-head">
            <h4 id="import-errors-title">{t("import.validation.errors")}</h4>
            {skippableRows.length > 1 && confirmation === null && (
              <button
                type="button"
                className="le-btn-secondary le-btn-sm"
                disabled={busy !== null}
                onClick={() => setSkipRows(skippableRows)}
              >
                {t("import.validation.skipAllRows").replace(
                  "{count}",
                  formatNumber(skippableRows.length, locale),
                )}
              </button>
            )}
          </div>
          {renderErrors(
            preview.errors,
            skipRows,
            toggleSkippedRow,
            "import.validation.skipRow",
          )}
          {globalErrors.length > 0 && (
            <p className="import-hint">
              {t("import.validation.globalCannotSkip")}
            </p>
          )}
        </div>

        <div className="import-validation">
          <h4 id="import-warnings-title">{t("import.validation.warnings")}</h4>
          {renderWarnings(preview.warnings)}
        </div>
        <p className="import-hint">
          {t("import.validation.rowsRead")}{" "}
          {formatNumber(preview.row_count, locale)}
        </p>
        {preview.payments_file && (
          <div className="import-validation">
            <h4>{t("import.validation.paymentFileTitle")}</h4>
            <div className="policies-subpanel-head">
              <h5>{t("import.validation.errors")}</h5>
              {skippablePaymentRows.length > 1 && confirmation === null && (
                <button
                  type="button"
                  className="le-btn-secondary le-btn-sm"
                  disabled={busy !== null}
                  onClick={() => setSkipPaymentRows(skippablePaymentRows)}
                >
                  {t("import.validation.skipAllPaymentRows").replace(
                    "{count}",
                    formatNumber(skippablePaymentRows.length, locale),
                  )}
                </button>
              )}
            </div>
            {renderErrors(
              preview.payments_file.errors,
              skipPaymentRows,
              toggleSkippedPaymentRow,
              "import.validation.skipPaymentRow",
            )}
            {globalPaymentErrors.length > 0 && (
              <p className="import-hint">
                {t("import.validation.globalCannotSkip")}
              </p>
            )}
            <h5>{t("import.validation.warnings")}</h5>
            {renderWarnings(preview.payments_file.warnings)}
            <p className="import-hint">
              {t("import.validation.paymentRowsRead")}{" "}
              {formatNumber(preview.payments_file.row_count, locale)}
            </p>
          </div>
        )}
      </section>
    );
  }

  function renderPreviewPanel() {
    if (!preview) {
      return null;
    }

    return (
      <section className="import-panel" aria-labelledby="import-preview-title">
        <h3 id="import-preview-title">{t("import.preview.panelTitle")}</h3>
        {confirmation ? (
          <div className="import-confirmation" role="status" aria-live="polite">
            <h4>{t("import.confirmation.title")}</h4>
            <dl className="import-summary">
              <div>
                <dt>{t("import.confirmation.customers")}</dt>
                <dd>{formatNumber(confirmation.customers_created, locale)}</dd>
              </div>
              <div>
                <dt>{t("import.confirmation.invoices")}</dt>
                <dd>{formatNumber(confirmation.invoices_created, locale)}</dd>
              </div>
              <div>
                <dt>{t("import.confirmation.payments")}</dt>
                <dd>{formatNumber(confirmation.payments_created, locale)}</dd>
              </div>
              <div>
                <dt>{t("import.confirmation.rowsSkipped")}</dt>
                <dd>{formatNumber(confirmation.rows_skipped, locale)}</dd>
              </div>
              <div>
                <dt>{t("import.confirmation.paymentRowsSkipped")}</dt>
                <dd>
                  {formatNumber(confirmation.payment_rows_skipped, locale)}
                </dd>
              </div>
            </dl>
            <div className="import-next-links">
              <p className="import-hint">
                {t("import.confirmation.nextTitle")}
              </p>
              <div className="workspace-actions">
                <Link href="/dashboard" className="le-btn-secondary le-btn-sm">
                  {t("import.confirmation.goDashboard")}
                </Link>
                <Link href="/queue" className="le-btn-secondary le-btn-sm">
                  {t("import.confirmation.goQueue")}
                </Link>
                <Link href="/customers" className="le-btn-secondary le-btn-sm">
                  {t("import.confirmation.goCustomers")}
                </Link>
                <Link href="/policies" className="le-btn-secondary le-btn-sm">
                  {t("import.confirmation.goPolicies")}
                </Link>
              </div>
            </div>
          </div>
        ) : (
          <>
            <p className="import-hint">{t("import.preview.explanation")}</p>
            <dl className="import-summary">
              <div>
                <dt>{t("import.preview.rowsRead")}</dt>
                <dd>{formatNumber(preview.row_count, locale)}</dd>
              </div>
              <div>
                <dt>{t("import.preview.validRows")}</dt>
                <dd>{formatNumber(preview.valid_rows, locale)}</dd>
              </div>
              <div>
                <dt>{t("import.preview.customers")}</dt>
                <dd>{formatNumber(preview.summary.customers, locale)}</dd>
              </div>
              <div>
                <dt>{t("import.preview.invoices")}</dt>
                <dd>{formatNumber(preview.summary.invoices, locale)}</dd>
              </div>
              <div>
                <dt>{t("import.preview.payments")}</dt>
                <dd>{formatNumber(preview.summary.payments, locale)}</dd>
              </div>
              <div>
                <dt>{t("import.preview.outstandingBalance")}</dt>
                <dd>
                  {preview.summary.outstanding_balance === null ? (
                    t("import.preview.unavailable")
                  ) : (
                    <bdi dir="ltr">
                      {formatImportAmount(preview.summary.outstanding_balance)}
                    </bdi>
                  )}
                </dd>
              </div>
              <div>
                <dt>{t("import.preview.rowsToSkip")}</dt>
                <dd>{formatNumber(skipRows.length, locale)}</dd>
              </div>
              {preview.payments_file && (
                <>
                  <div>
                    <dt>{t("import.preview.paymentRowsRead")}</dt>
                    <dd>
                      {formatNumber(preview.payments_file.row_count, locale)}
                    </dd>
                  </div>
                  <div>
                    <dt>{t("import.preview.paymentRowsToSkip")}</dt>
                    <dd>{formatNumber(skipPaymentRows.length, locale)}</dd>
                  </div>
                </>
              )}
            </dl>
            <div
              className="import-table-scroll"
              role="region"
              aria-label={t("import.preview.tableLabel")}
              tabIndex={0}
            >
              <table className="import-preview-table">
                <thead>
                  <tr>
                    <th scope="col">{t("import.preview.sourceRow")}</th>
                    <th scope="col">{t("import.field.customerName")}</th>
                    <th scope="col">{t("import.field.invoiceNumber")}</th>
                    <th scope="col">{t("import.field.dueDate")}</th>
                    <th scope="col">{t("import.field.invoiceAmount")}</th>
                  </tr>
                </thead>
                <tbody>
                  {displayRows.map((row) => (
                    <tr key={row.row}>
                      <th scope="row">{row.row}</th>
                      <td dir="auto">{rowValue(row, "customer_name")}</td>
                      <td dir="auto">
                        <bdi dir="ltr">{rowValue(row, "invoice_number")}</bdi>
                      </td>
                      <td dir="auto">
                        <bdi dir="ltr">
                          {formatImportDate(rowValue(row, "due_date"))}
                        </bdi>
                      </td>
                      <td dir="auto">
                        <bdi dir="ltr">{rowValue(row, "invoice_amount")}</bdi>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {displayRows.length === 0 && (
              <p className="import-hint" role="status">
                {t("import.preview.noRows")}
              </p>
            )}
            {preview.mapped_rows.length > displayRows.length + skipRows.length && (
              <p className="import-hint">
                {t("import.preview.showingFirst")}{" "}
                {formatNumber(5, locale)}
              </p>
            )}
            {preview.payments_file && (
              <>
                <h4>{t("import.preview.paymentFileTitle")}</h4>
                <div
                  className="import-table-scroll"
                  role="region"
                  aria-label={t("import.preview.paymentTableLabel")}
                  tabIndex={0}
                >
                  <table className="import-preview-table">
                    <thead>
                      <tr>
                        <th scope="col">{t("import.preview.sourceRow")}</th>
                        <th scope="col">{t("import.field.invoiceNumber")}</th>
                        <th scope="col">{t("import.field.paymentDate")}</th>
                        <th scope="col">{t("import.field.paymentAmount")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {displayPaymentRows.map((row) => (
                        <tr key={row.row}>
                          <th scope="row">{row.row}</th>
                          <td dir="auto">
                            {rowValue(row, "invoice_number")}
                          </td>
                          <td dir="auto">
                            {formatImportDate(rowValue(row, "payment_date"))}
                          </td>
                          <td>
                            <bdi dir="ltr">
                              {formatImportAmount(rowValue(row, "amount"))}
                            </bdi>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {displayPaymentRows.length === 0 && (
                  <p className="import-hint" role="status">
                    {t("import.preview.noPaymentRows")}
                  </p>
                )}
                {preview.payments_file.mapped_payments.length >
                  displayPaymentRows.length + skipPaymentRows.length && (
                  <p className="import-hint">
                    {t("import.preview.showingFirst")}{" "}
                    {formatNumber(5, locale)}
                  </p>
                )}
              </>
            )}
          </>
        )}
      </section>
    );
  }

  return (
    <div className="import-workspace" aria-busy={busy !== null}>
      <p className="import-description">{t("import.description")}</p>

      <nav className="import-stepper" aria-label={t("import.steps.label")}>
        <ol>
          {([1, 2, 3, 4] as const).map((stepNumber) => {
            const isComplete = stepNumber < step;
            return (
              <li
                key={stepNumber}
                aria-current={step === stepNumber ? "step" : undefined}
                className={
                  step === stepNumber
                    ? "is-current"
                    : isComplete
                      ? "is-complete"
                      : undefined
                }
              >
                <span>
                  {isComplete ? "✓" : `${formatNumber(stepNumber, locale)}.`}
                </span>{" "}
                {t(stepKeys[stepNumber])}
              </li>
            );
          })}
        </ol>
      </nav>

      <h2
        id="import-step-title"
        ref={stepHeadingRef}
        className="import-step-title"
        tabIndex={-1}
      >
        {t(stepKeys[step])}
      </h2>

      {localError && (
        <p className="import-error" role="alert">
          {t(
            localError === "upload_required"
              ? "import.error.uploadRequired"
              : localError === "required_mapping"
                ? "import.error.requiredMapping"
                : "import.error.requiredPaymentMapping",
          )}
          {localError === "required_mapping" && missingRequired.length > 0 && (
            <>
              {" "}
              {missingRequired
                .map((field) => t(fieldLabelKeys[field]))
                .join(", ")}
            </>
          )}
          {localError === "required_payment_mapping" &&
            missingPaymentRequired.length > 0 && (
              <>
                {" "}
                {missingPaymentRequired
                  .map((field) => t(fieldLabelKeys[field]))
                  .join(", ")}
            </>
          )}
        </p>
      )}
      {apiError && (
        <p className="import-error" role="alert">
          {t(apiErrorKeys[apiError])}
        </p>
      )}
      {busy && (
        <p className="import-status" role="status" aria-live="polite">
          {t(busy === "confirm" ? "import.confirming" : "import.loading")}
        </p>
      )}

      {step === 1 && (
        <div className="import-step1-grid">
          <form
            className="import-panel import-upload"
            noValidate
            onSubmit={submitUpload}
          >
            <div className="import-field-block">
              <label
                htmlFor="import-receivables-file"
                className="import-field-label"
              >
                {t("import.upload.file")}
              </label>
              <div
                className={`import-dropzone${draggingZone === "receivables" ? " is-dragging" : ""}${file ? " has-file" : ""}`}
                onClick={(event) => {
                  if (event.target !== receivablesInputRef.current) {
                    receivablesInputRef.current?.click();
                  }
                }}
                onDragOver={(event) => {
                  event.preventDefault();
                  if (busy === null) {
                    setDraggingZone("receivables");
                  }
                }}
                onDragLeave={() => setDraggingZone(null)}
                onDrop={(event) => {
                  event.preventDefault();
                  setDraggingZone(null);
                  if (busy !== null) {
                    return;
                  }
                  const dropped = event.dataTransfer.files?.[0] ?? null;
                  if (dropped) {
                    resetPreviewState();
                    setFile(dropped);
                  }
                }}
              >
                <span className="import-dropzone-prompt">
                  {t("import.upload.dropPrompt")}
                </span>
                <span className="import-hint">{t("import.upload.fileHint")}</span>
                <input
                  ref={receivablesInputRef}
                  id="import-receivables-file"
                  className="sr-only"
                  accept=".csv,.xlsx,.xlsm"
                  disabled={busy !== null}
                  required
                  type="file"
                  onChange={(event) => {
                    resetPreviewState();
                    setFile(event.target.files?.[0] ?? null);
                  }}
                />
              </div>
              {file && (
                <div className="import-file-chip">
                  <bdi dir="ltr" className="workspace-code">
                    {file.name}
                  </bdi>
                  <button
                    type="button"
                    className="le-btn-secondary le-btn-sm"
                    disabled={busy !== null}
                    onClick={() => {
                      resetPreviewState();
                      setFile(null);
                      if (receivablesInputRef.current) {
                        receivablesInputRef.current.value = "";
                      }
                    }}
                  >
                    {t("import.upload.clearFile")}
                  </button>
                </div>
              )}
            </div>

            <div className="import-field-block">
              <label
                htmlFor="import-payments-file"
                className="import-field-label"
              >
                {t("import.upload.paymentsFile")}
              </label>
              <div
                className={`import-dropzone${draggingZone === "payments" ? " is-dragging" : ""}${paymentsFile ? " has-file" : ""}`}
                onClick={(event) => {
                  if (event.target !== paymentsInputRef.current) {
                    paymentsInputRef.current?.click();
                  }
                }}
                onDragOver={(event) => {
                  event.preventDefault();
                  if (busy === null) {
                    setDraggingZone("payments");
                  }
                }}
                onDragLeave={() => setDraggingZone(null)}
                onDrop={(event) => {
                  event.preventDefault();
                  setDraggingZone(null);
                  if (busy !== null) {
                    return;
                  }
                  const dropped = event.dataTransfer.files?.[0] ?? null;
                  if (dropped) {
                    resetPreviewState();
                    setPaymentsFile(dropped);
                  }
                }}
              >
                <span className="import-dropzone-prompt">
                  {t("import.upload.paymentsDropPrompt")}
                </span>
                <span className="import-hint">
                  {t("import.upload.paymentsFileHint")}
                </span>
                <input
                  ref={paymentsInputRef}
                  id="import-payments-file"
                  className="sr-only"
                  accept=".csv,.xlsx,.xlsm"
                  disabled={busy !== null}
                  type="file"
                  onChange={(event) => {
                    resetPreviewState();
                    setPaymentsFile(event.target.files?.[0] ?? null);
                  }}
                />
              </div>
              {paymentsFile && (
                <div className="import-file-chip">
                  <bdi dir="ltr" className="workspace-code">
                    {paymentsFile.name}
                  </bdi>
                  <button
                    type="button"
                    className="le-btn-secondary le-btn-sm"
                    disabled={busy !== null}
                    onClick={() => {
                      resetPreviewState();
                      setPaymentsFile(null);
                      if (paymentsInputRef.current) {
                        paymentsInputRef.current.value = "";
                      }
                    }}
                  >
                    {t("import.upload.clearFile")}
                  </button>
                </div>
              )}
            </div>

            <div className="import-field-block">
              <label
                htmlFor="import-report-date"
                className="import-field-label"
              >
                {t("import.upload.reportDate")}
              </label>
              <div className="import-date-row">
                <input
                  id="import-report-date"
                  disabled={busy !== null}
                  required
                  type="date"
                  lang={locale === "ar" ? "ar" : "en"}
                  value={reportDate}
                  onChange={(event) => {
                    resetPreviewState();
                    setReportDate(event.target.value);
                  }}
                />
                <button
                  type="button"
                  className="le-btn-secondary le-btn-sm"
                  disabled={busy !== null}
                  onClick={handleUseToday}
                >
                  {t("import.upload.useToday")}
                </button>
              </div>
              <p className="import-hint">
                {t("import.upload.reportDateHint")}
              </p>
            </div>

            <div className="import-upload-actions">
              <button type="submit" disabled={busy !== null}>
                {t("import.action.toMap")}
              </button>
            </div>
          </form>

          <aside className="import-panel import-guide-card">
            <div>
              <h3>{t("import.guide.title")}</h3>
              <p className="import-hint">{t("import.guide.subtitle")}</p>
            </div>

            <div>
              <h4>{t("import.guide.requiredHeading")}</h4>
              <div className="import-col-tags">
                {requiredImportTargets.map((field) => (
                  <span
                    key={field}
                    className="import-col-tag import-col-tag-required"
                  >
                    {t(fieldLabelKeys[field])}
                  </span>
                ))}
              </div>
            </div>

            <div>
              <h4>{t("import.guide.optionalHeading")}</h4>
              <div className="import-col-tags">
                {optionalImportTargets.map((field) => (
                  <span key={field} className="import-col-tag">
                    {t(fieldLabelKeys[field])}
                  </span>
                ))}
              </div>
            </div>

            <p className="import-hint">{t("import.guide.limits")}</p>

            <div>
              <button
                type="button"
                className="le-btn-secondary le-btn-sm"
                onClick={handleDownloadTemplate}
              >
                {t("import.guide.downloadTemplate")}
              </button>
            </div>
          </aside>
        </div>
      )}

      {step === 2 && (
        <div className="import-review-workspace">
          {renderMappingPanels()}
          <div className="import-review-side">
            <section className="import-panel">
              <h3>{t("import.validation.title")}</h3>
              <p className="import-hint" role="status">
                {t("import.validation.pending")}
              </p>
            </section>
            <section className="import-panel">
              <h3>{t("import.preview.panelTitle")}</h3>
              <p className="import-hint" role="status">
                {t("import.preview.pending")}
              </p>
            </section>
            <div className="import-actions">
              <button
                type="button"
                className="import-button-secondary"
                onClick={() => transitionToStep(1)}
                disabled={busy !== null}
              >
                {t("import.action.back")}
              </button>
              <button
                type="button"
                onClick={submitMapping}
                disabled={busy !== null || sourceHeaders.length === 0}
              >
                {t("import.action.toValidation")}
              </button>
            </div>
          </div>
        </div>
      )}

      {step === 3 && preview && (
        <div className="import-review-workspace">
          {renderMappingPanels()}
          <div className="import-review-side">
            {renderValidationPanel()}
            {renderPreviewPanel()}
            <div className="import-actions">
              <button
                type="button"
                className="import-button-secondary"
                onClick={() => transitionToStep(2)}
                disabled={busy !== null}
              >
                {t("import.action.back")}
              </button>
              <button
                type="button"
                onClick={() => transitionToStep(4)}
                disabled={busy !== null || !allErrorsHandled}
              >
                {t("import.action.toPreview")}
              </button>
            </div>
          </div>
        </div>
      )}

      {step === 4 && preview && (
        <div className="import-review-workspace">
          {renderMappingPanels()}
          <div className="import-review-side">
            {renderValidationPanel()}
            {renderPreviewPanel()}
            {confirmation ? (
              <div className="import-actions">
                <button type="button" onClick={resetForNewImport}>
                  {t("import.action.importAnother")}
                </button>
              </div>
            ) : (
              <div className="import-actions">
                <button
                  type="button"
                  className="import-button-secondary"
                  onClick={() => transitionToStep(3)}
                  disabled={busy !== null}
                >
                  {t("import.action.back")}
                </button>
                <button
                  type="button"
                  onClick={() => void confirmImport()}
                  disabled={busy !== null || !allErrorsHandled}
                >
                  {t(
                    busy === "confirm"
                      ? "import.confirming"
                      : "import.action.confirm",
                  )}
                </button>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export default function ImportPage() {
  return (
    <CustomerPageFrame
      title="navigation.import"
      subtitle="pageSubtitle.import"
      authRequiredMessage="import.authRequired"
    >
      <ImportWorkspace />
    </CustomerPageFrame>
  );
}
