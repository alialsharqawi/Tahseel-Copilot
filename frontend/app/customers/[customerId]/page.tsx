"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";

import { useAuth } from "../../components/auth-provider";
import { PaginationControls } from "../../components/pagination";
import {
  StatusBadge,
  riskLevelToTone,
  tierToTone,
} from "../../components/ui/badge";
import { InfoTip } from "../../components/ui/info-tip";
import { useLocale } from "../../i18n/locale-provider";
import type { TranslationKey } from "../../i18n/dictionaries";
import {
  formatDate,
  formatDateTime,
  formatExactCurrency,
  formatNumber,
} from "../../i18n/formatters";
import { formatMoneyCompact } from "../../dashboard/formatters";
import { CopilotChat } from "../copilot-chat";
import {
  CustomerAnalyticsCharts,
  computeCustomerAnalytics,
} from "../customer-analytics";
import {
  customerErrorCode,
  customerErrorKey,
  CustomerApiError,
  readCsrfToken,
  requestCustomerJson,
} from "../customer-api";
import { CustomerPageFrame } from "../customer-page-frame";
import {
  RecommendationPanel,
  type QueueResolutionInfo,
} from "../recommendation-panel";
import {
  parseCustomer,
  parseCustomerInvoice,
  parseCustomerInvoiceList,
  parseCustomerNote,
  parseCustomerNotes,
  parseCustomerPayments,
  parseCustomerRisk,
  parsePromiseRecord,
  parsePromiseRecords,
  type Customer,
  type CustomerInvoice,
  type CustomerInvoiceList,
  type CustomerNote,
  type CustomerPayment,
  type CustomerPreferredChannel,
  type CustomerRisk,
  type CustomerStatus,
  type CustomerTier,
  type LoadState,
  type PromiseRecord,
} from "../customer-data";

type RiskState =
  | LoadState<CustomerRisk>
  | { status: "unavailable"; code: number };

type ProfileTab = "overview" | "financials" | "activity" | "ai";
type EntryType = "note" | "call-result";
type QuickLogMode = "note" | "call-result" | "promise";
type ActivityFilter = "all" | "notes" | "calls" | "promises";
type InvoiceStatusFilter = "all" | "open" | "overdue" | "disputed" | "paid";

const INVOICE_PAGE_SIZE = 20;

const paymentMethodKeys: Record<string, TranslationKey> = {
  cash: "customers.payments.method.cash",
  check: "customers.payments.method.check",
  bank_transfer: "customers.payments.method.bank_transfer",
  import: "customers.payments.method.import",
};

function formatPaymentMethod(
  method: string,
  t: (key: TranslationKey) => string,
): string {
  const key = paymentMethodKeys[method.trim().toLowerCase()];
  return key ? t(key) : method;
}

function formatPaymentTerms(
  terms: string,
  t: (key: TranslationKey) => string,
): string {
  return terms.trim().toLowerCase() === "unspecified"
    ? t("customers.paymentTerms.unspecified")
    : terms;
}

function matchesInvoiceFilter(
  invoice: CustomerInvoice,
  filter: InvoiceStatusFilter,
): boolean {
  if (filter === "all") {
    return true;
  }
  if (filter === "overdue") {
    return (
      invoice.status === "open" &&
      invoice.days_overdue !== null &&
      invoice.days_overdue > 0
    );
  }
  return invoice.status === filter;
}

type EditCustomerDraft = {
  tier: CustomerTier;
  preferred_channel: CustomerPreferredChannel | "";
  phone: string;
  email: string;
  contact_person: string;
  sales_rep: string;
  payment_terms: string;
  status: CustomerStatus;
};

function isEntryType(value: unknown): value is EntryType {
  return value === "note" || value === "call-result";
}

function todayUtcIso(): string {
  const now = new Date();
  const year = String(now.getUTCFullYear()).padStart(4, "0");
  const month = String(now.getUTCMonth() + 1).padStart(2, "0");
  const day = String(now.getUTCDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function isValidPromiseAmount(value: string): boolean {
  const match = /^(\d+)(?:\.(\d{1,2}))?$/.exec(value);
  if (!match) {
    return false;
  }

  const integer = match[1].replace(/^0+/, "") || "0";
  return (
    integer.length <= 12 &&
    (integer !== "0" || /[1-9]/.test(match[2] ?? ""))
  );
}

function parseCreatedNote(value: unknown): CustomerNote | null {
  const note = parseCustomerNote(value);
  return note?.deleted_at === null ? note : null;
}

function isEligiblePromiseInvoice(invoice: CustomerInvoice): boolean {
  if (invoice.status !== "open" || invoice.balance === null) {
    return false;
  }
  const balance = Number(invoice.balance);
  return Number.isFinite(balance) && balance > 0;
}

function buildEditDraft(customer: Customer): EditCustomerDraft {
  return {
    tier: customer.tier,
    preferred_channel: customer.preferred_channel ?? "",
    phone: customer.phone ?? "",
    email: customer.email ?? "",
    contact_person: customer.contact_person ?? "",
    sales_rep: customer.sales_rep ?? "",
    payment_terms: customer.payment_terms,
    status: customer.status,
  };
}

function SectionLoading({ label }: { label: string }) {
  return (
    <p className="customer-state" role="status" aria-live="polite">
      {label}
    </p>
  );
}

function unavailableCardValue(label: string) {
  return <span className="customer-unavailable">{label}</span>;
}

function formatFactorDays(raw: string): string {
  const numeric = Number(raw);
  if (!Number.isFinite(numeric)) {
    return raw;
  }
  if (Number.isInteger(numeric)) {
    return String(numeric);
  }
  return String(Math.round(numeric * 10) / 10);
}

function formatFactorDetail(
  detail: string,
  t: (key: TranslationKey) => string,
): { text: string; lang?: string } {
  let match = /^oldest overdue invoice is (\d+(?:\.\d+)?) days overdue$/.exec(
    detail,
  );
  if (match) {
    return {
      text: t("customers.factor.detail.oldestOverdue").replace(
        "{days}",
        formatFactorDays(match[1]),
      ),
    };
  }
  if (detail === "no overdue non-disputed invoices") {
    return { text: t("customers.factor.detail.noOverdue") };
  }

  match = /^limited history \((\d+) paid invoices\)$/.exec(detail);
  if (match) {
    return {
      text: t("customers.factor.detail.limitedHistory").replace(
        "{count}",
        match[1],
      ),
    };
  }

  match = /^historical average delay (\d+(?:\.\d+)?) days$/.exec(detail);
  if (match) {
    return {
      text: t("customers.factor.detail.historicalAverage").replace(
        "{days}",
        formatFactorDays(match[1]),
      ),
    };
  }

  match = /^(\d+) broken promises in the last 12 months$/.exec(detail);
  if (match) {
    return {
      text: t("customers.factor.detail.brokenPromises").replace(
        "{count}",
        match[1],
      ),
    };
  }

  if (detail === "no payments in the last 90 days despite overdue invoices") {
    return { text: t("customers.factor.detail.noRecentWithOverdue") };
  }
  if (detail === "no payments in the last 90 days") {
    return { text: t("customers.factor.detail.noRecent") };
  }

  match =
    /^recent average delay (\d+(?:\.\d+)?) days, 12-month average (\d+(?:\.\d+)?) days$/.exec(
      detail,
    );
  if (match) {
    return {
      text: t("customers.factor.detail.recentAverage")
        .replace("{recent}", formatFactorDays(match[1]))
        .replace("{historical}", formatFactorDays(match[2])),
    };
  }

  return { text: detail, lang: "en" };
}

const factorLabelKeys: Record<string, TranslationKey> = {
  days_overdue: "customers.factor.daysOverdue",
  historical_delay: "customers.factor.historicalDelay",
  broken_promises: "customers.factor.brokenPromises",
  recent_behavior: "customers.factor.recentBehavior",
};

const noteTypeKeys: Record<CustomerNote["note_type"], TranslationKey> = {
  collector: "customers.memory.note",
  sales_rep: "customers.memory.salesRepNote",
  call_outcome: "customers.memory.callResult",
};

const riskLevelKeys: Record<CustomerRisk["level"], TranslationKey> = {
  LOW: "customers.riskLevel.low",
  MEDIUM: "customers.riskLevel.medium",
  HIGH: "customers.riskLevel.high",
  CRITICAL: "customers.riskLevel.critical",
};

const promiseStatusKeys: Record<PromiseRecord["status"], TranslationKey> = {
  pending: "customers.promises.status.pending",
  kept: "customers.promises.status.kept",
  broken: "customers.promises.status.broken",
};

const invoiceStatusKeys: Record<CustomerInvoice["status"], TranslationKey> = {
  open: "customers.invoices.status.open",
  paid: "customers.invoices.status.paid",
  disputed: "customers.invoices.status.disputed",
};

const customerStatusKeys: Record<Customer["status"], TranslationKey> = {
  active: "customers.status.active",
  inactive: "customers.status.inactive",
};

const customerTierKeys: Record<Customer["tier"], TranslationKey> = {
  strategic: "customers.tier.strategic",
  regular: "customers.tier.regular",
};

const customerPreferredChannelKeys: Record<
  NonNullable<Customer["preferred_channel"]>,
  TranslationKey
> = {
  call: "customers.channel.call",
  whatsapp: "customers.channel.whatsapp",
  email: "customers.channel.email",
};

function invoiceStatusTone(
  invoice: CustomerInvoice,
): "low" | "disputed" | "high" | "info" | "neutral" {
  if (invoice.balance === null) {
    return "neutral";
  }
  if (invoice.status === "paid") {
    return "low";
  }
  if (invoice.status === "disputed") {
    return "disputed";
  }
  if (invoice.days_overdue !== null && invoice.days_overdue > 0) {
    return "high";
  }
  return "info";
}

function promiseStatusTone(
  status: PromiseRecord["status"],
): "medium" | "low" | "critical" {
  if (status === "kept") {
    return "low";
  }
  if (status === "broken") {
    return "critical";
  }
  return "medium";
}

function CustomerProfilePage({ customerId }: { customerId: string }) {
  const { status: authStatus, user, refreshSession } = useAuth();
  const { locale, t } = useLocale();
  const rtl = locale === "ar";
  const currency = t("dashboard.currency");

  const [activeTab, setActiveTab] = useState<ProfileTab>("overview");
  const [chatOpen, setChatOpen] = useState(true);

  useEffect(() => {
    if (typeof window === "undefined") {
      return;
    }
    let active = true;
    const tabParam = new URLSearchParams(window.location.search).get("tab");
    if (
      tabParam === "overview" ||
      tabParam === "financials" ||
      tabParam === "activity" ||
      tabParam === "ai"
    ) {
      queueMicrotask(() => {
        if (active) {
          setActiveTab(tabParam);
        }
      });
    }
    return () => {
      active = false;
    };
  }, [customerId]);
  const [activityFilter, setActivityFilter] = useState<ActivityFilter>("all");
  const [quickLogMode, setQuickLogMode] = useState<QuickLogMode>("note");
  const [paymentMethodFilter, setPaymentMethodFilter] = useState<string>("all");

  const [customer, setCustomer] = useState<LoadState<Customer>>(() =>
    customerId ? { status: "loading" } : { status: "error", code: 404 },
  );
  const [risk, setRisk] = useState<RiskState>(() =>
    customerId ? { status: "loading" } : { status: "error", code: 404 },
  );
  const [invoices, setInvoices] = useState<LoadState<CustomerInvoiceList>>(() =>
    customerId ? { status: "loading" } : { status: "error", code: 404 },
  );
  const [payments, setPayments] = useState<LoadState<CustomerPayment[]>>(() =>
    customerId ? { status: "loading" } : { status: "error", code: 404 },
  );
  const [notes, setNotes] = useState<LoadState<CustomerNote[]>>(() =>
    customerId ? { status: "loading" } : { status: "error", code: 404 },
  );
  const [callResults, setCallResults] = useState<LoadState<CustomerNote[]>>(
    () => (customerId ? { status: "loading" } : { status: "error", code: 404 }),
  );
  const [createdEntries, setCreatedEntries] = useState<CustomerNote[]>([]);
  const [promises, setPromises] = useState<LoadState<PromiseRecord[]>>(() =>
    customerId ? { status: "loading" } : { status: "error", code: 404 },
  );
  const [queueInfo, setQueueInfo] = useState<QueueResolutionInfo | null>(null);
  const [retryCount, setRetryCount] = useState(0);
  const [entryType, setEntryType] = useState<EntryType>("note");
  const [entryText, setEntryText] = useState("");
  const [entryError, setEntryError] = useState<TranslationKey | null>(null);
  const [entrySuccess, setEntrySuccess] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [promiseInvoiceId, setPromiseInvoiceId] = useState("");
  const [promiseAmount, setPromiseAmount] = useState("");
  const [promiseDate, setPromiseDate] = useState("");
  const [promiseError, setPromiseError] = useState<TranslationKey | null>(null);
  const [promiseSuccess, setPromiseSuccess] = useState(false);
  const [isPromiseSubmitting, setIsPromiseSubmitting] = useState(false);
  const [recalculatingRisk, setRecalculatingRisk] = useState(false);
  const [riskActionFeedback, setRiskActionFeedback] = useState<{
    type: "error" | "success";
    key: TranslationKey;
  } | null>(null);
  const [disputingInvoiceId, setDisputingInvoiceId] = useState<string | null>(
    null,
  );
  const [disputeReason, setDisputeReason] = useState("");
  const [busyInvoiceId, setBusyInvoiceId] = useState<string | null>(null);
  const [disputeFeedback, setDisputeFeedback] = useState<{
    type: "error" | "success";
    key: TranslationKey;
  } | null>(null);
  const [isEditingCustomer, setIsEditingCustomer] = useState(false);
  const [editDraft, setEditDraft] = useState<EditCustomerDraft | null>(null);
  const [isSavingCustomer, setIsSavingCustomer] = useState(false);
  const [editFeedback, setEditFeedback] = useState<{
    type: "error" | "success";
    key: TranslationKey;
  } | null>(null);
  const [invoiceFilter, setInvoiceFilter] =
    useState<InvoiceStatusFilter>("all");
  const [invoicePage, setInvoicePage] = useState(1);
  const [confirmDeleteKey, setConfirmDeleteKey] = useState<string | null>(null);
  const [deletingKey, setDeletingKey] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<TranslationKey | null>(null);

  const submissionInFlight = useRef(false);
  const promiseSubmissionInFlight = useRef(false);
  const riskActionInFlight = useRef(false);
  const disputeInFlight = useRef(false);
  const editCustomerInFlight = useRef(false);
  const deleteInFlight = useRef(false);

  const isManager = user?.role === "owner" || user?.role === "finance_manager";

  useEffect(() => {
    if (authStatus !== "authenticated" || !customerId) {
      return;
    }

    const controller = new AbortController();
    let refreshPromise: Promise<void> | null = null;

    async function readResource<T>(
      path: string,
      parse: (data: unknown) => T | null,
      setState: (state: LoadState<T>) => void,
      onNotFound?: () => void,
    ): Promise<void> {
      try {
        const data = await requestCustomerJson(path, {
          method: "GET",
          signal: controller.signal,
        });
        const parsed = parse(data);
        if (parsed === null) {
          setState({ status: "error", code: null });
          return;
        }
        setState({ status: "loaded", data: parsed });
      } catch (error) {
        if (controller.signal.aborted) {
          return;
        }
        const code = customerErrorCode(error);
        if (code === 401) {
          refreshPromise ??= refreshSession();
          await refreshPromise;
          if (controller.signal.aborted) {
            return;
          }
        }
        if (code === 404 && onNotFound) {
          onNotFound();
        } else {
          setState({ status: "error", code });
        }
      }
    }

    const customerPath = `/bff/customers/${encodeURIComponent(customerId)}`;
    void Promise.all([
      readResource(customerPath, parseCustomer, setCustomer),
      readResource(`${customerPath}/risk`, parseCustomerRisk, setRisk, () =>
        setRisk({ status: "unavailable", code: 404 }),
      ),
      readResource(
        `${customerPath}/invoices`,
        parseCustomerInvoiceList,
        setInvoices,
      ),
      readResource(
        `${customerPath}/payments`,
        parseCustomerPayments,
        setPayments,
      ),
      readResource(`${customerPath}/notes`, parseCustomerNotes, setNotes),
      readResource(
        `${customerPath}/call-results`,
        parseCustomerNotes,
        setCallResults,
      ),
      readResource(
        `${customerPath}/promises`,
        parsePromiseRecords,
        setPromises,
      ),
    ]);

    return () => controller.abort();
  }, [authStatus, customerId, refreshSession, retryCount]);

  const retry = useCallback(() => {
    if (!customerId) {
      return;
    }
    setCustomer({ status: "loading" });
    setRisk({ status: "loading" });
    setInvoices({ status: "loading" });
    setPayments({ status: "loading" });
    setNotes({ status: "loading" });
    setCallResults({ status: "loading" });
    setPromises({ status: "loading" });
    setRetryCount((count) => count + 1);
  }, [customerId]);

  const handleQueueResolved = useCallback((info: QueueResolutionInfo) => {
    setQueueInfo(info);
  }, []);

  const saveEntry = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      if (submissionInFlight.current) {
        return;
      }
      setEntryError(null);
      setEntrySuccess(false);

      const text = entryText.trim();
      if (!text) {
        setEntryError("customers.form.error.required");
        return;
      }
      if (text.length > 5000) {
        setEntryError("customers.form.error.tooLong");
        return;
      }

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setEntryError("customers.form.error.csrf");
        return;
      }

      submissionInFlight.current = true;
      setIsSubmitting(true);
      try {
        const path = `/bff/customers/${encodeURIComponent(customerId)}/${
          entryType === "note" ? "notes" : "call-results"
        }`;
        const data = await requestCustomerJson(path, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
          },
          body: JSON.stringify({ text }),
        });
        const created = parseCreatedNote(data);
        if (!created) {
          throw new CustomerApiError(null);
        }

        const appendEntry = (
          state: LoadState<CustomerNote[]>,
        ): LoadState<CustomerNote[]> => {
          if (state.status !== "loaded") {
            return state;
          }
          return {
            status: "loaded",
            data: [...state.data, created].sort(
              (left, right) =>
                Date.parse(right.created_at) - Date.parse(left.created_at),
            ),
          };
        };
        setCreatedEntries((records) => [created, ...records]);
        if (entryType === "note") {
          setNotes(appendEntry);
        } else {
          setCallResults(appendEntry);
        }
        setEntryText("");
        setEntrySuccess(true);
      } catch (error) {
        setEntryError(
          customerErrorKey(
            customerErrorCode(error),
            error instanceof CustomerApiError ? error.code : null,
          ),
        );
        if (customerErrorCode(error) === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
      } finally {
        submissionInFlight.current = false;
        setIsSubmitting(false);
      }
    },
    [customerId, entryText, entryType, refreshSession],
  );

  const eligiblePromiseInvoices = useMemo(
    () =>
      invoices.status === "loaded"
        ? invoices.data.invoices.filter(isEligiblePromiseInvoice)
        : [],
    [invoices],
  );

  const savePromise = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      if (promiseSubmissionInFlight.current) {
        return;
      }
      setPromiseError(null);
      setPromiseSuccess(false);

      const amount = promiseAmount.trim();
      const selectedInvoice = eligiblePromiseInvoices.some(
        (invoice) => invoice.id === promiseInvoiceId,
      );
      if (!selectedInvoice || !isValidPromiseAmount(amount) || !promiseDate) {
        setPromiseError("customers.promises.form.error.invalid");
        return;
      }

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setPromiseError("customers.form.error.csrf");
        return;
      }

      promiseSubmissionInFlight.current = true;
      setIsPromiseSubmitting(true);
      try {
        const path = `/bff/customers/${encodeURIComponent(customerId)}/promises`;
        const data = await requestCustomerJson(path, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
          },
          body: JSON.stringify({
            invoice_id: promiseInvoiceId,
            promised_amount: amount,
            promise_date: promiseDate,
          }),
        });
        const created = parsePromiseRecord(data);
        if (!created || created.source !== "ui") {
          throw new CustomerApiError(null);
        }

        setPromises((state) => ({
          status: "loaded",
          data: [
            ...(state.status === "loaded" ? state.data : []),
            created,
          ].sort(
            (left, right) =>
              Date.parse(right.created_at) - Date.parse(left.created_at),
          ),
        }));
        setPromiseInvoiceId("");
        setPromiseAmount("");
        setPromiseDate("");
        setPromiseSuccess(true);
      } catch (error) {
        setPromiseError(
          customerErrorKey(
            customerErrorCode(error),
            error instanceof CustomerApiError ? error.code : null,
          ),
        );
        if (customerErrorCode(error) === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
      } finally {
        promiseSubmissionInFlight.current = false;
        setIsPromiseSubmitting(false);
      }
    },
    [
      customerId,
      eligiblePromiseInvoices,
      promiseAmount,
      promiseDate,
      promiseInvoiceId,
      refreshSession,
    ],
  );

  const deleteActivityEntry = useCallback(
    async (
      resource: "notes" | "call-results" | "promises",
      entryId: string,
    ) => {
      if (deleteInFlight.current || !customerId) {
        return;
      }
      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setDeleteError("customers.form.error.csrf");
        return;
      }

      const key = `${resource}:${entryId}`;
      deleteInFlight.current = true;
      setDeletingKey(key);
      setDeleteError(null);
      try {
        await requestCustomerJson(
          `/bff/customers/${encodeURIComponent(customerId)}/${resource}/${encodeURIComponent(entryId)}`,
          {
            method: "DELETE",
            headers: {
              "X-CSRF-Token": csrfToken,
            },
          },
        );
        if (resource === "promises") {
          setPromises((state) =>
            state.status === "loaded"
              ? {
                  status: "loaded",
                  data: state.data.filter((item) => item.id !== entryId),
                }
              : state,
          );
        } else {
          setCreatedEntries((records) =>
            records.filter((item) => item.id !== entryId),
          );
          if (resource === "notes") {
            setNotes((state) =>
              state.status === "loaded"
                ? {
                    status: "loaded",
                    data: state.data.filter((item) => item.id !== entryId),
                  }
                : state,
            );
          } else {
            setCallResults((state) =>
              state.status === "loaded"
                ? {
                    status: "loaded",
                    data: state.data.filter((item) => item.id !== entryId),
                  }
                : state,
            );
          }
        }
        setConfirmDeleteKey(null);
      } catch (error) {
        const code = customerErrorCode(error);
        setDeleteError(
          code === 403 && error instanceof CustomerApiError && error.code === "csrf_invalid"
            ? "customers.form.error.csrf"
            : "customers.activity.deleteError",
        );
        if (code === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
      } finally {
        deleteInFlight.current = false;
        setDeletingKey(null);
      }
    },
    [customerId, refreshSession],
  );

  const recalculateRisk = useCallback(async () => {
    if (riskActionInFlight.current || !customerId) {
      return;
    }

    const csrfToken = readCsrfToken();
    if (!csrfToken) {
      setRiskActionFeedback({
        type: "error",
        key: "customers.form.error.csrf",
      });
      return;
    }

    riskActionInFlight.current = true;
    setRecalculatingRisk(true);
    setRiskActionFeedback(null);
    const reportDate =
      invoices.status === "loaded" ? invoices.data.report_date : todayUtcIso();
    try {
      const data = await requestCustomerJson(
        `/bff/customers/${encodeURIComponent(customerId)}/risk/recalculate?report_date=${encodeURIComponent(
          reportDate,
        )}`,
        {
          method: "POST",
          headers: {
            "X-CSRF-Token": csrfToken,
          },
        },
      );
      const parsed = parseCustomerRisk(data);
      if (!parsed) {
        throw new CustomerApiError(null);
      }
      setRisk({ status: "loaded", data: parsed });
      setRiskActionFeedback({
        type: "success",
        key: "customers.risk.recalculateSuccess",
      });
    } catch (error) {
      setRiskActionFeedback({
        type: "error",
        key: customerErrorKey(
          customerErrorCode(error),
          error instanceof CustomerApiError ? error.code : null,
        ),
      });
      if (customerErrorCode(error) === 401) {
        await refreshSession({ preserveOnUnauthorized: true });
      }
    } finally {
      riskActionInFlight.current = false;
      setRecalculatingRisk(false);
    }
  }, [customerId, invoices, refreshSession]);

  const toggleInvoiceDispute = useCallback(
    async (invoiceId: string, disputed: boolean, reasonText?: string) => {
      if (disputeInFlight.current || !customerId) {
        return;
      }

      const trimmedReason = reasonText?.trim() ?? "";
      if (disputed && !trimmedReason) {
        setDisputeFeedback({
          type: "error",
          key: "customers.invoices.disputeReasonRequired",
        });
        return;
      }

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setDisputeFeedback({
          type: "error",
          key: "customers.form.error.csrf",
        });
        return;
      }

      disputeInFlight.current = true;
      setBusyInvoiceId(invoiceId);
      setDisputeFeedback(null);
      try {
        const body: { disputed: boolean; reason?: string } = { disputed };
        if (disputed) {
          body.reason = trimmedReason;
        }
        const data = await requestCustomerJson(
          `/bff/customers/${encodeURIComponent(customerId)}/invoices/${encodeURIComponent(
            invoiceId,
          )}/dispute`,
          {
            method: "PATCH",
            headers: {
              "Content-Type": "application/json",
              "X-CSRF-Token": csrfToken,
            },
            body: JSON.stringify(body),
          },
        );
        const updatedInvoice = parseCustomerInvoice(data);
        if (!updatedInvoice) {
          throw new CustomerApiError(null);
        }

        setInvoices((current) => {
          if (current.status !== "loaded") {
            return current;
          }
          const nextInvoices = current.data.invoices.map((item) =>
            item.id === updatedInvoice.id ? updatedInvoice : item,
          );
          const disputedOpen = nextInvoices.filter(
            (item) =>
              item.status === "disputed" &&
              item.balance !== null &&
              Number(item.balance) > 0,
          );
          const disputedSum = disputedOpen
            .reduce((sum, item) => sum + Number(item.balance ?? "0"), 0)
            .toFixed(2);
          return {
            status: "loaded",
            data: {
              ...current.data,
              disputed_invoice_count: disputedOpen.length,
              disputed_outstanding: disputedSum,
              invoices: nextInvoices,
            },
          };
        });
        setDisputingInvoiceId(null);
        setDisputeReason("");
        setDisputeFeedback({
          type: "success",
          key: disputed
            ? "customers.invoices.disputeMarked"
            : "customers.invoices.disputeCleared",
        });
      } catch (error) {
        setDisputeFeedback({
          type: "error",
          key: customerErrorKey(
            customerErrorCode(error),
            error instanceof CustomerApiError ? error.code : null,
          ),
        });
        if (customerErrorCode(error) === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
      } finally {
        disputeInFlight.current = false;
        setBusyInvoiceId(null);
      }
    },
    [customerId, refreshSession],
  );

  const toggleCustomerEditor = useCallback(() => {
    if (customer.status !== "loaded") {
      return;
    }
    setActiveTab("overview");
    setIsEditingCustomer((open) => {
      const next = !open;
      if (next) {
        setEditDraft(buildEditDraft(customer.data));
        setEditFeedback(null);
      }
      return next;
    });
  }, [customer]);

  const saveCustomerEdits = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      if (editCustomerInFlight.current || !editDraft || !customerId) {
        return;
      }

      const trimmedTerms = editDraft.payment_terms.trim();
      if (!trimmedTerms) {
        setEditFeedback({
          type: "error",
          key: "customers.error.invalid",
        });
        return;
      }

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setEditFeedback({
          type: "error",
          key: "customers.form.error.csrf",
        });
        return;
      }

      editCustomerInFlight.current = true;
      setIsSavingCustomer(true);
      setEditFeedback(null);
      try {
        const payload: Record<string, string | null> = {
          tier: editDraft.tier,
          preferred_channel: editDraft.preferred_channel || null,
          phone: editDraft.phone.trim() || null,
          email: editDraft.email.trim() || null,
          contact_person: editDraft.contact_person.trim() || null,
          sales_rep: editDraft.sales_rep.trim() || null,
          payment_terms: trimmedTerms,
          status: editDraft.status,
        };
        const data = await requestCustomerJson(
          `/bff/customers/${encodeURIComponent(customerId)}`,
          {
            method: "PATCH",
            headers: {
              "Content-Type": "application/json",
              "X-CSRF-Token": csrfToken,
            },
            body: JSON.stringify(payload),
          },
        );
        const updated = parseCustomer(data);
        if (!updated) {
          throw new CustomerApiError(null);
        }
        setCustomer({ status: "loaded", data: updated });
        setEditDraft(buildEditDraft(updated));
        setIsEditingCustomer(false);
        setEditFeedback({
          type: "success",
          key: "customers.edit.success",
        });
      } catch (error) {
        setEditFeedback({
          type: "error",
          key: customerErrorKey(
            customerErrorCode(error),
            error instanceof CustomerApiError ? error.code : null,
          ),
        });
        if (customerErrorCode(error) === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
      } finally {
        editCustomerInFlight.current = false;
        setIsSavingCustomer(false);
      }
    },
    [customerId, editDraft, refreshSession],
  );

  const memoryRecords = useMemo(() => {
    const records = [
      ...(notes.status === "loaded" ? notes.data : []),
      ...(callResults.status === "loaded" ? callResults.data : []),
      ...createdEntries,
    ].filter((record) => record.deleted_at === null);
    const uniqueRecords = Array.from(
      new Map(records.map((record) => [record.id, record])).values(),
    );
    return uniqueRecords.sort(
      (left, right) =>
        Date.parse(right.created_at) - Date.parse(left.created_at),
    );
  }, [callResults, createdEntries, notes]);

  const filteredMemoryRecords = useMemo(() => {
    if (activityFilter === "notes") {
      return memoryRecords.filter(
        (record) => record.note_type !== "call_outcome",
      );
    }
    if (activityFilter === "calls") {
      return memoryRecords.filter(
        (record) => record.note_type === "call_outcome",
      );
    }
    if (activityFilter === "promises") {
      return [];
    }
    return memoryRecords;
  }, [activityFilter, memoryRecords]);

  const activePromises = useMemo(
    () =>
      promises.status === "loaded"
        ? promises.data.filter((promise) => !promise.deleted_at)
        : [],
    [promises],
  );

  const pendingPromiseCount =
    promises.status === "loaded"
      ? activePromises.filter((promise) => promise.status === "pending").length
      : null;

  const analytics = useMemo(
    () =>
      invoices.status === "loaded"
        ? computeCustomerAnalytics(invoices.data.invoices)
        : null,
    [invoices],
  );

  const creditUtilization = useMemo(() => {
    if (
      customer.status !== "loaded" ||
      customer.data.credit_limit === null ||
      invoices.status !== "loaded"
    ) {
      return null;
    }
    const limit = Number.parseFloat(customer.data.credit_limit);
    const outstanding = Number.parseFloat(invoices.data.total_outstanding);
    if (!Number.isFinite(limit) || limit <= 0 || !Number.isFinite(outstanding)) {
      return null;
    }
    const pct = Math.round((outstanding / limit) * 100);
    return {
      pct,
      barPct: Math.min(100, Math.max(0, pct)),
      limit: customer.data.credit_limit,
      tone: pct >= 100 ? "critical" : pct >= 80 ? "high" : "low",
    };
  }, [customer, invoices]);

  const riskScore = risk.status === "loaded" ? risk.data.score : null;
  const activeRisk = risk.status === "loaded" ? risk.data : null;
  const hasFactorMaximums = Boolean(
    activeRisk?.factors.some(
      (factor) =>
        typeof factor.max_points === "number" && factor.max_points > 0,
    ),
  );
  const maxFactorPoints = activeRisk
    ? Math.max(0, ...activeRisk.factors.map((factor) => factor.points))
    : 0;
  const hasResourceError =
    Boolean(customerId) &&
    [
      customer,
      risk,
      invoices,
      payments,
      notes,
      callResults,
      promises,
    ].some((resource) => resource.status === "error");

  function displayAuthor(
    authorId: string,
    authorName?: string | null,
  ): string {
    if (authorName && authorName.trim()) {
      return authorName;
    }
    return authorId === user?.id ? user.name : authorId;
  }

  function displayCollector(record: Customer): string {
    if (
      record.assigned_collector_name &&
      record.assigned_collector_name.trim()
    ) {
      return record.assigned_collector_name;
    }
    if (record.assigned_collector === user?.id && user?.name) {
      return user.name;
    }
    return record.assigned_collector ?? t("customers.unavailable");
  }

  function formatTimestamp(value: string): string {
    return formatDateTime(new Date(value), locale);
  }

  const disputedSummary = useMemo(() => {
    if (invoices.status !== "loaded") {
      return null;
    }
    const disputedCount =
      invoices.data.disputed_invoice_count ??
      invoices.data.invoices.filter((invoice) => invoice.status === "disputed")
        .length;
    const disputedOutstanding = invoices.data.disputed_outstanding ?? "0.00";
    return { count: disputedCount, outstanding: disputedOutstanding };
  }, [invoices]);

  const invoiceCounts = useMemo(() => {
    const list = invoices.status === "loaded" ? invoices.data.invoices : [];
    return {
      all: list.length,
      open: list.filter((item) => matchesInvoiceFilter(item, "open")).length,
      overdue: list.filter((item) => matchesInvoiceFilter(item, "overdue"))
        .length,
      disputed: list.filter((item) => matchesInvoiceFilter(item, "disputed"))
        .length,
      paid: list.filter((item) => matchesInvoiceFilter(item, "paid")).length,
    };
  }, [invoices]);

  const filteredInvoices = useMemo(
    () =>
      invoices.status === "loaded"
        ? invoices.data.invoices.filter((invoice) =>
            matchesInvoiceFilter(invoice, invoiceFilter),
          )
        : [],
    [invoiceFilter, invoices],
  );
  const invoiceTotalPages = Math.max(
    1,
    Math.ceil(filteredInvoices.length / INVOICE_PAGE_SIZE),
  );
  const safeInvoicePage = Math.min(invoicePage, invoiceTotalPages);
  const pagedInvoices = useMemo(
    () =>
      filteredInvoices.slice(
        (safeInvoicePage - 1) * INVOICE_PAGE_SIZE,
        safeInvoicePage * INVOICE_PAGE_SIZE,
      ),
    [filteredInvoices, safeInvoicePage],
  );

  const paymentMethodOptions = useMemo(() => {
    if (payments.status !== "loaded") {
      return [];
    }
    const seen = new Set<string>();
    for (const payment of payments.data) {
      const normalized = payment.method.trim().toLowerCase();
      if (normalized) {
        seen.add(normalized);
      }
    }
    return Array.from(seen).sort();
  }, [payments]);

  const filteredPayments = useMemo(() => {
    if (payments.status !== "loaded") {
      return [];
    }
    if (paymentMethodFilter === "all") {
      return payments.data;
    }
    return payments.data.filter(
      (payment) => payment.method.trim().toLowerCase() === paymentMethodFilter,
    );
  }, [paymentMethodFilter, payments]);

  const totalPaymentsCollected = useMemo(() => {
    if (payments.status !== "loaded") {
      return 0;
    }
    return payments.data.reduce(
      (sum, payment) => sum + (Number.parseFloat(payment.amount) || 0),
      0,
    );
  }, [payments]);

  const invoiceFilterOptions: Array<{
    value: InvoiceStatusFilter;
    labelKey: TranslationKey;
    count: number;
  }> = [
    {
      value: "all",
      labelKey: "customers.invoices.filter.all",
      count: invoiceCounts.all,
    },
    {
      value: "open",
      labelKey: "customers.invoices.filter.open",
      count: invoiceCounts.open,
    },
    {
      value: "overdue",
      labelKey: "customers.invoices.filter.overdue",
      count: invoiceCounts.overdue,
    },
    {
      value: "disputed",
      labelKey: "customers.invoices.filter.disputed",
      count: invoiceCounts.disputed,
    },
    {
      value: "paid",
      labelKey: "customers.invoices.filter.paid",
      count: invoiceCounts.paid,
    },
  ];

  const activityTotalCount = memoryRecords.length + activePromises.length;

  return (
    <CustomerPageFrame
      title="customers.profile.title"
      subtitle="pageSubtitle.customerProfile"
    >
      <div className="customer-profile le-profile-shell">
        {hasResourceError && (
          <button className="customer-retry" type="button" onClick={retry}>
            {t("customers.retry")}
          </button>
        )}

        {customer.status === "loading" && (
          <SectionLoading label={t("customers.profile.loading")} />
        )}
        {customer.status === "error" && (
          <section className="customer-state">
            <p role="alert">{t(customerErrorKey(customer.code))}</p>
          </section>
        )}

        {customer.status === "loaded" && (
          <>
            <header className="customer-profile-heading customer-profile-header-card">
              <div className="customer-profile-identity">
                <Link className="customer-back-link" href="/customers">
                  {t("customers.profile.back")}
                </Link>
                <div className="customer-profile-title-row">
                  <h2>{customer.data.name}</h2>
                  <StatusBadge
                    tone={customer.data.status === "active" ? "low" : "neutral"}
                  >
                    {t(customerStatusKeys[customer.data.status])}
                  </StatusBadge>
                  <StatusBadge tone={tierToTone(customer.data.tier)}>
                    {t(customerTierKeys[customer.data.tier])}
                  </StatusBadge>
                  {activeRisk && (
                    <StatusBadge tone={riskLevelToTone(activeRisk.level)}>
                      {`${activeRisk.score} · ${t(riskLevelKeys[activeRisk.level])}`}
                    </StatusBadge>
                  )}
                </div>
                <p className="customer-profile-meta-line">
                  <span>
                    {t("customers.profile.customerId")}:{" "}
                    <bdi dir="ltr">{customer.data.id}</bdi>
                  </span>
                  {customer.data.contact_person && (
                    <span> · {customer.data.contact_person}</span>
                  )}
                  {customer.data.phone && (
                    <span>
                      {" "}
                      · <bdi dir="ltr">{customer.data.phone}</bdi>
                    </span>
                  )}
                </p>
              </div>
              <div className="workspace-actions">
                {(queueInfo?.prevCustomerId || queueInfo?.nextCustomerId) && (
                  <div className="le-queue-pager">
                    {queueInfo?.prevCustomerId && (
                      <Link
                        className="le-btn-secondary le-btn-sm"
                        href={`/customers/${encodeURIComponent(queueInfo.prevCustomerId)}`}
                        aria-label={t("customers.profile.prevInQueue")}
                        title={t("customers.profile.prevInQueue")}
                      >
                        <span aria-hidden="true">{rtl ? "→" : "←"}</span>{" "}
                        <span>{t("customers.profile.prevShort")}</span>
                      </Link>
                    )}
                    {queueInfo?.nextCustomerId && (
                      <Link
                        className="le-btn-secondary le-btn-sm"
                        href={`/customers/${encodeURIComponent(queueInfo.nextCustomerId)}`}
                        aria-label={t("customers.profile.nextInQueue")}
                        title={t("customers.profile.nextInQueue")}
                      >
                        <span>{t("customers.profile.nextShort")}</span>{" "}
                        <span aria-hidden="true">{rtl ? "←" : "→"}</span>
                      </Link>
                    )}
                  </div>
                )}
                {isManager && (
                  <button
                    type="button"
                    className="le-btn-secondary le-btn-sm"
                    onClick={toggleCustomerEditor}
                  >
                    {isEditingCustomer
                      ? t("customers.edit.close")
                      : t("customers.edit.toggle")}
                  </button>
                )}
              </div>
            </header>

            <section
              className="customer-summary-grid"
              aria-label={t("customers.profile.summary")}
            >
              <article
                className="customer-summary customer-summary-muted"
                data-accent="cobalt"
              >
                <div className="customer-kpi-head">
                  <h3>{t("customers.summary.outstanding")}</h3>
                  <InfoTip
                    label={t("customers.summary.outstanding")}
                    content={t("customers.kpi.outstandingInfo")}
                  />
                </div>
                {invoices.status === "loading" && (
                  <span role="status">{t("customers.loading")}</span>
                )}
                {invoices.status === "loaded" && (
                  <>
                    <strong className="customer-summary-value">
                      <bdi dir={rtl ? "rtl" : "ltr"}>
                        {formatExactCurrency(
                          invoices.data.total_outstanding,
                          locale,
                        )}
                      </bdi>
                    </strong>
                    {creditUtilization && (
                      <div className="customer-credit-usage">
                        <div className="customer-credit-bar" aria-hidden="true">
                          <span
                            data-tone={creditUtilization.tone}
                            style={{ inlineSize: `${creditUtilization.barPct}%` }}
                          />
                        </div>
                        <span className="customer-kpi-sub">
                          {t("customers.kpi.creditUsed")
                            .replace(
                              "{pct}",
                              formatNumber(creditUtilization.pct, locale),
                            )
                            .replace(
                              "{limit}",
                              formatMoneyCompact(
                                creditUtilization.limit,
                                currency,
                              ),
                            )}
                        </span>
                      </div>
                    )}
                  </>
                )}
                {invoices.status === "error" && (
                  <span>{t(customerErrorKey(invoices.code))}</span>
                )}
              </article>

              <article
                className="customer-summary customer-summary-overdue"
                data-accent="orange"
              >
                <div className="customer-kpi-head">
                  <h3>{t("customers.kpi.collectibleOverdue")}</h3>
                  <InfoTip
                    label={t("queue.column.overdueInfoLabel")}
                    content={t("queue.column.overdueInfoText")}
                  />
                </div>
                {invoices.status === "loading" && (
                  <span role="status">{t("customers.loading")}</span>
                )}
                {invoices.status === "loaded" && (
                  <>
                    <strong className="customer-summary-value">
                      <bdi dir={rtl ? "rtl" : "ltr"}>
                        {formatExactCurrency(
                          analytics &&
                            disputedSummary &&
                            disputedSummary.count > 0
                            ? analytics.collectibleOverdue.toFixed(2)
                            : invoices.data.overdue_amount,
                          locale,
                        )}
                      </bdi>
                    </strong>
                    {disputedSummary && disputedSummary.count > 0 ? (
                      <span className="customer-kpi-sub customer-kpi-disputed">
                        {t("customers.kpi.disputedNote").replace(
                          "{amount}",
                          formatMoneyCompact(
                            disputedSummary.outstanding,
                            currency,
                          ),
                        )}
                      </span>
                    ) : (
                      invoices.data.overdue_amount ===
                        invoices.data.total_outstanding &&
                      Number.parseFloat(invoices.data.total_outstanding) > 0 && (
                        <span className="customer-kpi-sub">
                          {t("customers.summary.allCollectibleNote")}
                        </span>
                      )
                    )}
                  </>
                )}
                {invoices.status === "error" && (
                  <span>{t(customerErrorKey(invoices.code))}</span>
                )}
              </article>

              <article
                className="customer-summary customer-summary-invoiced"
                data-accent="green"
              >
                <div className="customer-kpi-head">
                  <h3>{t("customers.kpi.totalInvoiced")}</h3>
                  <InfoTip
                    label={t("customers.kpi.totalInvoiced")}
                    content={t("customers.kpi.invoicedInfo")}
                  />
                </div>
                {invoices.status === "loading" && (
                  <span role="status">{t("customers.loading")}</span>
                )}
                {invoices.status === "loaded" && analytics && (
                  <>
                    <strong className="customer-summary-value">
                      <bdi dir={rtl ? "rtl" : "ltr"}>
                        {formatExactCurrency(
                          analytics.totalInvoiced.toFixed(2),
                          locale,
                        )}
                      </bdi>
                    </strong>
                    <span className="customer-kpi-sub">
                      {t("customers.kpi.collectedRate")
                        .replace(
                          "{pct}",
                          formatNumber(
                            Math.round(analytics.collectionRatePct * 10) / 10,
                            locale,
                          ),
                        )
                        .replace(
                          "{amount}",
                          formatMoneyCompact(
                            analytics.totalPaid.toFixed(2),
                            currency,
                          ),
                        )}
                    </span>
                  </>
                )}
                {invoices.status === "error" && (
                  <span>{t(customerErrorKey(invoices.code))}</span>
                )}
              </article>

              <article
                className="customer-summary customer-summary-risk"
                data-accent="amber"
              >
                <div className="customer-kpi-head">
                  <h3>{t("customers.kpi.liveRisk")}</h3>
                  <InfoTip
                    label={t("customers.kpi.liveRisk")}
                    content={t("customers.kpi.liveRiskInfo")}
                  />
                </div>
                {risk.status === "loading" && (
                  <span role="status">{t("customers.loading")}</span>
                )}
                {riskScore !== null && activeRisk && (
                  <>
                    <div className="le-kpi-value-row">
                      <strong className="customer-summary-value">
                        <bdi dir="ltr">{riskScore}</bdi>
                      </strong>
                      <StatusBadge tone={riskLevelToTone(activeRisk.level)}>
                        {t(riskLevelKeys[activeRisk.level])}
                      </StatusBadge>
                    </div>
                  </>
                )}
                {risk.status === "error" && (
                  <span>{t(customerErrorKey(risk.code))}</span>
                )}
                {risk.status === "unavailable" && (
                  <span>{t("customers.unavailable")}</span>
                )}
              </article>

              <article className="customer-summary" data-accent="purple">
                <div className="customer-kpi-head">
                  <h3>{t("customers.summary.priority")}</h3>
                  <InfoTip
                    label={t("customers.summary.priority")}
                    content={t("customers.kpi.priorityInfo")}
                  />
                </div>
                {queueInfo?.item ? (
                  <>
                    <div className="le-kpi-value-row">
                      <strong className="customer-summary-value">
                        <bdi dir="ltr">
                          {formatNumber(queueInfo.item.priority, locale)}
                        </bdi>
                      </strong>
                      {queueInfo.rank !== null && (
                        <StatusBadge tone="strategic">
                          {t("customers.profile.queueRank").replace(
                            "{rank}",
                            formatNumber(queueInfo.rank, locale),
                          )}
                        </StatusBadge>
                      )}
                    </div>
                    {pendingPromiseCount !== null && (
                      <span className="customer-kpi-sub">
                        {t("customers.summary.pendingPromises")}:{" "}
                        <bdi dir="ltr">{pendingPromiseCount}</bdi>
                      </span>
                    )}
                  </>
                ) : (
                  <>
                    {unavailableCardValue(t("customers.unavailable"))}
                    <p className="customer-kpi-sub">
                      <Link href="/queue">
                        {t("customers.unavailable.priorityReason")}
                      </Link>
                    </p>
                    {pendingPromiseCount !== null && (
                      <span className="customer-kpi-sub">
                        {t("customers.summary.pendingPromises")}:{" "}
                        <bdi dir="ltr">{pendingPromiseCount}</bdi>
                      </span>
                    )}
                  </>
                )}
              </article>
            </section>

            <nav
              className="le-workspace-tabs"
              role="tablist"
              aria-label={t("customers.tabs.label")}
            >
              <button
                type="button"
                role="tab"
                id="tab-customer-overview"
                aria-selected={activeTab === "overview"}
                aria-controls="panel-customer-overview"
                className={`le-tab-btn${activeTab === "overview" ? " is-active" : ""}`}
                onClick={() => setActiveTab("overview")}
              >
                {t("customers.tabs.overview")}
              </button>
              <button
                type="button"
                role="tab"
                id="tab-customer-financials"
                aria-selected={activeTab === "financials"}
                aria-controls="panel-customer-financials"
                className={`le-tab-btn${activeTab === "financials" ? " is-active" : ""}`}
                onClick={() => setActiveTab("financials")}
              >
                <span>{t("customers.tabs.financials")}</span>
                {invoices.status === "loaded" && (
                  <span className="le-tab-count">
                    {formatNumber(invoices.data.invoices.length, locale)}
                  </span>
                )}
              </button>
              <button
                type="button"
                role="tab"
                id="tab-customer-activity"
                aria-selected={activeTab === "activity"}
                aria-controls="panel-customer-activity"
                className={`le-tab-btn${activeTab === "activity" ? " is-active" : ""}`}
                onClick={() => setActiveTab("activity")}
              >
                <span>{t("customers.tabs.activity")}</span>
                <span className="le-tab-count">
                  {formatNumber(activityTotalCount, locale)}
                </span>
              </button>
              <button
                type="button"
                role="tab"
                id="tab-customer-ai"
                aria-selected={activeTab === "ai"}
                aria-controls="panel-customer-ai"
                className={`le-tab-btn${activeTab === "ai" ? " is-active" : ""}`}
                onClick={() => setActiveTab("ai")}
              >
                <span>{t("customers.tabs.ai")}</span>
                <span className="le-ai-tab-pill" aria-hidden="true">
                  ✦ AI
                </span>
              </button>
            </nav>

            {/* TAB 1: OVERVIEW & ANALYTICS */}
            <div
              id="panel-customer-overview"
              role="tabpanel"
              aria-labelledby="tab-customer-overview"
              hidden={activeTab !== "overview"}
              className="customer-tab-panel"
            >
              {invoices.status === "loaded" && payments.status === "loaded" && (
                <CustomerAnalyticsCharts
                  invoices={invoices.data.invoices}
                  payments={payments.data}
                  locale={locale}
                  t={t}
                />
              )}

              <div className="customer-overview-grid">
                <section className="le-card customer-risk">
                  <div className="le-card-header">
                    <div>
                      <h2 className="le-card-title">
                        {t("customers.profile.factors")}
                      </h2>
                      <p className="le-card-subtitle">
                        {t(
                          hasFactorMaximums
                            ? "customers.factor.weightedNote"
                            : "customers.factor.relativeNote",
                        )}
                      </p>
                    </div>
                    <div className="workspace-actions">
                      {activeRisk?.is_live !== undefined && (
                        <StatusBadge tone="info">
                          {activeRisk.is_live
                            ? t("customers.risk.liveBadge")
                            : t("customers.risk.savedBadge")}
                        </StatusBadge>
                      )}
                      {activeRisk && (
                        <StatusBadge tone={riskLevelToTone(activeRisk.level)}>
                          {t(riskLevelKeys[activeRisk.level])}
                        </StatusBadge>
                      )}
                      {isManager && (
                        <button
                          type="button"
                          className="le-btn-secondary le-btn-sm"
                          disabled={recalculatingRisk}
                          onClick={() => void recalculateRisk()}
                        >
                          {recalculatingRisk
                            ? t("customers.risk.recalculating")
                            : t("customers.risk.recalculate")}
                        </button>
                      )}
                    </div>
                  </div>
                  <div className="le-card-body">
                    {riskActionFeedback?.type === "success" && (
                      <p
                        className="customer-success"
                        role="status"
                        aria-live="polite"
                      >
                        {t(riskActionFeedback.key)}
                      </p>
                    )}
                    {riskActionFeedback?.type === "error" && (
                      <p className="customer-error" role="alert">
                        {t(riskActionFeedback.key)}
                      </p>
                    )}
                    {risk.status === "loading" && (
                      <SectionLoading label={t("customers.loading")} />
                    )}
                    {risk.status === "error" && (
                      <p role="alert">{t(customerErrorKey(risk.code))}</p>
                    )}
                    {risk.status === "unavailable" && (
                      <p className="customer-unavailable-note" role="status">
                        {t("customers.factor.notRecorded")}
                      </p>
                    )}
                    {activeRisk && (
                      <>
                        <p className="customer-risk-score">
                          {t("customers.profile.riskScore")}:{" "}
                          <strong>
                            <bdi dir="ltr">{activeRisk.score}</bdi>
                          </strong>
                        </p>
                        <ul className="le-risk-list">
                          {activeRisk.factors.map((factor) => {
                            const factorLabel = factorLabelKeys[factor.factor]
                              ? t(factorLabelKeys[factor.factor])
                              : factor.factor;
                            const factorDetail = formatFactorDetail(
                              factor.detail,
                              t,
                            );
                            const hasMaxPoints =
                              typeof factor.max_points === "number" &&
                              factor.max_points > 0;
                            const denominator = hasMaxPoints
                              ? (factor.max_points as number)
                              : maxFactorPoints || 1;
                            const percent =
                              denominator === 0
                                ? 0
                                : Math.min(
                                    100,
                                    (factor.points / denominator) * 100,
                                  );
                            const barSeverity =
                              percent >= 70
                                ? "critical"
                                : percent >= 35
                                  ? "high"
                                  : percent > 0
                                    ? "medium"
                                    : "low";

                            return (
                              <li key={factor.factor} className="le-risk-factor">
                                <div className="le-risk-factor-head">
                                  <strong className="le-risk-factor-label">
                                    {factorLabel}
                                  </strong>
                                  <span className="le-risk-factor-score">
                                    <bdi dir="ltr">
                                      {hasMaxPoints
                                        ? `${t("customers.factor.pointsOfMax")
                                            .replace(
                                              "{points}",
                                              String(factor.points),
                                            )
                                            .replace(
                                              "{max}",
                                              String(factor.max_points),
                                            )} ${t("customers.factor.points")}`
                                        : `${factor.points} ${t("customers.factor.points")}`}
                                    </bdi>
                                  </span>
                                </div>
                                <div
                                  className="le-risk-bar-track"
                                  role="meter"
                                  aria-label={`${factorLabel}: ${factor.points} ${t("customers.factor.points")}`}
                                  aria-valuemin={0}
                                  aria-valuemax={denominator}
                                  aria-valuenow={factor.points}
                                >
                                  <span
                                    className="le-risk-bar-fill"
                                    data-severity={barSeverity}
                                    style={{
                                      inlineSize: `${percent}%`,
                                    }}
                                  />
                                </div>
                                <p
                                  className="le-risk-factor-note"
                                  lang={factorDetail.lang ?? locale}
                                >
                                  {factorDetail.text}
                                </p>
                              </li>
                            );
                          })}
                        </ul>
                        <p className="customer-subtle le-meta-foot">
                          {t("customers.factor.calculatedAt")}:{" "}
                          <time dateTime={activeRisk.calculated_at}>
                            {formatTimestamp(activeRisk.calculated_at)}
                          </time>
                        </p>
                      </>
                    )}
                  </div>
                </section>

                <section className="le-card customer-details">
                  <div className="le-card-header">
                    <h2 className="le-card-title">
                      {t("customers.profile.details")}
                    </h2>
                  </div>
                  <div className="le-card-body">
                    {editFeedback?.type === "success" && (
                      <p
                        className="customer-success"
                        role="status"
                        aria-live="polite"
                      >
                        {t(editFeedback.key)}
                      </p>
                    )}
                    {editFeedback?.type === "error" && !isEditingCustomer && (
                      <p className="customer-error" role="alert">
                        {t(editFeedback.key)}
                      </p>
                    )}
                    <dl className="le-info-grid">
                      <div className="le-info-item">
                        <dt>{t("customers.profile.contactPerson")}</dt>
                        <dd>
                          {customer.data.contact_person ??
                            t("customers.unavailable")}
                        </dd>
                      </div>
                      <div className="le-info-item">
                        <dt>{t("customers.profile.phone")}</dt>
                        <dd>
                          {customer.data.phone ? (
                            <bdi dir="ltr">{customer.data.phone}</bdi>
                          ) : (
                            t("customers.unavailable")
                          )}
                        </dd>
                      </div>
                      <div className="le-info-item">
                        <dt>{t("customers.profile.email")}</dt>
                        <dd>
                          {customer.data.email ? (
                            <bdi dir="ltr">{customer.data.email}</bdi>
                          ) : (
                            t("customers.unavailable")
                          )}
                        </dd>
                      </div>
                      <div className="le-info-item">
                        <dt>{t("customers.profile.creditLimit")}</dt>
                        <dd>
                          {customer.data.credit_limit === null ? (
                            t("customers.unavailable")
                          ) : (
                            <bdi dir={rtl ? "rtl" : "ltr"}>
                              {formatMoneyCompact(
                                customer.data.credit_limit,
                                currency,
                              )}
                            </bdi>
                          )}
                        </dd>
                      </div>
                      <div className="le-info-item">
                        <dt>{t("customers.profile.paymentTerms")}</dt>
                        <dd>
                          {formatPaymentTerms(customer.data.payment_terms, t)}
                        </dd>
                      </div>
                      <div className="le-info-item">
                        <dt>{t("customers.profile.totalPurchases")}</dt>
                        <dd>
                          {analytics ? (
                            <bdi dir={rtl ? "rtl" : "ltr"}>
                              {formatMoneyCompact(
                                analytics.totalInvoiced.toFixed(2),
                                currency,
                              )}
                            </bdi>
                          ) : (
                            t("customers.unavailable")
                          )}
                        </dd>
                      </div>
                      <div className="le-info-item">
                        <dt>{t("customers.profile.tier")}</dt>
                        <dd>{t(customerTierKeys[customer.data.tier])}</dd>
                      </div>
                      <div className="le-info-item">
                        <dt>{t("customers.profile.salesRep")}</dt>
                        <dd>
                          {customer.data.sales_rep ?? t("customers.unavailable")}
                        </dd>
                      </div>
                      <div className="le-info-item">
                        <dt>{t("customers.profile.assignedCollector")}</dt>
                        <dd dir="auto">{displayCollector(customer.data)}</dd>
                      </div>
                      <div className="le-info-item">
                        <dt>{t("customers.profile.preferredChannel")}</dt>
                        <dd>
                          {customer.data.preferred_channel === null
                            ? t("customers.unavailable")
                            : t(
                                customerPreferredChannelKeys[
                                  customer.data.preferred_channel
                                ],
                              )}
                        </dd>
                      </div>
                      <div className="le-info-item le-info-item-full">
                        <dt>{t("customers.profile.disputeStatus")}</dt>
                        <dd>
                          {invoices.status === "loading"
                            ? t("customers.loading")
                            : invoices.status === "error" || !disputedSummary
                              ? t("customers.unavailable")
                              : disputedSummary.count > 0
                                ? t("customers.profile.disputeSummary")
                                    .replace(
                                      "{count}",
                                      formatNumber(
                                        disputedSummary.count,
                                        locale,
                                      ),
                                    )
                                    .replace(
                                      "{amount}",
                                      formatExactCurrency(
                                        disputedSummary.outstanding,
                                        locale,
                                      ),
                                    )
                                : t("customers.profile.disputeNone")}
                        </dd>
                      </div>
                    </dl>

                  {isManager && isEditingCustomer && editDraft && (
                    <form
                      className="customer-edit-form"
                      onSubmit={saveCustomerEdits}
                      aria-label={t("customers.edit.title")}
                    >
                      <h3>{t("customers.edit.title")}</h3>
                      <div className="customer-edit-grid">
                        <div className="workspace-field">
                          <label htmlFor="customer-edit-tier">
                            {t("customers.profile.tier")}
                          </label>
                          <select
                            id="customer-edit-tier"
                            value={editDraft.tier}
                            disabled={isSavingCustomer}
                            onChange={(event) => {
                              if (
                                event.target.value === "strategic" ||
                                event.target.value === "regular"
                              ) {
                                setEditDraft({
                                  ...editDraft,
                                  tier: event.target.value,
                                });
                              }
                            }}
                          >
                            <option value="strategic">
                              {t("customers.tier.strategic")}
                            </option>
                            <option value="regular">
                              {t("customers.tier.regular")}
                            </option>
                          </select>
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="customer-edit-channel">
                            {t("customers.profile.preferredChannel")}
                          </label>
                          <select
                            id="customer-edit-channel"
                            value={editDraft.preferred_channel}
                            disabled={isSavingCustomer}
                            onChange={(event) => {
                              const val = event.target.value;
                              if (
                                val === "" ||
                                val === "call" ||
                                val === "whatsapp" ||
                                val === "email"
                              ) {
                                setEditDraft({
                                  ...editDraft,
                                  preferred_channel: val,
                                });
                              }
                            }}
                          >
                            <option value="">
                              {t("customers.edit.noChannel")}
                            </option>
                            <option value="call">
                              {t("customers.channel.call")}
                            </option>
                            <option value="whatsapp">
                              {t("customers.channel.whatsapp")}
                            </option>
                            <option value="email">
                              {t("customers.channel.email")}
                            </option>
                          </select>
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="customer-edit-status">
                            {t("customers.invoices.status")}
                          </label>
                          <select
                            id="customer-edit-status"
                            value={editDraft.status}
                            disabled={isSavingCustomer}
                            onChange={(event) => {
                              if (
                                event.target.value === "active" ||
                                event.target.value === "inactive"
                              ) {
                                setEditDraft({
                                  ...editDraft,
                                  status: event.target.value,
                                });
                              }
                            }}
                          >
                            <option value="active">
                              {t("customers.status.active")}
                            </option>
                            <option value="inactive">
                              {t("customers.status.inactive")}
                            </option>
                          </select>
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="customer-edit-contact">
                            {t("customers.profile.contactPerson")}
                          </label>
                          <input
                            id="customer-edit-contact"
                            type="text"
                            maxLength={200}
                            value={editDraft.contact_person}
                            disabled={isSavingCustomer}
                            onChange={(event) =>
                              setEditDraft({
                                ...editDraft,
                                contact_person: event.target.value,
                              })
                            }
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="customer-edit-phone">
                            {t("customers.profile.phone")}
                          </label>
                          <input
                            id="customer-edit-phone"
                            type="text"
                            maxLength={200}
                            dir="ltr"
                            value={editDraft.phone}
                            disabled={isSavingCustomer}
                            onChange={(event) =>
                              setEditDraft({
                                ...editDraft,
                                phone: event.target.value,
                              })
                            }
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="customer-edit-email">
                            {t("customers.profile.email")}
                          </label>
                          <input
                            id="customer-edit-email"
                            type="email"
                            maxLength={320}
                            dir="ltr"
                            value={editDraft.email}
                            disabled={isSavingCustomer}
                            onChange={(event) =>
                              setEditDraft({
                                ...editDraft,
                                email: event.target.value,
                              })
                            }
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="customer-edit-sales-rep">
                            {t("customers.profile.salesRep")}
                          </label>
                          <input
                            id="customer-edit-sales-rep"
                            type="text"
                            maxLength={200}
                            value={editDraft.sales_rep}
                            disabled={isSavingCustomer}
                            onChange={(event) =>
                              setEditDraft({
                                ...editDraft,
                                sales_rep: event.target.value,
                              })
                            }
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="customer-edit-terms">
                            {t("customers.profile.paymentTerms")}
                          </label>
                          <input
                            id="customer-edit-terms"
                            type="text"
                            maxLength={100}
                            required
                            value={editDraft.payment_terms}
                            disabled={isSavingCustomer}
                            onChange={(event) =>
                              setEditDraft({
                                ...editDraft,
                                payment_terms: event.target.value,
                              })
                            }
                          />
                        </div>
                      </div>
                      {editFeedback?.type === "error" && (
                        <p className="customer-error" role="alert">
                          {t(editFeedback.key)}
                        </p>
                      )}
                      <div className="workspace-actions">
                        <button type="submit" disabled={isSavingCustomer}>
                          {isSavingCustomer
                            ? t("customers.edit.saving")
                            : t("customers.edit.save")}
                        </button>
                        <button
                          type="button"
                          className="workspace-btn-secondary"
                          disabled={isSavingCustomer}
                          onClick={() => setIsEditingCustomer(false)}
                        >
                          {t("customers.edit.cancel")}
                        </button>
                      </div>
                    </form>
                  )}
                  </div>
                </section>
              </div>
            </div>

            {/* TAB 2: INVOICES & PAYMENTS */}
            <div
              id="panel-customer-financials"
              role="tabpanel"
              aria-labelledby="tab-customer-financials"
              hidden={activeTab !== "financials"}
              className="customer-tab-panel"
            >
              <div className="customer-financial-stack">
                <section className="le-card">
                  <div className="le-card-header">
                    <div>
                      <h2 id="customer-invoices-heading" className="le-card-title">
                        {t("customers.profile.invoices")}
                      </h2>
                      {invoices.status === "loaded" && (
                        <p className="le-card-subtitle">
                          {t("customers.invoices.asOf")}:{" "}
                          <time dateTime={invoices.data.report_date}>
                            {formatDate(
                              new Date(
                                `${invoices.data.report_date}T00:00:00.000Z`,
                              ),
                              locale,
                            )}
                          </time>
                        </p>
                      )}
                    </div>
                    {invoices.status === "loaded" &&
                      invoices.data.invoices.length > 0 && (
                        <div
                          className="le-pill-bar"
                          role="group"
                          aria-label={t("customers.invoices.filterLabel")}
                        >
                          {invoiceFilterOptions.map((option) => (
                            <button
                              key={option.value}
                              type="button"
                              className={`le-filter-pill${
                                invoiceFilter === option.value
                                  ? " is-active"
                                  : ""
                              }`}
                              aria-pressed={invoiceFilter === option.value}
                              onClick={() => {
                                setInvoiceFilter(option.value);
                                setInvoicePage(1);
                              }}
                            >
                              <span>{t(option.labelKey)}</span>
                              <span className="filter-pill-count">
                                {formatNumber(option.count, locale)}
                              </span>
                            </button>
                          ))}
                        </div>
                      )}
                  </div>
                  <div className="le-card-body-flush">
                    {disputeFeedback?.type === "success" && (
                      <p
                        className="customer-success le-inline-banner"
                        role="status"
                        aria-live="polite"
                      >
                        {t(disputeFeedback.key)}
                      </p>
                    )}
                    {disputeFeedback?.type === "error" && (
                      <p className="customer-error le-inline-banner" role="alert">
                        {t(disputeFeedback.key)}
                      </p>
                    )}
                    {invoices.status === "loading" && (
                      <div className="le-card-body">
                        <SectionLoading label={t("customers.financials.loading")} />
                      </div>
                    )}
                    {invoices.status === "error" && (
                      <div className="le-card-body">
                        <p role="alert">{t(customerErrorKey(invoices.code))}</p>
                      </div>
                    )}
                    {invoices.status === "loaded" &&
                      invoices.data.invoices.length === 0 && (
                        <div className="le-card-body">
                          <p className="customer-empty" role="status">
                            {t("customers.invoices.empty")}
                          </p>
                        </div>
                      )}
                    {invoices.status === "loaded" &&
                      invoices.data.invoices.length > 0 &&
                      (filteredInvoices.length === 0 ? (
                        <div className="le-card-body">
                          <p className="customer-empty" role="status">
                            {t("customers.invoices.noMatches")}
                          </p>
                        </div>
                      ) : (
                        <>
                          <div
                            className="customer-table-scroll"
                            role="region"
                            aria-label={t("customers.profile.invoices")}
                            tabIndex={0}
                          >
                            <table className="le-data-table">
                                <thead>
                                  <tr>
                                    <th scope="col">
                                      {t("customers.invoices.number")}
                                    </th>
                                    <th scope="col">
                                      {t("customers.invoices.amount")}
                                    </th>
                                    <th scope="col">
                                      {t("customers.invoices.paid")}
                                    </th>
                                    <th scope="col">
                                      {t("customers.invoices.balance")}
                                    </th>
                                    <th scope="col">
                                      {t("customers.invoices.dueDate")}
                                    </th>
                                    <th scope="col">
                                      {t("customers.invoices.status")}
                                    </th>
                                    <th scope="col">
                                      {t("customers.invoices.daysOverdue")}
                                    </th>
                                    <th scope="col">
                                      {t("customers.invoices.actions")}
                                    </th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {pagedInvoices.map((invoice) => {
                                    const canDispute =
                                      isEligiblePromiseInvoice(invoice);
                                    const isDisputed =
                                      invoice.status === "disputed";
                                    const rowBusy =
                                      busyInvoiceId === invoice.id;
                                    const showDisputeForm =
                                      disputingInvoiceId === invoice.id;
                                    const invAmt =
                                      Number.parseFloat(invoice.amount) || 0;
                                    const invPaid =
                                      Number.parseFloat(invoice.paid_amount) ||
                                      0;
                                    const paidPct =
                                      invAmt > 0
                                        ? Math.min(
                                            100,
                                            Math.round(
                                              (invPaid / invAmt) * 100,
                                            ),
                                          )
                                        : 0;

                                    return (
                                      <tr key={invoice.id}>
                                        <th scope="row">
                                          <bdi dir="ltr">
                                            {invoice.invoice_number}
                                          </bdi>
                                        </th>
                                        <td>
                                          <bdi dir="ltr">
                                            {formatExactCurrency(
                                              invoice.amount,
                                              locale,
                                            )}
                                          </bdi>
                                        </td>
                                        <td>
                                          <div className="customer-invoice-paid-cell">
                                            <bdi dir="ltr">
                                              {formatExactCurrency(
                                                invoice.paid_amount,
                                                locale,
                                              )}
                                            </bdi>
                                            <div
                                              className="customer-invoice-progress"
                                              aria-hidden="true"
                                            >
                                              <span
                                                style={{
                                                  inlineSize: `${paidPct}%`,
                                                }}
                                              />
                                            </div>
                                          </div>
                                        </td>
                                        <td>
                                          {invoice.balance === null ? (
                                            t(
                                              "customers.invoices.notYetRecorded",
                                            )
                                          ) : (
                                            <bdi dir="ltr">
                                              {formatExactCurrency(
                                                invoice.balance,
                                                locale,
                                              )}
                                            </bdi>
                                          )}
                                        </td>
                                        <td>
                                          {formatDate(
                                            new Date(
                                              `${invoice.due_date}T00:00:00.000Z`,
                                            ),
                                            locale,
                                          )}
                                        </td>
                                        <td className="customer-invoice-status">
                                          <div>
                                            <StatusBadge
                                              tone={invoiceStatusTone(invoice)}
                                            >
                                              {t(
                                                invoice.balance === null
                                                  ? "customers.invoices.notYetRecorded"
                                                  : invoiceStatusKeys[
                                                      invoice.status
                                                    ],
                                              )}
                                            </StatusBadge>
                                          </div>
                                          {isDisputed &&
                                            invoice.dispute_reason && (
                                              <small
                                                className="customer-subtle"
                                                dir="auto"
                                              >
                                                {invoice.dispute_reason}
                                              </small>
                                            )}
                                        </td>
                                        <td>
                                          {invoice.days_overdue === null ? (
                                            t("customers.invoices.notOverdue")
                                          ) : (
                                            <bdi dir="ltr">
                                              {formatNumber(
                                                invoice.days_overdue,
                                                locale,
                                              )}
                                            </bdi>
                                          )}
                                        </td>
                                        <td className="customer-invoice-actions">
                                          {canDispute && !showDisputeForm && (
                                            <button
                                              type="button"
                                              className="workspace-btn-secondary workspace-btn-small"
                                              disabled={rowBusy}
                                              onClick={() => {
                                                setDisputingInvoiceId(
                                                  invoice.id,
                                                );
                                                setDisputeReason("");
                                                setDisputeFeedback(null);
                                              }}
                                            >
                                              {t(
                                                "customers.invoices.disputeButton",
                                              )}
                                            </button>
                                          )}
                                          {showDisputeForm && (
                                            <form
                                              className="customer-inline-dispute"
                                              onSubmit={(event) => {
                                                event.preventDefault();
                                                void toggleInvoiceDispute(
                                                  invoice.id,
                                                  true,
                                                  disputeReason,
                                                );
                                              }}
                                            >
                                              <label
                                                htmlFor={`dispute-reason-${invoice.id}`}
                                              >
                                                {t(
                                                  "customers.invoices.disputeReasonLabel",
                                                )}
                                              </label>
                                              <input
                                                id={`dispute-reason-${invoice.id}`}
                                                type="text"
                                                maxLength={1000}
                                                required
                                                disabled={rowBusy}
                                                value={disputeReason}
                                                placeholder={t(
                                                  "customers.invoices.disputeReasonPlaceholder",
                                                )}
                                                onChange={(event) =>
                                                  setDisputeReason(
                                                    event.target.value,
                                                  )
                                                }
                                              />
                                              <div className="workspace-actions">
                                                <button
                                                  type="submit"
                                                  className="workspace-btn-small"
                                                  disabled={rowBusy}
                                                >
                                                  {rowBusy
                                                    ? t(
                                                        "customers.invoices.disputeSaving",
                                                      )
                                                    : t(
                                                        "customers.invoices.confirmDispute",
                                                      )}
                                                </button>
                                                <button
                                                  type="button"
                                                  className="workspace-btn-secondary workspace-btn-small"
                                                  disabled={rowBusy}
                                                  onClick={() => {
                                                    setDisputingInvoiceId(null);
                                                    setDisputeReason("");
                                                  }}
                                                >
                                                  {t(
                                                    "customers.invoices.cancelDispute",
                                                  )}
                                                </button>
                                              </div>
                                            </form>
                                          )}
                                          {isDisputed && isManager && (
                                            <button
                                              type="button"
                                              className="workspace-btn-secondary workspace-btn-small"
                                              disabled={rowBusy}
                                              onClick={() =>
                                                void toggleInvoiceDispute(
                                                  invoice.id,
                                                  false,
                                                )
                                              }
                                            >
                                              {rowBusy
                                                ? t(
                                                    "customers.invoices.disputeSaving",
                                                  )
                                                : t(
                                                    "customers.invoices.clearDisputeButton",
                                                  )}
                                            </button>
                                          )}
                                        </td>
                                      </tr>
                                    );
                                  })}
                                </tbody>
                              </table>
                            </div>
                            <div className="le-table-footer">
                              <PaginationControls
                                totalItems={filteredInvoices.length}
                                currentPage={safeInvoicePage}
                                pageSize={INVOICE_PAGE_SIZE}
                                onPageChange={setInvoicePage}
                              />
                            </div>
                          </>
                        ))}
                  </div>
                </section>

                <section className="le-card">
                  <div className="le-card-header">
                    <div className="le-card-title-group">
                      <h2
                        id="customer-payments-heading"
                        className="le-card-title"
                      >
                        {t("customers.profile.paymentHistory")}
                      </h2>
                      {payments.status === "loaded" &&
                        payments.data.length > 0 && (
                          <span className="le-chart-readout">
                            {t("customers.analytics.totalCollected")}:{" "}
                            <bdi dir={rtl ? "rtl" : "ltr"}>
                              {formatMoneyCompact(
                                totalPaymentsCollected.toFixed(2),
                                currency,
                              )}
                            </bdi>
                          </span>
                        )}
                    </div>
                    {payments.status === "loaded" &&
                      paymentMethodOptions.length > 1 && (
                        <div className="le-pill-bar" role="group">
                          <button
                            type="button"
                            className={`le-filter-pill${
                              paymentMethodFilter === "all" ? " is-active" : ""
                            }`}
                            aria-pressed={paymentMethodFilter === "all"}
                            onClick={() => setPaymentMethodFilter("all")}
                          >
                            {t("customers.payments.filterAll")}
                          </button>
                          {paymentMethodOptions.map((method) => (
                            <button
                              key={method}
                              type="button"
                              className={`le-filter-pill${
                                paymentMethodFilter === method
                                  ? " is-active"
                                  : ""
                              }`}
                              aria-pressed={paymentMethodFilter === method}
                              onClick={() => setPaymentMethodFilter(method)}
                            >
                              {formatPaymentMethod(method, t)}
                            </button>
                          ))}
                        </div>
                      )}
                  </div>
                  <div className="le-card-body-flush">
                    {payments.status === "loading" && (
                      <div className="le-card-body">
                        <SectionLoading label={t("customers.financials.loading")} />
                      </div>
                    )}
                    {payments.status === "error" && (
                      <div className="le-card-body">
                        <p role="alert">{t(customerErrorKey(payments.code))}</p>
                      </div>
                    )}
                    {payments.status === "loaded" &&
                      payments.data.length === 0 && (
                        <div className="le-card-body">
                          <p className="customer-empty" role="status">
                            {t("customers.payments.empty")}
                          </p>
                        </div>
                      )}
                    {payments.status === "loaded" && payments.data.length > 0 && (
                      <div
                        className="customer-table-scroll"
                        role="region"
                        aria-label={t("customers.profile.paymentHistory")}
                        tabIndex={0}
                      >
                        <table className="le-data-table">
                          <thead>
                            <tr>
                              <th scope="col">
                                {t("customers.payments.date")}
                              </th>
                              <th scope="col">
                                {t("customers.payments.amount")}
                              </th>
                              <th scope="col">
                                {t("customers.payments.invoice")}
                              </th>
                              <th scope="col">
                                {t("customers.payments.method")}
                              </th>
                            </tr>
                          </thead>
                          <tbody>
                            {filteredPayments.map((payment) => (
                              <tr key={payment.id}>
                                <td>
                                  {formatDate(
                                    new Date(
                                      `${payment.payment_date}T00:00:00.000Z`,
                                    ),
                                    locale,
                                  )}
                                </td>
                                <td>
                                  <bdi dir="ltr">
                                    {formatExactCurrency(
                                      payment.amount,
                                      locale,
                                    )}
                                  </bdi>
                                </td>
                                <th scope="row">
                                  <bdi dir="ltr">{payment.invoice_number}</bdi>
                                </th>
                                <td dir="auto">
                                  {formatPaymentMethod(payment.method, t)}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                </section>
              </div>
            </div>

            {/* TAB 3: ACTIVITY & PROMISES */}
            <div
              id="panel-customer-activity"
              role="tabpanel"
              aria-labelledby="tab-customer-activity"
              hidden={activeTab !== "activity"}
              className="customer-tab-panel"
            >
              <div className="customer-activity-grid">
                <div className="customer-activity-main">
                  <section className="le-card">
                    <div className="le-card-header">
                      <h2 className="le-card-title">
                        {t("customers.activity.timelineTitle")}
                      </h2>
                      <div className="le-pill-bar" role="group">
                        {(
                          [
                            {
                              value: "all",
                              label: t("customers.activity.filterAll"),
                              count: activityTotalCount,
                            },
                            {
                              value: "notes",
                              label: t("customers.activity.filterNotes"),
                              count: memoryRecords.filter(
                                (r) => r.note_type !== "call_outcome",
                              ).length,
                            },
                            {
                              value: "calls",
                              label: t("customers.activity.filterCalls"),
                              count: memoryRecords.filter(
                                (r) => r.note_type === "call_outcome",
                              ).length,
                            },
                            {
                              value: "promises",
                              label: t("customers.activity.filterPromises"),
                              count: activePromises.length,
                            },
                          ] as const
                        ).map((pill) => (
                          <button
                            key={pill.value}
                            type="button"
                            className={`le-filter-pill${
                              activityFilter === pill.value ? " is-active" : ""
                            }`}
                            aria-pressed={activityFilter === pill.value}
                            onClick={() => setActivityFilter(pill.value)}
                          >
                            <span>{pill.label}</span>
                            <span className="filter-pill-count">
                              {formatNumber(pill.count, locale)}
                            </span>
                          </button>
                        ))}
                      </div>
                    </div>

                    <div className="le-card-body le-activity-body">
                      {deleteError && (
                        <p className="customer-error" role="alert">
                          {t(deleteError)}
                        </p>
                      )}

                      {activityFilter !== "promises" && (
                        <div className="le-activity-section">
                          <h3 className="le-subsection-title">
                            {t("customers.profile.collectionHistory")}
                          </h3>
                          {notes.status === "loading" ||
                          callResults.status === "loading" ? (
                            <SectionLoading label={t("customers.memory.loading")} />
                          ) : (
                            <>
                              {notes.status === "error" && (
                                <p role="alert">
                                  {t(customerErrorKey(notes.code))}
                                </p>
                              )}
                              {callResults.status === "error" && (
                                <p role="alert">
                                  {t(customerErrorKey(callResults.code))}
                                </p>
                              )}
                              {notes.status === "loaded" &&
                                callResults.status === "loaded" &&
                                filteredMemoryRecords.length === 0 && (
                                  <p className="customer-empty" role="status">
                                    {t("customers.memory.empty")}
                                  </p>
                                )}
                              {filteredMemoryRecords.length > 0 && (
                                <ul className="le-timeline">
                                  {filteredMemoryRecords.map((record) => {
                                    const resource =
                                      record.note_type === "call_outcome"
                                        ? "call-results"
                                        : "notes";
                                    const deleteKey = `${resource}:${record.id}`;
                                    const isConfirming =
                                      confirmDeleteKey === deleteKey;
                                    const isDeleting = deletingKey === deleteKey;
                                    const markerType =
                                      record.note_type === "call_outcome"
                                        ? "call"
                                        : "note";

                                    return (
                                      <li
                                        key={record.id}
                                        className="le-timeline-item"
                                      >
                                        <span
                                          className={`le-timeline-marker le-marker-${markerType}`}
                                          aria-hidden="true"
                                        />
                                        <div className="le-timeline-head">
                                          <StatusBadge
                                            tone={
                                              record.note_type === "call_outcome"
                                                ? "info"
                                                : "neutral"
                                            }
                                          >
                                            {t(noteTypeKeys[record.note_type])}
                                          </StatusBadge>
                                          <div className="customer-timeline-actions">
                                            <time
                                              className="le-timeline-time"
                                              dateTime={record.created_at}
                                            >
                                              {formatTimestamp(
                                                record.created_at,
                                              )}
                                            </time>
                                            {isManager && !isConfirming && (
                                              <button
                                                type="button"
                                                className="customer-delete-btn"
                                                disabled={isDeleting}
                                                onClick={() => {
                                                  setConfirmDeleteKey(
                                                    deleteKey,
                                                  );
                                                  setDeleteError(null);
                                                }}
                                              >
                                                {t("customers.activity.delete")}
                                              </button>
                                            )}
                                          </div>
                                        </div>
                                        <p className="le-timeline-body">
                                          {record.text}
                                        </p>
                                        <p className="le-timeline-meta">
                                          <span>
                                            {t("customers.memory.author")}:{" "}
                                            <span dir="auto">
                                              {displayAuthor(
                                                record.author_id,
                                                record.author_name,
                                              )}
                                            </span>
                                          </span>
                                          <span> · </span>
                                          <span>
                                            {t("customers.memory.source")}:{" "}
                                            {t(
                                              record.source === "ui"
                                                ? "customers.memory.sourceUi"
                                                : "customers.memory.sourceImport",
                                            )}
                                          </span>
                                        </p>
                                        {isManager && isConfirming && (
                                          <div className="le-inline-confirm">
                                            <span>
                                              {t(
                                                "customers.activity.deleteConfirm",
                                              )}
                                              ?
                                            </span>
                                            <div className="workspace-actions">
                                              <button
                                                type="button"
                                                className="customer-delete-btn is-confirm"
                                                disabled={isDeleting}
                                                onClick={() =>
                                                  void deleteActivityEntry(
                                                    resource,
                                                    record.id,
                                                  )
                                                }
                                              >
                                                {t(
                                                  "customers.activity.deleteConfirm",
                                                )}
                                              </button>
                                              <button
                                                type="button"
                                                className="customer-delete-btn"
                                                disabled={isDeleting}
                                                onClick={() =>
                                                  setConfirmDeleteKey(null)
                                                }
                                              >
                                                {t("customers.edit.cancel")}
                                              </button>
                                            </div>
                                          </div>
                                        )}
                                      </li>
                                    );
                                  })}
                                </ul>
                              )}
                            </>
                          )}
                        </div>
                      )}

                      {(activityFilter === "all" ||
                        activityFilter === "promises") && (
                        <div className="le-activity-section">
                          <h3 className="le-subsection-title">
                            {t("customers.profile.promises")}
                          </h3>
                          {promises.status === "loading" && (
                            <SectionLoading label={t("customers.memory.loading")} />
                          )}
                          {promises.status === "error" && (
                            <p role="alert">
                              {t(customerErrorKey(promises.code))}
                            </p>
                          )}
                          {promises.status === "loaded" &&
                            activePromises.length === 0 && (
                              <p className="customer-empty" role="status">
                                {t("customers.promises.empty")}
                              </p>
                            )}
                          {promises.status === "loaded" &&
                            activePromises.length > 0 && (
                              <ul className="le-timeline">
                                {activePromises.map((promise) => {
                                  const deleteKey = `promises:${promise.id}`;
                                  const isConfirming =
                                    confirmDeleteKey === deleteKey;
                                  const isDeleting = deletingKey === deleteKey;
                                  const markerType =
                                    promise.status === "broken"
                                      ? "broken"
                                      : "promise";

                                  return (
                                    <li
                                      key={promise.id}
                                      className="le-timeline-item"
                                    >
                                      <span
                                        className={`le-timeline-marker le-marker-${markerType}`}
                                        aria-hidden="true"
                                      />
                                      <div className="le-timeline-head">
                                        <StatusBadge
                                          tone={promiseStatusTone(
                                            promise.status,
                                          )}
                                        >
                                          {t(promiseStatusKeys[promise.status])}
                                        </StatusBadge>
                                        <div className="customer-timeline-actions">
                                          <time
                                            className="le-timeline-time"
                                            dateTime={promise.created_at}
                                          >
                                            {formatTimestamp(
                                              promise.created_at,
                                            )}
                                          </time>
                                          {isManager && !isConfirming && (
                                            <button
                                              type="button"
                                              className="customer-delete-btn"
                                              disabled={isDeleting}
                                              onClick={() => {
                                                setConfirmDeleteKey(deleteKey);
                                                setDeleteError(null);
                                              }}
                                            >
                                              {t("customers.activity.delete")}
                                            </button>
                                          )}
                                        </div>
                                      </div>
                                      <dl className="le-timeline-promise-box">
                                        <div>
                                          <dt>
                                            {t("customers.promises.invoice")}
                                          </dt>
                                          <dd>
                                            <bdi dir="ltr">
                                              {invoices.status === "loaded"
                                                ? invoices.data.invoices.find(
                                                    (invoice) =>
                                                      invoice.id ===
                                                      promise.invoice_id,
                                                  )?.invoice_number ??
                                                  promise.invoice_id
                                                : promise.invoice_id}
                                            </bdi>
                                          </dd>
                                        </div>
                                        <div>
                                          <dt>
                                            {t("customers.promises.amount")}
                                          </dt>
                                          <dd>
                                            <bdi dir="ltr">
                                              {formatExactCurrency(
                                                promise.promised_amount,
                                                locale,
                                              )}
                                            </bdi>
                                          </dd>
                                        </div>
                                        <div>
                                          <dt>{t("customers.promises.date")}</dt>
                                          <dd>
                                            {formatDate(
                                              new Date(
                                                `${promise.promise_date}T00:00:00.000Z`,
                                              ),
                                              locale,
                                            )}
                                          </dd>
                                        </div>
                                        <div>
                                          <dt>{t("customers.memory.author")}</dt>
                                          <dd dir="auto">
                                            {displayAuthor(
                                              promise.recorded_by,
                                              promise.recorded_by_name,
                                            )}
                                          </dd>
                                        </div>
                                        <div>
                                          <dt>
                                            {t("customers.promises.source")}
                                          </dt>
                                          <dd>
                                            {t(
                                              promise.source === "ui"
                                                ? "customers.promises.source.ui"
                                                : promise.source === "import"
                                                  ? "customers.promises.source.import"
                                                  : "customers.promises.source.legacy",
                                            )}
                                          </dd>
                                        </div>
                                      </dl>
                                      {isManager && isConfirming && (
                                        <div className="le-inline-confirm">
                                          <span>
                                            {t(
                                              "customers.activity.deleteConfirm",
                                            )}
                                            ?
                                          </span>
                                          <div className="workspace-actions">
                                            <button
                                              type="button"
                                              className="customer-delete-btn is-confirm"
                                              disabled={isDeleting}
                                              onClick={() =>
                                                void deleteActivityEntry(
                                                  "promises",
                                                  promise.id,
                                                )
                                              }
                                            >
                                              {t(
                                                "customers.activity.deleteConfirm",
                                              )}
                                            </button>
                                            <button
                                              type="button"
                                              className="customer-delete-btn"
                                              disabled={isDeleting}
                                              onClick={() =>
                                                setConfirmDeleteKey(null)
                                              }
                                            >
                                              {t("customers.edit.cancel")}
                                            </button>
                                          </div>
                                        </div>
                                      )}
                                    </li>
                                  );
                                })}
                              </ul>
                            )}
                        </div>
                      )}
                    </div>
                  </section>
                </div>

                <aside className="customer-activity-side">
                  <section className="le-card customer-quick-log-card">
                    <div className="le-card-header">
                      <h2 className="le-card-title">
                        {t("customers.activity.quickLogTitle")}
                      </h2>
                    </div>
                    <div className="le-card-body">
                      <div className="le-segmented-tabs" role="group">
                        <button
                          type="button"
                          className={`le-seg-btn${
                            quickLogMode === "note" ? " is-active" : ""
                          }`}
                          aria-pressed={quickLogMode === "note"}
                          onClick={() => {
                            setQuickLogMode("note");
                            setEntryType("note");
                            setEntryError(null);
                            setEntrySuccess(false);
                          }}
                        >
                          {t("customers.activity.modeNote")}
                        </button>
                        <button
                          type="button"
                          className={`le-seg-btn${
                            quickLogMode === "call-result" ? " is-active" : ""
                          }`}
                          aria-pressed={quickLogMode === "call-result"}
                          onClick={() => {
                            setQuickLogMode("call-result");
                            setEntryType("call-result");
                            setEntryError(null);
                            setEntrySuccess(false);
                          }}
                        >
                          {t("customers.activity.modeCall")}
                        </button>
                        <button
                          type="button"
                          className={`le-seg-btn${
                            quickLogMode === "promise" ? " is-active" : ""
                          }`}
                          aria-pressed={quickLogMode === "promise"}
                          onClick={() => {
                            setQuickLogMode("promise");
                            setPromiseError(null);
                            setPromiseSuccess(false);
                          }}
                        >
                          {t("customers.activity.modePromise")}
                        </button>
                      </div>

                    <div hidden={quickLogMode === "promise"}>
                      <form
                        className="customer-memory-form"
                        onSubmit={saveEntry}
                      >
                        <label htmlFor="customer-memory-type">
                          {t("customers.form.type")}
                        </label>
                        <select
                          id="customer-memory-type"
                          value={entryType}
                          disabled={isSubmitting}
                          onChange={(event) => {
                            if (isEntryType(event.target.value)) {
                              setEntryType(event.target.value);
                              setQuickLogMode(event.target.value);
                              setEntryError(null);
                              setEntrySuccess(false);
                            }
                          }}
                        >
                          <option value="note">
                            {t("customers.memory.note")}
                          </option>
                          <option value="call-result">
                            {t("customers.memory.callResult")}
                          </option>
                        </select>

                        <label htmlFor="customer-memory-text">
                          {t("customers.form.text")}
                        </label>
                        <textarea
                          id="customer-memory-text"
                          value={entryText}
                          maxLength={5000}
                          required
                          disabled={isSubmitting}
                          aria-describedby="customer-memory-help"
                          onChange={(event) => {
                            setEntryText(event.target.value);
                            setEntryError(null);
                            setEntrySuccess(false);
                          }}
                        />
                        <p id="customer-memory-help" className="customer-subtle">
                          {t("customers.form.help")}
                        </p>
                        {entryError && (
                          <p className="customer-error" role="alert">
                            {t(entryError)}
                          </p>
                        )}
                        {entrySuccess && (
                          <p
                            className="customer-success"
                            role="status"
                            aria-live="polite"
                          >
                            {t(
                              entryType === "note"
                                ? "customers.form.success.note"
                                : "customers.form.success.callResult",
                            )}
                          </p>
                        )}
                        <button type="submit" disabled={isSubmitting}>
                          {t(
                            isSubmitting
                              ? "customers.form.saving"
                              : "customers.form.save",
                          )}
                        </button>
                      </form>
                    </div>

                    <div hidden={quickLogMode !== "promise"}>
                      {invoices.status === "loaded" &&
                        invoices.data.invoices.length === 0 && (
                          <p
                            className="customer-unavailable-note"
                            role="status"
                          >
                            {t("customers.promises.noInvoices")}
                          </p>
                        )}
                      {invoices.status === "loaded" &&
                        invoices.data.invoices.length > 0 &&
                        eligiblePromiseInvoices.length === 0 && (
                          <p
                            className="customer-unavailable-note"
                            role="status"
                          >
                            {t("customers.promises.noEligibleInvoices")}
                          </p>
                        )}
                      {invoices.status === "error" && (
                        <p className="customer-unavailable-note" role="status">
                          {t("customers.promises.invoiceListUnavailable")}
                        </p>
                      )}
                      {invoices.status === "loaded" &&
                        eligiblePromiseInvoices.length > 0 && (
                          <form
                            className="customer-promise-form"
                            onSubmit={savePromise}
                          >
                            <h3>{t("customers.promises.form.title")}</h3>
                            <label htmlFor="customer-promise-invoice">
                              {t("customers.promises.invoice")}
                            </label>
                            <select
                              id="customer-promise-invoice"
                              required
                              value={promiseInvoiceId}
                              disabled={isPromiseSubmitting}
                              onChange={(event) => {
                                setPromiseInvoiceId(event.target.value);
                                setPromiseError(null);
                                setPromiseSuccess(false);
                              }}
                            >
                              <option value="">
                                {t("customers.promises.form.selectInvoice")}
                              </option>
                              {eligiblePromiseInvoices.map((invoice) => (
                                <option key={invoice.id} value={invoice.id}>
                                  {`${invoice.invoice_number} · ${invoice.due_date} · ${formatExactCurrency(
                                    invoice.balance ?? "0",
                                    locale,
                                  )}`}
                                </option>
                              ))}
                            </select>

                            <label htmlFor="customer-promise-amount">
                              {t("customers.promises.amount")}
                            </label>
                            <input
                              id="customer-promise-amount"
                              type="number"
                              min="0.01"
                              max="999999999999.99"
                              step="0.01"
                              required
                              value={promiseAmount}
                              disabled={isPromiseSubmitting}
                              onChange={(event) => {
                                setPromiseAmount(event.target.value);
                                setPromiseError(null);
                                setPromiseSuccess(false);
                              }}
                            />

                            <label htmlFor="customer-promise-date">
                              {t("customers.promises.date")}
                            </label>
                            <input
                              id="customer-promise-date"
                              type="date"
                              required
                              value={promiseDate}
                              disabled={isPromiseSubmitting}
                              onChange={(event) => {
                                setPromiseDate(event.target.value);
                                setPromiseError(null);
                                setPromiseSuccess(false);
                              }}
                            />
                            {promiseError && (
                              <p className="customer-error" role="alert">
                                {t(promiseError)}
                              </p>
                            )}
                            {promiseSuccess && (
                              <p
                                className="customer-success"
                                role="status"
                                aria-live="polite"
                              >
                                {t("customers.promises.form.success")}
                              </p>
                            )}
                            <button
                              type="submit"
                              disabled={isPromiseSubmitting}
                            >
                              {t(
                                isPromiseSubmitting
                                  ? "customers.promises.form.saving"
                                  : "customers.promises.form.save",
                              )}
                            </button>
                          </form>
                        )}
                    </div>
                    </div>
                  </section>
                </aside>
              </div>
            </div>

            {/* TAB 4: AI COPILOT & RECOMMENDATIONS */}
            <div
              id="panel-customer-ai"
              role="tabpanel"
              aria-labelledby="tab-customer-ai"
              hidden={activeTab !== "ai"}
              className="customer-tab-panel"
            >
              <div className="le-ai-intro-strip">
                <div className="le-ai-intro-copy">
                  <StatusBadge tone="ai">{t("customers.ai.badge")}</StatusBadge>
                  <p>{t("customers.ai.workspaceHint")}</p>
                </div>
                <button
                  type="button"
                  className="le-btn-secondary le-btn-sm"
                  onClick={() => setChatOpen((open) => !open)}
                >
                  {t(chatOpen ? "copilot.toggleHide" : "copilot.toggleShow")}
                </button>
              </div>
              <div
                className={`customer-ai-workspace${chatOpen ? "" : " is-chat-collapsed"}`}
              >
                <RecommendationPanel
                  customerId={customerId}
                  invoiceState={invoices}
                  totalOutstanding={
                    invoices.status === "loaded"
                      ? invoices.data.total_outstanding
                      : null
                  }
                  onQueueResolved={handleQueueResolved}
                />
                {chatOpen && (
                  <CopilotChat
                    customerId={customerId}
                    reportDate={
                      invoices.status === "loaded"
                        ? invoices.data.report_date
                        : null
                    }
                    onCollapse={() => setChatOpen(false)}
                  />
                )}
              </div>
            </div>

            <p className="customer-subtle">
              {t("customers.profile.createdAt")}:{" "}
              <time dateTime={customer.data.created_at}>
                {formatTimestamp(customer.data.created_at)}
              </time>
            </p>
          </>
        )}
      </div>
    </CustomerPageFrame>
  );
}

export default function CustomerProfileRoute() {
  const params = useParams<{ customerId: string }>();
  const customerId =
    typeof params.customerId === "string" ? params.customerId : "";
  return <CustomerProfilePage key={customerId} customerId={customerId} />;
}
