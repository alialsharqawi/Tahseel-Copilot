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
import { useLocale } from "../../i18n/locale-provider";
import type { TranslationKey } from "../../i18n/dictionaries";
import {
  formatCurrency,
  formatDate,
  formatDateTime,
  formatNumber,
} from "../../i18n/formatters";
import { formatMoneyCompact } from "../../dashboard/formatters";
import {
  customerErrorCode,
  customerErrorKey,
  CustomerApiError,
  readCsrfToken,
  requestCustomerJson,
} from "../customer-api";
import { CustomerPageFrame } from "../customer-page-frame";
import { RecommendationPanel } from "../recommendation-panel";
import {
  parseCustomer,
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
  type CustomerRisk,
  type LoadState,
  type PromiseRecord,
} from "../customer-data";

type RiskState =
  | LoadState<CustomerRisk>
  | { status: "unavailable"; code: number };

type EntryType = "note" | "call-result";

function isEntryType(value: unknown): value is EntryType {
  return value === "note" || value === "call-result";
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
        match[1],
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
        match[1],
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
    /^recent average delay (\d+(?:\.\d+)?) days, 12-month average delay (\d+(?:\.\d+)?) days$/.exec(
      detail,
    );
  if (match) {
    return {
      text: t("customers.factor.detail.recentAverage")
        .replace("{recent}", match[1])
        .replace("{historical}", match[2]),
    };
  }

  match =
    /^recent average delay (\d+(?:\.\d+)?) days, 12-month average (\d+(?:\.\d+)?) days$/.exec(
      detail,
    );
  if (match) {
    return {
      text: t("customers.factor.detail.recentAverage")
        .replace("{recent}", match[1])
        .replace("{historical}", match[2]),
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

function CustomerProfilePage({ customerId }: { customerId: string }) {
  const { status: authStatus, user, refreshSession } = useAuth();
  const { locale, t } = useLocale();

  const [customer, setCustomer] = useState<LoadState<Customer>>({
    status: "loading",
  });
  const [risk, setRisk] = useState<RiskState>({ status: "loading" });
  const [invoices, setInvoices] = useState<LoadState<CustomerInvoiceList>>({
    status: "loading",
  });
  const [payments, setPayments] = useState<LoadState<CustomerPayment[]>>({
    status: "loading",
  });
  const [notes, setNotes] = useState<LoadState<CustomerNote[]>>({
    status: "loading",
  });
  const [callResults, setCallResults] = useState<LoadState<CustomerNote[]>>({
    status: "loading",
  });
  const [createdEntries, setCreatedEntries] = useState<CustomerNote[]>([]);
  const [promises, setPromises] = useState<LoadState<PromiseRecord[]>>({
    status: "loading",
  });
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
  const submissionInFlight = useRef(false);
  const promiseSubmissionInFlight = useRef(false);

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
    setCustomer({ status: "loading" });
    setRisk({ status: "loading" });
    setInvoices({ status: "loading" });
    setPayments({ status: "loading" });
    setNotes({ status: "loading" });
    setCallResults({ status: "loading" });
    setPromises({ status: "loading" });
    setRetryCount((count) => count + 1);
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
        ): LoadState<CustomerNote[]> => ({
          status: "loaded",
          data: [
            ...(state.status === "loaded" ? state.data : []),
            created,
          ].sort(
            (left, right) =>
              Date.parse(right.created_at) - Date.parse(left.created_at),
          ),
        });
        setCreatedEntries((records) => [created, ...records]);
        if (entryType === "note") {
          if (notes.status === "loaded") {
            setNotes(appendEntry(notes));
          }
        } else {
          if (callResults.status === "loaded") {
            setCallResults(appendEntry(callResults));
          }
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
          await refreshSession();
        }
      } finally {
        submissionInFlight.current = false;
        setIsSubmitting(false);
      }
    },
    [callResults, customerId, entryText, entryType, notes, refreshSession],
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
      const selectedInvoice =
        invoices.status === "loaded" &&
        invoices.data.invoices.some((invoice) => invoice.id === promiseInvoiceId);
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
          await refreshSession();
        }
      } finally {
        promiseSubmissionInFlight.current = false;
        setIsPromiseSubmitting(false);
      }
    },
    [
      customerId,
      invoices,
      promiseAmount,
      promiseDate,
      promiseInvoiceId,
      refreshSession,
    ],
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

  const pendingPromiseCount =
    promises.status === "loaded"
      ? promises.data.filter(
          (promise) => promise.status === "pending" && !promise.deleted_at,
        ).length
      : null;

  const riskScore = risk.status === "loaded" ? risk.data.score : null;
  const activeRisk = risk.status === "loaded" ? risk.data : null;
  const maxFactorPoints = activeRisk
    ? Math.max(0, ...activeRisk.factors.map((factor) => factor.points))
    : 0;
  const hasResourceError = [
    customer,
    risk,
    invoices,
    payments,
    notes,
    callResults,
    promises,
  ].some((resource) => resource.status === "error");

  function displayAuthor(authorId: string): string {
    return authorId === user?.id ? user.name : authorId;
  }

  function formatTimestamp(value: string): string {
    return formatDateTime(new Date(value), locale);
  }

  return (
    <CustomerPageFrame title="customers.profile.title">
      <div className="customer-profile">
        <Link className="customer-back-link" href="/customers">
          {t("customers.profile.back")}
        </Link>
        {hasResourceError && (
          <button
            className="customer-retry"
            type="button"
            onClick={retry}
          >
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
            <header className="customer-profile-heading">
              <div>
                <h2>{customer.data.name}</h2>
                <p>
                  {t("customers.profile.customerId")}:{" "}
                  <span dir="ltr">{customer.data.id}</span>
                </p>
              </div>
              <span className="customer-status">
                {t(customerStatusKeys[customer.data.status])}
              </span>
            </header>

            <section
              className="customer-summary-grid"
              aria-label={t("customers.profile.summary")}
            >
              <article className="customer-summary customer-summary-muted">
                <h3>{t("customers.summary.outstanding")}</h3>
                {invoices.status === "loading" && (
                  <span role="status">{t("customers.loading")}</span>
                )}
                {invoices.status === "loaded" && (
                  <strong className="customer-summary-value" dir="ltr">
                    {formatCurrency(
                      Number(invoices.data.total_outstanding),
                      locale,
                    )}
                  </strong>
                )}
                {invoices.status === "error" && (
                  <span>{t(customerErrorKey(invoices.code))}</span>
                )}
              </article>
              <article className="customer-summary customer-summary-muted">
                <h3>{t("customers.summary.overdue")}</h3>
                {invoices.status === "loading" && (
                  <span role="status">{t("customers.loading")}</span>
                )}
                {invoices.status === "loaded" && (
                  <strong className="customer-summary-value" dir="ltr">
                    {formatCurrency(
                      Number(invoices.data.overdue_amount),
                      locale,
                    )}
                  </strong>
                )}
                {invoices.status === "error" && (
                  <span>{t(customerErrorKey(invoices.code))}</span>
                )}
              </article>
              <article className="customer-summary customer-summary-risk">
                <h3>{t("customers.summary.riskScore")}</h3>
                {risk.status === "loading" && (
                  <span role="status">{t("customers.loading")}</span>
                )}
                {riskScore !== null && (
                  <strong className="customer-summary-value" dir="ltr">
                    {riskScore}
                  </strong>
                )}
                {risk.status === "error" && (
                  <span>{t(customerErrorKey(risk.code))}</span>
                )}
                {risk.status === "unavailable" && (
                  <span>{t("customers.unavailable")}</span>
                )}
              </article>
              <article className="customer-summary customer-summary-muted">
                <h3>{t("customers.summary.priority")}</h3>
                {unavailableCardValue(t("customers.unavailable"))}
                <p>
                  <Link href="/queue">
                    {t("customers.unavailable.priorityReason")}
                  </Link>
                </p>
              </article>
              <article className="customer-summary">
                <h3>{t("customers.summary.pendingPromises")}</h3>
                {promises.status === "loading" && (
                  <span role="status">{t("customers.loading")}</span>
                )}
                {pendingPromiseCount !== null && (
                  <strong className="customer-summary-value" dir="ltr">
                    {pendingPromiseCount}
                  </strong>
                )}
                {promises.status === "error" && (
                  <span>{t(customerErrorKey(promises.code))}</span>
                )}
              </article>
            </section>

            <section className="customer-panel customer-details">
              <h2>{t("customers.profile.details")}</h2>
              <dl className="customer-details-grid">
                <div>
                  <dt>{t("customers.profile.contactPerson")}</dt>
                  <dd>{customer.data.contact_person ?? t("customers.unavailable")}</dd>
                </div>
                <div>
                  <dt>{t("customers.profile.phone")}</dt>
                  <dd dir="ltr">{customer.data.phone ?? t("customers.unavailable")}</dd>
                </div>
                <div>
                  <dt>{t("customers.profile.email")}</dt>
                  <dd dir="ltr">{customer.data.email ?? t("customers.unavailable")}</dd>
                </div>
                <div>
                  <dt>{t("customers.profile.creditLimit")}</dt>
                  <dd dir="ltr">
                    {customer.data.credit_limit === null
                      ? t("customers.unavailable")
                      : formatMoneyCompact(
                          customer.data.credit_limit,
                          t("dashboard.currency"),
                        )}
                  </dd>
                </div>
                <div>
                  <dt>{t("customers.profile.paymentTerms")}</dt>
                  <dd>{customer.data.payment_terms}</dd>
                </div>
                <div>
                  <dt>{t("customers.profile.totalPurchases")}</dt>
                  <dd>{t("customers.unavailable")}</dd>
                </div>
                <div>
                  <dt>{t("customers.profile.tier")}</dt>
                  <dd>{t(customerTierKeys[customer.data.tier])}</dd>
                </div>
                <div>
                  <dt>{t("customers.profile.salesRep")}</dt>
                  <dd>{customer.data.sales_rep ?? t("customers.unavailable")}</dd>
                </div>
                <div>
                  <dt>{t("customers.profile.assignedCollector")}</dt>
                  <dd dir="ltr">
                    {customer.data.assigned_collector ??
                      t("customers.unavailable")}
                  </dd>
                </div>
                <div>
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
                <div>
                  <dt>{t("customers.profile.disputeStatus")}</dt>
                  <dd>{t("customers.unavailable")}</dd>
                </div>
              </dl>
            </section>

            <div className="customer-profile-ai-grid">
              <section className="customer-panel customer-risk">
                <div className="customer-section-heading">
                  <div>
                    <h2>{t("customers.profile.factors")}</h2>
                    <p>{t("customers.factor.relativeNote")}</p>
                  </div>
                  {activeRisk && (
                    <span
                      className={`customer-risk-level customer-risk-${activeRisk.level.toLowerCase()}`}
                    >
                      {t(
                        riskLevelKeys[activeRisk.level],
                      )}
                    </span>
                  )}
                </div>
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
                      <strong dir="ltr">{activeRisk.score}</strong>
                    </p>
                    <ul className="customer-factor-list">
                      {activeRisk.factors.map((factor) => {
                        const factorLabel = factorLabelKeys[factor.factor]
                          ? t(factorLabelKeys[factor.factor])
                          : factor.factor;
                        const factorDetail = formatFactorDetail(
                          factor.detail,
                          t,
                        );

                        return (
                          <li key={factor.factor}>
                            <div className="customer-factor-heading">
                              <strong>{factorLabel}</strong>
                              <span dir="ltr">
                                {factor.points} {t("customers.factor.points")}
                              </span>
                            </div>
                            <div
                              className="customer-factor-meter"
                              role="meter"
                              aria-label={`${factorLabel}: ${factor.points} ${t("customers.factor.points")}`}
                              aria-valuemin={0}
                              aria-valuemax={maxFactorPoints || 1}
                              aria-valuenow={factor.points}
                            >
                              <span
                                style={{
                                  inlineSize: `${
                                    maxFactorPoints === 0
                                      ? 0
                                      : (factor.points / maxFactorPoints) * 100
                                  }%`,
                                }}
                              />
                            </div>
                            <p lang={factorDetail.lang ?? locale}>
                              {factorDetail.text}
                            </p>
                          </li>
                        );
                      })}
                    </ul>
                    <p className="customer-subtle">
                      {t("customers.factor.calculatedAt")}:{" "}
                      <time dateTime={activeRisk.calculated_at}>
                        {formatTimestamp(activeRisk.calculated_at)}
                      </time>
                    </p>
                  </>
                )}
              </section>
              <RecommendationPanel
                customerId={customerId}
                invoiceState={invoices}
              />
            </div>

            <div className="customer-panel-grid">
              <section className="customer-panel">
                <h2 id="customer-invoices-heading">
                  {t("customers.profile.invoices")}
                </h2>
                {invoices.status === "loaded" && (
                  <p className="customer-subtle">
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
                {invoices.status === "loading" && (
                  <SectionLoading label={t("customers.financials.loading")} />
                )}
                {invoices.status === "error" && (
                  <p role="alert">{t(customerErrorKey(invoices.code))}</p>
                )}
                {invoices.status === "loaded" &&
                  invoices.data.invoices.length === 0 && (
                    <p className="customer-empty" role="status">
                      {t("customers.invoices.empty")}
                    </p>
                  )}
                {invoices.status === "loaded" &&
                  invoices.data.invoices.length > 0 && (
                    <div
                      className="customer-table-scroll"
                      role="region"
                      aria-label={t("customers.profile.invoices")}
                      tabIndex={0}
                    >
                      <table className="customer-financial-table">
                        <thead>
                          <tr>
                            <th scope="col">{t("customers.invoices.number")}</th>
                            <th scope="col">{t("customers.invoices.amount")}</th>
                            <th scope="col">{t("customers.invoices.paid")}</th>
                            <th scope="col">{t("customers.invoices.balance")}</th>
                            <th scope="col">{t("customers.invoices.dueDate")}</th>
                            <th scope="col">{t("customers.invoices.status")}</th>
                            <th scope="col">
                              {t("customers.invoices.daysOverdue")}
                            </th>
                          </tr>
                        </thead>
                        <tbody>
                          {invoices.data.invoices.map((invoice) => (
                            <tr key={invoice.id}>
                              <th scope="row" dir="ltr">
                                {invoice.invoice_number}
                              </th>
                              <td dir="ltr">
                                {formatCurrency(Number(invoice.amount), locale)}
                              </td>
                              <td dir="ltr">
                                {formatCurrency(
                                  Number(invoice.paid_amount),
                                  locale,
                                )}
                              </td>
                              <td dir="ltr">
                                {invoice.balance === null
                                  ? t("customers.invoices.notYetRecorded")
                                  : formatCurrency(
                                      Number(invoice.balance),
                                      locale,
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
                              <td>
                                {t(
                                  invoice.balance === null
                                    ? "customers.invoices.notYetRecorded"
                                    : invoiceStatusKeys[invoice.status],
                                )}
                              </td>
                              <td dir="ltr">
                                {invoice.days_overdue === null
                                  ? t("customers.invoices.notOverdue")
                                  : formatNumber(invoice.days_overdue, locale)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
              </section>
              <section className="customer-panel">
                <h2 id="customer-payments-heading">
                  {t("customers.profile.paymentHistory")}
                </h2>
                {payments.status === "loading" && (
                  <SectionLoading label={t("customers.financials.loading")} />
                )}
                {payments.status === "error" && (
                  <p role="alert">{t(customerErrorKey(payments.code))}</p>
                )}
                {payments.status === "loaded" &&
                  payments.data.length === 0 && (
                    <p className="customer-empty" role="status">
                      {t("customers.payments.empty")}
                    </p>
                  )}
                {payments.status === "loaded" && payments.data.length > 0 && (
                  <div
                    className="customer-table-scroll"
                    role="region"
                    aria-label={t("customers.profile.paymentHistory")}
                    tabIndex={0}
                  >
                    <table className="customer-financial-table">
                      <thead>
                        <tr>
                          <th scope="col">{t("customers.payments.date")}</th>
                          <th scope="col">{t("customers.payments.amount")}</th>
                          <th scope="col">{t("customers.payments.invoice")}</th>
                          <th scope="col">{t("customers.payments.method")}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {payments.data.map((payment) => (
                          <tr key={payment.id}>
                            <td>
                              {formatDate(
                                new Date(
                                  `${payment.payment_date}T00:00:00.000Z`,
                                ),
                                locale,
                              )}
                            </td>
                            <td dir="ltr">
                              {formatCurrency(Number(payment.amount), locale)}
                            </td>
                            <th scope="row" dir="ltr">
                              {payment.invoice_number}
                            </th>
                            <td dir="auto">{payment.method}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </div>

            <div className="customer-panel-grid customer-memory-layout">
              <section className="customer-panel">
                <h2>{t("customers.profile.collectionHistory")}</h2>
                {notes.status === "loading" ||
                callResults.status === "loading" ? (
                  <SectionLoading label={t("customers.memory.loading")} />
                ) : (
                  <>
                    {notes.status === "error" && (
                      <p role="alert">{t(customerErrorKey(notes.code))}</p>
                    )}
                    {callResults.status === "error" && (
                      <p role="alert">{t(customerErrorKey(callResults.code))}</p>
                    )}
                    {notes.status === "loaded" &&
                      callResults.status === "loaded" &&
                      memoryRecords.length === 0 && (
                        <p className="customer-empty" role="status">
                          {t("customers.memory.empty")}
                        </p>
                      )}
                    {memoryRecords.length > 0 && (
                      <ul className="customer-timeline">
                        {memoryRecords.map((record) => (
                          <li key={record.id}>
                            <div className="customer-timeline-heading">
                              <strong>{t(noteTypeKeys[record.note_type])}</strong>
                              <time dateTime={record.created_at}>
                                {formatTimestamp(record.created_at)}
                              </time>
                            </div>
                            <p>{record.text}</p>
                            <p className="customer-subtle">
                              <span>
                                {t("customers.memory.author")}:{" "}
                                <span dir="auto">
                                  {displayAuthor(record.author_id)}
                                </span>
                              </span>
                              <span>
                                {t("customers.memory.source")}:{" "}
                                {t(
                                  record.source === "ui"
                                    ? "customers.memory.sourceUi"
                                    : "customers.memory.sourceImport",
                                )}
                              </span>
                            </p>
                          </li>
                        ))}
                      </ul>
                    )}
                  </>
                )}
              </section>

              <section className="customer-panel">
                <h2>{t("customers.profile.promises")}</h2>
                {promises.status === "loading" && (
                  <SectionLoading label={t("customers.memory.loading")} />
                )}
                {promises.status === "error" && (
                  <p role="alert">{t(customerErrorKey(promises.code))}</p>
                )}
                {promises.status === "loaded" &&
                  promises.data.filter((promise) => !promise.deleted_at).length ===
                    0 && (
                    <p className="customer-empty" role="status">
                      {t("customers.promises.empty")}
                    </p>
                  )}
                {promises.status === "loaded" &&
                  promises.data.filter((promise) => !promise.deleted_at).length >
                    0 && (
                    <ul className="customer-promise-list">
                      {promises.data
                        .filter((promise) => !promise.deleted_at)
                        .map((promise) => (
                          <li key={promise.id}>
                            <div className="customer-promise-heading">
                              <strong
                                className={`customer-promise-status customer-promise-${promise.status}`}
                              >
                                {t(
                                  promiseStatusKeys[promise.status],
                                )}
                              </strong>
                              <time dateTime={promise.created_at}>
                                {formatTimestamp(promise.created_at)}
                              </time>
                            </div>
                            <dl>
                              <div>
                                <dt>{t("customers.promises.invoice")}</dt>
                                <dd dir="ltr">
                                  {invoices.status === "loaded"
                                    ? invoices.data.invoices.find(
                                        (invoice) =>
                                          invoice.id === promise.invoice_id,
                                      )?.invoice_number ?? promise.invoice_id
                                    : promise.invoice_id}
                                </dd>
                              </div>
                              <div>
                                <dt>{t("customers.promises.amount")}</dt>
                                <dd dir="ltr">
                                  {formatMoneyCompact(
                                    promise.promised_amount,
                                    t("dashboard.currency"),
                                  )}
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
                                  {displayAuthor(promise.recorded_by)}
                                </dd>
                              </div>
                              <div>
                                <dt>{t("customers.promises.source")}</dt>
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
                          </li>
                        ))}
                    </ul>
                  )}
                {invoices.status === "loaded" &&
                  invoices.data.invoices.length === 0 && (
                    <p className="customer-unavailable-note" role="status">
                      {t("customers.promises.noInvoices")}
                    </p>
                  )}
                {invoices.status === "error" && (
                  <p className="customer-unavailable-note" role="status">
                    {t("customers.promises.invoiceListUnavailable")}
                  </p>
                )}
                {invoices.status === "loaded" &&
                  invoices.data.invoices.length > 0 && (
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
                        {invoices.data.invoices.map((invoice) => (
                          <option key={invoice.id} value={invoice.id}>
                            {invoice.invoice_number}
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
                      <button type="submit" disabled={isPromiseSubmitting}>
                        {t(
                          isPromiseSubmitting
                            ? "customers.promises.form.saving"
                            : "customers.promises.form.save",
                        )}
                      </button>
                    </form>
                  )}
              </section>
            </div>

            <section className="customer-panel customer-memory-form-panel">
              <h2>{t("customers.form.title")}</h2>
              <form className="customer-memory-form" onSubmit={saveEntry}>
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
                      setEntryError(null);
                      setEntrySuccess(false);
                    }
                  }}
                >
                  <option value="note">{t("customers.memory.note")}</option>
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
                  <p className="customer-success" role="status" aria-live="polite">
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
            </section>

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
