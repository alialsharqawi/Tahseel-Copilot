"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";

import { useAuth } from "../components/auth-provider";
import { PaginationControls } from "../components/pagination";
import { CustomerPageFrame } from "../customers/customer-page-frame";
import type { TranslationKey } from "../i18n/dictionaries";
import { formatCurrency, formatDate, formatNumber } from "../i18n/formatters";
import { useLocale } from "../i18n/locale-provider";
import {
  BffApiError,
  isRecord,
  parseDateTimeForDisplay,
  parseIsoDateForDisplay,
  readCsrfToken,
  requestBffJson,
  subtractDecimalStrings,
} from "../lib/bff-client";

type DisputedInvoiceItem = {
  id: string;
  customer_id: string;
  customer_name: string;
  invoice_number: string;
  invoice_date: string;
  due_date: string;
  amount: string;
  paid_amount: string;
  balance: string;
  days_overdue: number | null;
  status: "disputed";
  dispute_reason: string | null;
  disputed_by: string | null;
  disputed_by_name: string | null;
  disputed_at: string | null;
  assigned_collector: string | null;
  assigned_collector_name: string | null;
};

type DisputedInvoiceList = {
  report_date: string;
  count: number;
  total_disputed_outstanding: string;
  items: DisputedInvoiceItem[];
};

type LoadState =
  | { status: "loading" }
  | { status: "loaded"; data: DisputedInvoiceList }
  | { status: "error"; messageKey: TranslationKey };

function parseDisputedInvoiceItem(value: unknown): DisputedInvoiceItem | null {
  if (!isRecord(value)) {
    return null;
  }
  if (
    typeof value.id !== "string" ||
    typeof value.customer_id !== "string" ||
    typeof value.customer_name !== "string" ||
    typeof value.invoice_number !== "string" ||
    typeof value.due_date !== "string" ||
    typeof value.amount !== "string" ||
    typeof value.balance !== "string"
  ) {
    return null;
  }

  return {
    id: value.id,
    customer_id: value.customer_id,
    customer_name: value.customer_name,
    invoice_number: value.invoice_number,
    invoice_date:
      typeof value.invoice_date === "string" ? value.invoice_date : value.due_date,
    due_date: value.due_date,
    amount: value.amount,
    paid_amount:
      typeof value.paid_amount === "string" ? value.paid_amount : "0.00",
    balance: value.balance,
    days_overdue:
      typeof value.days_overdue === "number" ? value.days_overdue : null,
    status: "disputed",
    dispute_reason:
      typeof value.dispute_reason === "string" ? value.dispute_reason : null,
    disputed_by:
      typeof value.disputed_by === "string" ? value.disputed_by : null,
    disputed_by_name:
      typeof value.disputed_by_name === "string" ? value.disputed_by_name : null,
    disputed_at:
      typeof value.disputed_at === "string" ? value.disputed_at : null,
    assigned_collector:
      typeof value.assigned_collector === "string"
        ? value.assigned_collector
        : null,
    assigned_collector_name:
      typeof value.assigned_collector_name === "string"
        ? value.assigned_collector_name
        : null,
  };
}

function parseDisputedInvoiceList(value: unknown): DisputedInvoiceList | null {
  if (
    !isRecord(value) ||
    typeof value.report_date !== "string" ||
    typeof value.count !== "number" ||
    typeof value.total_disputed_outstanding !== "string" ||
    !Array.isArray(value.items)
  ) {
    return null;
  }

  const items: DisputedInvoiceItem[] = [];
  for (const raw of value.items) {
    const parsed = parseDisputedInvoiceItem(raw);
    if (!parsed) {
      return null;
    }
    items.push(parsed);
  }

  return {
    report_date: value.report_date,
    count: value.count,
    total_disputed_outstanding: value.total_disputed_outstanding,
    items,
  };
}

function formatMoney(value: string, locale: "en" | "ar"): string {
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) {
    return value;
  }
  return formatCurrency(numeric, locale);
}

function clearErrorKey(error: unknown): TranslationKey {
  if (error instanceof BffApiError) {
    if (error.code === "csrf_invalid") {
      return "disputed.error.csrf";
    }
    if (error.status === 401) {
      return "disputed.error.unauthorized";
    }
    if (error.status === 403) {
      return "disputed.error.forbidden";
    }
    if (error.status === 404) {
      return "disputed.error.notFound";
    }
    if (error.status === 409) {
      return "disputed.error.conflict";
    }
  }
  return "disputed.error.clear";
}

const PAGE_SIZE = 20;

export default function DisputedInvoicesPage() {
  const { status: authStatus, user, refreshSession } = useAuth();
  const { locale, t } = useLocale();

  const [state, setState] = useState<LoadState>({ status: "loading" });
  const [reportDateInput, setReportDateInput] = useState("");
  const [appliedReportDate, setAppliedReportDate] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [reloadTick, setReloadTick] = useState(0);

  const [clearingId, setClearingId] = useState<string | null>(null);
  const [clearanceNote, setClearanceNote] = useState("");
  const [isSubmittingClear, setIsSubmittingClear] = useState(false);
  const [actionError, setActionError] = useState<TranslationKey | null>(null);
  const [actionSuccess, setActionSuccess] = useState<TranslationKey | null>(null);

  const canClearDispute =
    user?.role === "owner" || user?.role === "finance_manager";
  const isCollector = user?.role === "collector";

  useEffect(() => {
    if (authStatus !== "authenticated") {
      return;
    }

    const controller = new AbortController();

    async function loadDisputedInvoices() {
      try {
        const query = appliedReportDate
          ? `?report_date=${encodeURIComponent(appliedReportDate)}`
          : "";
        const raw = await requestBffJson(`/bff/invoices/disputed${query}`, {
          method: "GET",
          signal: controller.signal,
        });
        const parsed = parseDisputedInvoiceList(raw);
        if (!parsed) {
          setState({ status: "error", messageKey: "disputed.error.load" });
          return;
        }
        setState({ status: "loaded", data: parsed });
        setReportDateInput((current) => current || parsed.report_date);
      } catch (error) {
        if (controller.signal.aborted) {
          return;
        }
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession();
          if (controller.signal.aborted) {
            return;
          }
          setState({
            status: "error",
            messageKey: "disputed.error.unauthorized",
          });
          return;
        }
        setState({ status: "error", messageKey: "disputed.error.load" });
      }
    }

    void loadDisputedInvoices();
    return () => controller.abort();
  }, [appliedReportDate, authStatus, refreshSession, reloadTick]);

  const filteredItems = useMemo(() => {
    if (state.status !== "loaded") {
      return [];
    }
    const query = search.trim().toLocaleLowerCase();
    if (!query) {
      return state.data.items;
    }
    return state.data.items.filter((item) => {
      const reason = item.dispute_reason?.toLocaleLowerCase() ?? "";
      return (
        item.invoice_number.toLocaleLowerCase().includes(query) ||
        item.customer_name.toLocaleLowerCase().includes(query) ||
        reason.includes(query)
      );
    });
  }, [search, state]);

  const totalPages = Math.max(1, Math.ceil(filteredItems.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const pagedItems = useMemo(
    () =>
      filteredItems.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE),
    [filteredItems, safePage],
  );

  const handleApplyDate = useCallback(
    (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      setActionError(null);
      setActionSuccess(null);
      setPage(1);
      setState({ status: "loading" });
      setAppliedReportDate(reportDateInput.trim());
    },
    [reportDateInput],
  );

  const handleRefresh = useCallback(() => {
    setActionError(null);
    setActionSuccess(null);
    setPage(1);
    setState({ status: "loading" });
    setReloadTick((tick) => tick + 1);
  }, []);

  const handleConfirmClear = useCallback(
    async (item: DisputedInvoiceItem) => {
      setActionError(null);
      setActionSuccess(null);

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setActionError("disputed.error.csrf");
        return;
      }

      setIsSubmittingClear(true);
      try {
        const trimmedNote = clearanceNote.trim();
        await requestBffJson(
          `/bff/customers/${item.customer_id}/invoices/${item.id}/dispute`,
          {
            method: "PATCH",
            headers: {
              "Content-Type": "application/json",
              "X-CSRF-Token": csrfToken,
            },
            body: JSON.stringify({
              disputed: false,
              reason: trimmedNote ? trimmedNote : null,
            }),
          },
        );

        setState((prev) => {
          if (prev.status !== "loaded") {
            return prev;
          }
          const remaining = prev.data.items.filter(
            (entry) => entry.id !== item.id,
          );
          return {
            status: "loaded",
            data: {
              ...prev.data,
              count: remaining.length,
              total_disputed_outstanding: subtractDecimalStrings(
                prev.data.total_disputed_outstanding,
                item.balance,
              ),
              items: remaining,
            },
          };
        });
        setClearingId(null);
        setClearanceNote("");
        setActionSuccess("disputed.clear.success");
      } catch (error) {
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
        setActionError(clearErrorKey(error));
      } finally {
        setIsSubmittingClear(false);
      }
    },
    [clearanceNote, refreshSession],
  );

  function displayDate(value: string | null): string {
    if (!value) {
      return t("disputed.unknown");
    }
    const iso = parseIsoDateForDisplay(value);
    if (iso) {
      return formatDate(iso, locale);
    }
    const dt = parseDateTimeForDisplay(value);
    if (dt) {
      return formatDate(dt, locale);
    }
    return value;
  }

  return (
    <CustomerPageFrame
      title="navigation.disputedInvoices"
      authRequiredMessage="disputed.authRequired"
    >
      <div className="workspace-page">
        <p className="workspace-subtle">
          {t(isCollector ? "disputed.scope.collector" : "disputed.scope.manager")}
        </p>

        {actionSuccess && (
          <div className="workspace-notice-success" role="status">
            {t(actionSuccess)}
          </div>
        )}

        {actionError && (
          <div className="workspace-notice-error" role="alert">
            {t(actionError)}
          </div>
        )}

        {state.status === "loading" && (
          <section className="workspace-panel" role="status" aria-live="polite">
            <p>{t("disputed.loading")}</p>
          </section>
        )}

        {state.status === "error" && (
          <section className="workspace-panel">
            <p className="workspace-notice-error" role="alert">
              {t(state.messageKey)}
            </p>
            <button type="button" onClick={handleRefresh}>
              {t("customers.retry")}
            </button>
          </section>
        )}

        {state.status === "loaded" && (
          <>
            <section
              className="workspace-summary-strip"
              aria-label={t("disputed.table.label")}
            >
              <article className="workspace-stat-card">
                <p className="workspace-stat-label">
                  {t("disputed.summary.count")}
                </p>
                <p className="workspace-stat-value">
                  {formatNumber(state.data.count, locale)}
                </p>
              </article>
              <article className="workspace-stat-card">
                <p className="workspace-stat-label">
                  {t("disputed.summary.outstanding")}
                </p>
                <p className="workspace-stat-value">
                  {formatMoney(state.data.total_disputed_outstanding, locale)}
                </p>
              </article>
              <article className="workspace-stat-card">
                <p className="workspace-stat-label">
                  {t("disputed.summary.reportDate")}
                </p>
                <p className="workspace-stat-value">
                  {displayDate(state.data.report_date)}
                </p>
              </article>
            </section>

            <section className="workspace-panel">
              <form className="workspace-toolbar" onSubmit={handleApplyDate}>
                <label>
                  <span>{t("disputed.filter.search")}</span>
                  <input
                    type="search"
                    value={search}
                    onChange={(event) => {
                      setSearch(event.target.value);
                      setPage(1);
                    }}
                  />
                </label>
                <label>
                  <span>{t("disputed.filter.reportDate")}</span>
                  <input
                    type="date"
                    value={reportDateInput}
                    onChange={(event) => setReportDateInput(event.target.value)}
                  />
                </label>
                <button type="submit">{t("disputed.filter.apply")}</button>
                <button
                  type="button"
                  className="workspace-btn-secondary"
                  onClick={handleRefresh}
                >
                  {t("disputed.filter.refresh")}
                </button>
              </form>
            </section>

            <section className="workspace-panel">
              {state.data.items.length === 0 ? (
                <p className="workspace-notice">{t("disputed.empty")}</p>
              ) : filteredItems.length === 0 ? (
                <p className="workspace-notice">{t("disputed.noMatches")}</p>
              ) : (
                <>
                  <div className="workspace-table-scroll">
                    <table
                      className="workspace-table disputed-invoices-table"
                      aria-label={t("disputed.table.label")}
                    >
                      <thead>
                        <tr>
                          <th scope="col">{t("disputed.column.invoice")}</th>
                          <th scope="col">{t("disputed.column.customer")}</th>
                          <th scope="col">
                            {t("disputed.column.balanceAmount")}
                          </th>
                          <th scope="col">{t("disputed.column.reason")}</th>
                          <th scope="col">{t("disputed.column.disputedBy")}</th>
                          {canClearDispute && (
                            <th scope="col">{t("disputed.column.actions")}</th>
                          )}
                        </tr>
                      </thead>
                      <tbody>
                        {pagedItems.map((item) => {
                          const isRowClearing = clearingId === item.id;
                          return (
                            <tr key={item.id}>
                              <td>
                                <div className="workspace-cell-stack">
                                  <span className="workspace-code" dir="ltr">
                                    {item.invoice_number}
                                  </span>
                                  <span className="workspace-cell-meta">
                                    {displayDate(item.due_date)}
                                    {" · "}
                                    {item.days_overdue !== null &&
                                    item.days_overdue > 0
                                      ? `${formatNumber(item.days_overdue, locale)} ${t("dashboard.days")}`
                                      : t("disputed.notOverdue")}
                                  </span>
                                </div>
                              </td>
                              <td>
                                <Link href={`/customers/${item.customer_id}`}>
                                  {item.customer_name}
                                </Link>
                              </td>
                              <td>
                                <div className="workspace-cell-stack workspace-cell-money">
                                  <strong>
                                    <bdi dir="ltr">
                                      {formatMoney(item.balance, locale)}
                                    </bdi>
                                  </strong>
                                  <span className="workspace-cell-meta">
                                    <bdi dir="ltr">
                                      {formatMoney(item.amount, locale)}
                                    </bdi>
                                  </span>
                                </div>
                              </td>
                              <td className="disputed-reason-cell">
                                {item.dispute_reason ?? t("disputed.unknown")}
                              </td>
                              <td>
                                <div className="workspace-cell-stack">
                                  <span>
                                    {item.disputed_by_name ??
                                      t("disputed.unknown")}
                                  </span>
                                  <span className="workspace-cell-meta">
                                    {displayDate(
                                      item.disputed_at ?? item.due_date,
                                    )}
                                  </span>
                                </div>
                              </td>
                              {canClearDispute && (
                                <td className="disputed-actions-cell">
                                  {isRowClearing ? (
                                    <div className="workspace-inline-form">
                                      <label htmlFor={`clear-note-${item.id}`}>
                                        {t("disputed.clear.noteLabel")}
                                      </label>
                                      <input
                                        id={`clear-note-${item.id}`}
                                        type="text"
                                        maxLength={1000}
                                        placeholder={t(
                                          "disputed.clear.notePlaceholder",
                                        )}
                                        value={clearanceNote}
                                        onChange={(event) =>
                                          setClearanceNote(event.target.value)
                                        }
                                      />
                                      <div className="workspace-actions">
                                        <button
                                          type="button"
                                          className="workspace-btn-small"
                                          disabled={isSubmittingClear}
                                          onClick={() =>
                                            void handleConfirmClear(item)
                                          }
                                        >
                                          {t(
                                            isSubmittingClear
                                              ? "disputed.clear.submitting"
                                              : "disputed.clear.confirm",
                                          )}
                                        </button>
                                        <button
                                          type="button"
                                          className="workspace-btn-secondary workspace-btn-small"
                                          disabled={isSubmittingClear}
                                          onClick={() => {
                                            setClearingId(null);
                                            setClearanceNote("");
                                          }}
                                        >
                                          {t("disputed.clear.cancel")}
                                        </button>
                                      </div>
                                    </div>
                                  ) : (
                                    <button
                                      type="button"
                                      className="workspace-btn-small"
                                      onClick={() => {
                                        setActionError(null);
                                        setActionSuccess(null);
                                        setClearingId(item.id);
                                        setClearanceNote("");
                                      }}
                                    >
                                      {t("disputed.clear.action")}
                                    </button>
                                  )}
                                </td>
                              )}
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                  <PaginationControls
                    totalItems={filteredItems.length}
                    currentPage={safePage}
                    pageSize={PAGE_SIZE}
                    onPageChange={setPage}
                  />
                </>
              )}
            </section>
          </>
        )}
      </div>
    </CustomerPageFrame>
  );
}
