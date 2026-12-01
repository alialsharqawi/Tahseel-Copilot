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
import { formatDate, formatDateTime } from "../../i18n/formatters";
import { formatMoneyCompact } from "../../dashboard/formatters";
import {
  customerErrorCode,
  customerErrorKey,
  CustomerApiError,
  readCsrfToken,
  requestCustomerJson,
} from "../customer-api";
import { CustomerPageFrame } from "../customer-page-frame";
import {
  parseCustomer,
  parseCustomerNote,
  parseCustomerNotes,
  parseCustomerRisk,
  parsePromiseRecords,
  type Customer,
  type CustomerNote,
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
  const submissionInFlight = useRef(false);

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
                {unavailableCardValue(t("customers.unavailable"))}
                <p>{t("customers.unavailable.receivablesReason")}</p>
              </article>
              <article className="customer-summary customer-summary-muted">
                <h3>{t("customers.summary.overdue")}</h3>
                {unavailableCardValue(t("customers.unavailable"))}
                <p>{t("customers.unavailable.receivablesReason")}</p>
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
                      const factorDetail = formatFactorDetail(factor.detail, t);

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

            <div className="customer-panel-grid">
              <section className="customer-panel">
                <h2>{t("customers.profile.invoices")}</h2>
                <p className="customer-unavailable-note" role="status">
                  {t("customers.unavailable.invoicesReason")}
                </p>
              </section>
              <section className="customer-panel">
                <h2>{t("customers.profile.paymentHistory")}</h2>
                <p className="customer-unavailable-note" role="status">
                  {t("customers.unavailable.invoicesReason")}
                </p>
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
                                <dd dir="ltr">{promise.invoice_id}</dd>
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
                            </dl>
                          </li>
                        ))}
                    </ul>
                  )}
                <p className="customer-unavailable-note" role="status">
                  {t("customers.promises.createUnavailable")}
                </p>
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

            <section className="customer-panel customer-unavailable-panel">
              <h2>{t("customers.profile.policies")}</h2>
              <p>{t("customers.unavailable.policiesReason")}</p>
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
