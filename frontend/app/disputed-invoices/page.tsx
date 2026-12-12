"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";

import { useAuth } from "../components/auth-provider";
import { PaginationControls } from "../components/pagination";
import { StatusBadge, type BadgeTone } from "../components/ui/badge";
import { ChevronInlineIcon } from "../components/ui/icons";
import { InfoTip } from "../components/ui/info-tip";
import {
  formatAccountCount,
  formatDaysValue,
  formatInvoiceCount,
} from "../components/ui/plurals";
import { formatMoneyCompact } from "../dashboard/formatters";
import type { TranslationKey } from "../i18n/dictionaries";
import { formatCurrency, formatDate, formatNumber } from "../i18n/formatters";
import { useLocale } from "../i18n/locale-provider";
import { CustomerPageFrame } from "../customers/customer-page-frame";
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

type DueStatusFilter = "all" | "overdue" | "current";
type SortOption = "oldest_due" | "highest_balance" | "newest_dispute";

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
      typeof value.invoice_date === "string"
        ? value.invoice_date
        : value.due_date,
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
      typeof value.disputed_by_name === "string"
        ? value.disputed_by_name
        : null,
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

function toCents(value: string): bigint {
  const match = /^(-?)(\d+)(?:\.(\d{1,2})\d*)?$/.exec(value.trim());
  if (!match) {
    return BigInt(0);
  }
  const sign = match[1] === "-" ? BigInt(-1) : BigInt(1);
  const whole = BigInt(match[2]);
  const frac = BigInt((match[3] ?? "").padEnd(2, "0"));
  return sign * (whole * BigInt(100) + frac);
}

function formatCents(cents: bigint): string {
  const negative = cents < BigInt(0);
  const abs = negative ? -cents : cents;
  const whole = abs / BigInt(100);
  const frac = abs % BigInt(100);
  return `${negative ? "-" : ""}${whole.toString()}.${frac.toString().padStart(2, "0")}`;
}

function sumDecimalStrings(values: readonly string[]): string {
  let total = BigInt(0);
  for (const value of values) {
    total += toCents(value);
  }
  return formatCents(total);
}

function hasPositiveDecimal(value: string | null | undefined): boolean {
  return Boolean(value && toCents(value) > BigInt(0));
}

function isOverdueItem(item: DisputedInvoiceItem): boolean {
  return item.days_overdue !== null && item.days_overdue > 0;
}

function overdueTone(daysOverdue: number | null): BadgeTone {
  if (daysOverdue === null || daysOverdue <= 0) {
    return "neutral";
  }
  if (daysOverdue > 90) {
    return "critical";
  }
  if (daysOverdue > 30) {
    return "high";
  }
  return "disputed";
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
  const [statusFilter, setStatusFilter] = useState<DueStatusFilter>("all");
  const [collectorFilter, setCollectorFilter] = useState("all");
  const [sortBy, setSortBy] = useState<SortOption>("oldest_due");
  const [page, setPage] = useState(1);
  const [reloadTick, setReloadTick] = useState(0);

  const [clearingId, setClearingId] = useState<string | null>(null);
  const [clearanceNote, setClearanceNote] = useState("");
  const [isSubmittingClear, setIsSubmittingClear] = useState(false);
  const [actionError, setActionError] = useState<TranslationKey | null>(null);
  const [actionSuccess, setActionSuccess] = useState<TranslationKey | null>(
    null,
  );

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

  const collectors = useMemo(() => {
    if (state.status !== "loaded") {
      return [];
    }
    const map = new Map<string, string>();
    for (const item of state.data.items) {
      if (item.assigned_collector && item.assigned_collector_name) {
        map.set(item.assigned_collector, item.assigned_collector_name);
      }
    }
    return Array.from(map.entries()).sort((a, b) => a[1].localeCompare(b[1]));
  }, [state]);

  const summary = useMemo(() => {
    if (state.status !== "loaded") {
      return {
        affectedCustomers: 0,
        overdueCount: 0,
        overdueBalance: "0.00",
        currentCount: 0,
        currentBalance: "0.00",
      };
    }
    const customerIds = new Set<string>();
    const overdueBalances: string[] = [];
    const currentBalances: string[] = [];
    for (const item of state.data.items) {
      customerIds.add(item.customer_id);
      if (isOverdueItem(item)) {
        overdueBalances.push(item.balance);
      } else {
        currentBalances.push(item.balance);
      }
    }
    return {
      affectedCustomers: customerIds.size,
      overdueCount: overdueBalances.length,
      overdueBalance: sumDecimalStrings(overdueBalances),
      currentCount: currentBalances.length,
      currentBalance: sumDecimalStrings(currentBalances),
    };
  }, [state]);

  const filteredItems = useMemo(() => {
    if (state.status !== "loaded") {
      return [];
    }
    const query = search.trim().toLocaleLowerCase();
    const matched = state.data.items.filter((item) => {
      if (statusFilter === "overdue" && !isOverdueItem(item)) {
        return false;
      }
      if (statusFilter === "current" && isOverdueItem(item)) {
        return false;
      }
      if (
        collectorFilter !== "all" &&
        item.assigned_collector !== collectorFilter
      ) {
        return false;
      }
      if (!query) {
        return true;
      }
      const reason = item.dispute_reason?.toLocaleLowerCase() ?? "";
      const disputedBy = item.disputed_by_name?.toLocaleLowerCase() ?? "";
      const assignedCollector =
        item.assigned_collector_name?.toLocaleLowerCase() ?? "";
      return (
        item.invoice_number.toLocaleLowerCase().includes(query) ||
        item.customer_name.toLocaleLowerCase().includes(query) ||
        reason.includes(query) ||
        disputedBy.includes(query) ||
        assignedCollector.includes(query)
      );
    });

    if (sortBy === "oldest_due") {
      return matched;
    }

    const sorted = [...matched];
    if (sortBy === "highest_balance") {
      sorted.sort((a, b) => {
        const diff = toCents(b.balance) - toCents(a.balance);
        if (diff !== BigInt(0)) {
          return diff > BigInt(0) ? 1 : -1;
        }
        return a.due_date.localeCompare(b.due_date);
      });
    } else if (sortBy === "newest_dispute") {
      sorted.sort((a, b) => {
        const aTime = a.disputed_at ?? "";
        const bTime = b.disputed_at ?? "";
        if (aTime !== bTime) {
          return bTime.localeCompare(aTime);
        }
        return a.due_date.localeCompare(b.due_date);
      });
    }
    return sorted;
  }, [collectorFilter, search, sortBy, state, statusFilter]);

  const filteredBalance = useMemo(
    () => sumDecimalStrings(filteredItems.map((item) => item.balance)),
    [filteredItems],
  );

  const hasActiveFilters =
    search.trim() !== "" ||
    statusFilter !== "all" ||
    collectorFilter !== "all" ||
    sortBy !== "oldest_due";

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

  const handleClearFilters = useCallback(() => {
    setSearch("");
    setStatusFilter("all");
    setCollectorFilter("all");
    setSortBy("oldest_due");
    setPage(1);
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

  const currencyCode = t("dashboard.currency");

  return (
    <CustomerPageFrame
      title="navigation.disputedInvoices"
      subtitle="pageSubtitle.disputed"
      authRequiredMessage="disputed.authRequired"
    >
      <div className="disputed-workspace">
        <div
          className="disputed-scope-bar"
          data-scope={isCollector ? "collector" : "manager"}
        >
          <p className="disputed-scope-text">
            {t(
              isCollector ? "disputed.scope.collector" : "disputed.scope.manager",
            )}
          </p>
          {state.status === "loaded" && (
            <span className="disputed-asof-chip">
              {t("disputed.scope.asOf").replace(
                "{date}",
                displayDate(state.data.report_date),
              )}
            </span>
          )}
        </div>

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
          <section className="le-card" role="status" aria-live="polite">
            <div className="le-card-body">
              <p className="workspace-subtle">{t("disputed.loading")}</p>
            </div>
          </section>
        )}

        {state.status === "error" && (
          <section className="le-card">
            <div className="le-card-body">
              <p className="workspace-notice-error" role="alert">
                {t(state.messageKey)}
              </p>
              <div>
                <button type="button" onClick={handleRefresh}>
                  {t("customers.retry")}
                </button>
              </div>
            </div>
          </section>
        )}

        {state.status === "loaded" && (
          <>
            <section
              className="le-kpi-grid-4"
              aria-label={t("disputed.table.label")}
            >
              <article className="le-kpi-card" data-accent="amber">
                <div className="customer-kpi-head">
                  <h2 className="le-kpi-label">{t("disputed.summary.count")}</h2>
                  <InfoTip
                    label={t("disputed.kpi.countInfoLabel")}
                    content={t("disputed.kpi.countInfoText")}
                  />
                </div>
                <p className="le-kpi-value">
                  <bdi dir="ltr">{formatNumber(state.data.count, locale)}</bdi>
                </p>
                <p className="le-kpi-sub">
                  {formatAccountCount(summary.affectedCustomers, locale)}
                </p>
              </article>

              <article className="le-kpi-card" data-accent="orange">
                <div className="customer-kpi-head">
                  <h2 className="le-kpi-label">
                    {t("disputed.summary.outstanding")}
                  </h2>
                  <InfoTip
                    label={t("disputed.kpi.outstandingInfoLabel")}
                    content={t("disputed.kpi.outstandingInfoText")}
                  />
                </div>
                <p
                  className="le-kpi-value"
                  title={formatMoney(
                    state.data.total_disputed_outstanding,
                    locale,
                  )}
                >
                  <bdi dir={locale === "ar" ? "rtl" : "ltr"}>
                    {formatMoneyCompact(
                      state.data.total_disputed_outstanding,
                      currencyCode,
                    )}
                  </bdi>
                </p>
                <p className="le-kpi-sub">
                  <bdi dir="ltr">
                    {hasActiveFilters
                      ? t("disputed.kpi.filteredSub").replace(
                          "{amount}",
                          formatMoney(filteredBalance, locale),
                        )
                      : formatMoney(
                          state.data.total_disputed_outstanding,
                          locale,
                        )}
                  </bdi>
                </p>
              </article>

              <article className="le-kpi-card" data-accent="purple">
                <div className="customer-kpi-head">
                  <h2 className="le-kpi-label">
                    {t("disputed.kpi.overdueTitle")}
                  </h2>
                  <InfoTip
                    label={t("disputed.kpi.overdueInfoLabel")}
                    content={t("disputed.kpi.overdueInfoText")}
                  />
                </div>
                <p
                  className="le-kpi-value"
                  title={formatMoney(summary.overdueBalance, locale)}
                >
                  <bdi dir={locale === "ar" ? "rtl" : "ltr"}>
                    {formatMoneyCompact(summary.overdueBalance, currencyCode)}
                  </bdi>
                </p>
                <button
                  type="button"
                  className="dashboard-kpi-link queue-kpi-action"
                  onClick={() => {
                    setStatusFilter((current) =>
                      current === "overdue" ? "all" : "overdue",
                    );
                    setPage(1);
                  }}
                >
                  <span>
                    {formatInvoiceCount(summary.overdueCount, locale)} ·{" "}
                    {t("disputed.kpi.overdueAction")}
                  </span>
                  <ChevronInlineIcon size={13} rtl={locale === "ar"} />
                </button>
              </article>

              <article className="le-kpi-card" data-accent="cobalt">
                <div className="customer-kpi-head">
                  <h2 className="le-kpi-label">
                    {t("disputed.kpi.currentTitle")}
                  </h2>
                  <InfoTip
                    label={t("disputed.kpi.currentInfoLabel")}
                    content={t("disputed.kpi.currentInfoText")}
                  />
                </div>
                <p
                  className="le-kpi-value"
                  title={formatMoney(summary.currentBalance, locale)}
                >
                  <bdi dir={locale === "ar" ? "rtl" : "ltr"}>
                    {formatMoneyCompact(summary.currentBalance, currencyCode)}
                  </bdi>
                </p>
                <button
                  type="button"
                  className="dashboard-kpi-link queue-kpi-action"
                  onClick={() => {
                    setStatusFilter((current) =>
                      current === "current" ? "all" : "current",
                    );
                    setPage(1);
                  }}
                >
                  <span>
                    {formatInvoiceCount(summary.currentCount, locale)} ·{" "}
                    {t("disputed.kpi.currentAction")}
                  </span>
                  <ChevronInlineIcon size={13} rtl={locale === "ar"} />
                </button>
              </article>
            </section>

            <section className="ds-toolbar-card disputed-toolbar-stack">
              <div
                className="disputed-status-pills"
                role="group"
                aria-label={t("disputed.filter.statusLabel")}
              >
                {(
                  [
                    {
                      id: "all",
                      label: t("disputed.filter.status.all"),
                      count: state.data.items.length,
                    },
                    {
                      id: "overdue",
                      label: t("disputed.filter.status.overdue"),
                      count: summary.overdueCount,
                    },
                    {
                      id: "current",
                      label: t("disputed.filter.status.current"),
                      count: summary.currentCount,
                    },
                  ] as const
                ).map((pill) => (
                  <button
                    key={pill.id}
                    type="button"
                    className="disputed-pill-btn"
                    aria-pressed={statusFilter === pill.id}
                    onClick={() => {
                      setStatusFilter(pill.id);
                      setPage(1);
                    }}
                  >
                    <span>{pill.label}</span>
                    <span className="disputed-pill-count">
                      {formatNumber(pill.count, locale)}
                    </span>
                  </button>
                ))}
              </div>

              <form className="disputed-filter-row" onSubmit={handleApplyDate}>
                <label className="disputed-filter-search">
                  <span>{t("disputed.filter.search")}</span>
                  <input
                    type="search"
                    value={search}
                    placeholder={t("disputed.filter.searchPlaceholder")}
                    onChange={(event) => {
                      setSearch(event.target.value);
                      setPage(1);
                    }}
                  />
                </label>

                {canClearDispute && collectors.length > 0 && (
                  <label>
                    <span>{t("disputed.filter.collector")}</span>
                    <select
                      value={collectorFilter}
                      onChange={(event) => {
                        setCollectorFilter(event.target.value);
                        setPage(1);
                      }}
                    >
                      <option value="all">{t("queue.filter.all")}</option>
                      {collectors.map(([id, name]) => (
                        <option key={id} value={id}>
                          {name}
                        </option>
                      ))}
                    </select>
                  </label>
                )}

                <label>
                  <span>{t("disputed.filter.sort")}</span>
                  <select
                    value={sortBy}
                    onChange={(event) => {
                      setSortBy(event.target.value as SortOption);
                      setPage(1);
                    }}
                  >
                    <option value="oldest_due">
                      {t("disputed.sort.oldestDue")}
                    </option>
                    <option value="highest_balance">
                      {t("disputed.sort.highestBalance")}
                    </option>
                    <option value="newest_dispute">
                      {t("disputed.sort.newestDispute")}
                    </option>
                  </select>
                </label>

                <label>
                  <span>{t("disputed.filter.reportDate")}</span>
                  <input
                    type="date"
                    value={reportDateInput}
                    onChange={(event) => setReportDateInput(event.target.value)}
                  />
                </label>

                <div className="disputed-filter-actions">
                  <button type="submit">{t("disputed.filter.apply")}</button>
                  <button
                    type="button"
                    className="le-btn-secondary"
                    onClick={handleRefresh}
                  >
                    {t("disputed.filter.refresh")}
                  </button>
                  {hasActiveFilters && (
                    <button
                      type="button"
                      className="le-btn-secondary"
                      onClick={handleClearFilters}
                    >
                      {t("queue.filter.clear")}
                    </button>
                  )}
                </div>
              </form>
            </section>

            <section className="le-card">
              <header className="le-card-header">
                <div className="le-card-title-group">
                  <h2 className="le-card-title">
                    {t("disputed.table.headerTitle")}
                  </h2>
                  <span className="disputed-table-meta">
                    {t("disputed.table.headerMeta")
                      .replace(
                        "{count}",
                        formatInvoiceCount(filteredItems.length, locale),
                      )
                      .replace("{amount}", formatMoney(filteredBalance, locale))}
                  </span>
                </div>
              </header>

              {state.data.items.length === 0 ? (
                <div className="le-card-body">
                  <p className="workspace-notice">{t("disputed.empty")}</p>
                </div>
              ) : filteredItems.length === 0 ? (
                <div className="le-card-body">
                  <p className="workspace-notice">{t("disputed.noMatches")}</p>
                  {hasActiveFilters && (
                    <div>
                      <button
                        type="button"
                        className="le-btn-secondary"
                        onClick={handleClearFilters}
                      >
                        {t("queue.filter.clear")}
                      </button>
                    </div>
                  )}
                </div>
              ) : (
                <>
                  <div className="workspace-table-scroll" tabIndex={0}>
                    <table
                      className="le-data-table disputed-invoices-table"
                      aria-label={t("disputed.table.label")}
                    >
                      <thead>
                        <tr>
                          <th scope="col">{t("disputed.column.invoice")}</th>
                          <th scope="col">{t("disputed.column.customer")}</th>
                          <th scope="col">{t("disputed.column.balance")}</th>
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
                          const overdue = isOverdueItem(item);
                          const hasPaid = hasPositiveDecimal(item.paid_amount);
                          return (
                            <tr
                              key={item.id}
                              className={
                                isRowClearing ? "disputed-row-clearing" : undefined
                              }
                            >
                              <td>
                                <div className="workspace-cell-stack">
                                  <div className="disputed-invoice-head">
                                    <span className="workspace-code" dir="ltr">
                                      {item.invoice_number}
                                    </span>
                                    <StatusBadge
                                      tone={overdueTone(item.days_overdue)}
                                    >
                                      {overdue && item.days_overdue !== null
                                        ? formatDaysValue(
                                            String(item.days_overdue),
                                            locale,
                                          )
                                        : t("disputed.notOverdue")}
                                    </StatusBadge>
                                  </div>
                                  <span className="workspace-cell-meta">
                                    {t("disputed.cell.duePrefix")}{" "}
                                    {displayDate(item.due_date)}
                                    {item.invoice_date !== item.due_date && (
                                      <>
                                        {" · "}
                                        {t("disputed.cell.issuedPrefix")}{" "}
                                        {displayDate(item.invoice_date)}
                                      </>
                                    )}
                                  </span>
                                </div>
                              </td>
                              <td>
                                <div className="workspace-cell-stack">
                                  <Link
                                    href={`/customers/${item.customer_id}`}
                                    className="disputed-customer-link"
                                  >
                                    {item.customer_name}
                                  </Link>
                                  {canClearDispute &&
                                    item.assigned_collector_name && (
                                      <span className="disputed-customer-sub">
                                        {t("disputed.cell.collectorPrefix")}{" "}
                                        {item.assigned_collector_name}
                                      </span>
                                    )}
                                </div>
                              </td>
                              <td>
                                <div className="workspace-cell-stack workspace-cell-money">
                                  <strong>
                                    <bdi dir="ltr">
                                      {formatMoney(item.balance, locale)}
                                    </bdi>
                                  </strong>
                                  <span className="workspace-cell-meta">
                                    {hasPaid
                                      ? t("disputed.cell.partialPaid")
                                          .replace(
                                            "{paid}",
                                            formatMoney(
                                              item.paid_amount,
                                              locale,
                                            ),
                                          )
                                          .replace(
                                            "{total}",
                                            formatMoney(item.amount, locale),
                                          )
                                      : t("disputed.cell.unpaid")}
                                  </span>
                                </div>
                              </td>
                              <td>
                                <div className="disputed-reason-text">
                                  {item.dispute_reason ?? t("disputed.unknown")}
                                </div>
                              </td>
                              <td>
                                <div className="workspace-cell-stack">
                                  <span>
                                    {item.disputed_by_name ??
                                      t("disputed.unknown")}
                                  </span>
                                  <span className="workspace-cell-meta">
                                    {item.disputed_at
                                      ? displayDate(item.disputed_at)
                                      : t("disputed.unknown")}
                                  </span>
                                </div>
                              </td>
                              {canClearDispute && (
                                <td className="disputed-actions-cell">
                                  {isRowClearing ? (
                                    <div className="disputed-inline-clear">
                                      <p className="disputed-inline-clear-hint">
                                        {t("disputed.clear.banner")
                                          .replace(
                                            "{invoice}",
                                            item.invoice_number,
                                          )
                                          .replace(
                                            "{amount}",
                                            formatMoney(item.balance, locale),
                                          )}
                                      </p>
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
                                          className="le-btn-secondary le-btn-sm"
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
                                      className="disputed-clear-trigger"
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
                  <div className="le-table-footer">
                    <PaginationControls
                      totalItems={filteredItems.length}
                      currentPage={safePage}
                      pageSize={PAGE_SIZE}
                      onPageChange={setPage}
                    />
                  </div>
                </>
              )}
            </section>
          </>
        )}
      </div>
    </CustomerPageFrame>
  );
}
