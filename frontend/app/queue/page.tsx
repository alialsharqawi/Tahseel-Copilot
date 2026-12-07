"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { useAuth } from "../components/auth-provider";
import { PaginationControls } from "../components/pagination";
import {
  customerErrorCode,
  customerErrorKey,
  requestCustomerJson,
} from "../customers/customer-api";
import { CustomerPageFrame } from "../customers/customer-page-frame";
import type { LoadState } from "../customers/customer-data";
import { formatMoneyCompact } from "../dashboard/formatters";
import type { TranslationKey } from "../i18n/dictionaries";
import { formatDate, formatNumber } from "../i18n/formatters";
import { useLocale } from "../i18n/locale-provider";
import {
  parseCollectionQueue,
  queueRiskLevels,
  queueSuggestedActions,
  type CollectionQueue,
  type QueueItem,
  type QueueRiskLevel,
  type QueueSuggestedAction,
  type QueueUrgencyReason,
} from "./queue-data";

const riskLevelKeys: Record<QueueRiskLevel, TranslationKey> = {
  LOW: "customers.riskLevel.low",
  MEDIUM: "customers.riskLevel.medium",
  HIGH: "customers.riskLevel.high",
  CRITICAL: "customers.riskLevel.critical",
};

const actionKeys: Record<QueueSuggestedAction, TranslationKey> = {
  CALL: "queue.action.CALL",
  WHATSAPP: "queue.action.WHATSAPP",
  EMAIL: "queue.action.EMAIL",
  WAIT: "queue.action.WAIT",
  ESCALATE_TO_MANAGER: "queue.action.ESCALATE_TO_MANAGER",
  TALK_TO_SALES_REP: "queue.action.TALK_TO_SALES_REP",
};

const urgencyReasonKeys: Record<QueueUrgencyReason, TranslationKey> = {
  broken_promise_recent: "queue.urgency.reason.brokenPromiseRecent",
  escalation_trigger_crossed: "queue.urgency.reason.escalationTriggerCrossed",
  promise_due_soon: "queue.urgency.reason.promiseDueSoon",
  follow_up_overdue: "queue.urgency.reason.followUpOverdue",
  default: "queue.urgency.reason.default",
};

type Filters = {
  risk: QueueRiskLevel | "all";
  tier: QueueItem["tier"] | "all";
  action: QueueSuggestedAction | "all";
  search: string;
};

const emptyFilters: Filters = {
  risk: "all",
  tier: "all",
  action: "all",
  search: "",
};

const PAGE_SIZE = 20;

function matchesFilters(
  item: QueueItem,
  filters: Filters,
): boolean {
  const search = filters.search.trim().toLocaleLowerCase();
  return (
    (filters.risk === "all" || item.risk_level === filters.risk) &&
    (filters.tier === "all" || item.tier === filters.tier) &&
    (filters.action === "all" || item.suggested_action === filters.action) &&
    (search === "" || item.customer_name.toLocaleLowerCase().includes(search))
  );
}

export default function CollectionQueuePage() {
  const { status: authStatus, user, refreshSession } = useAuth();
  const { t, locale } = useLocale();
  const [queue, setQueue] = useState<LoadState<CollectionQueue>>({
    status: "loading",
  });
  const [disputedCount, setDisputedCount] = useState<number | null>(null);
  const [disputedLoaded, setDisputedLoaded] = useState(false);
  const [retryCount, setRetryCount] = useState(0);
  const [filters, setFilters] = useState<Filters>(emptyFilters);
  const [page, setPage] = useState(1);
  const isCollector = user?.role === "collector";

  useEffect(() => {
    if (authStatus !== "authenticated") {
      return;
    }

    const controller = new AbortController();

    async function loadQueue() {
      try {
        const data = await requestCustomerJson("/bff/collection/queue", {
          method: "GET",
          signal: controller.signal,
        });
        const parsed = parseCollectionQueue(data);
        if (!parsed) {
          setQueue({ status: "error", code: null });
          return;
        }
        setQueue({ status: "loaded", data: parsed });
      } catch (error) {
        if (controller.signal.aborted) {
          return;
        }
        const code = customerErrorCode(error);
        if (code === 401) {
          await refreshSession();
          if (controller.signal.aborted) {
            return;
          }
        }
        setQueue({ status: "error", code });
      }
    }

    async function loadDisputedSummary() {
      try {
        const data = await requestCustomerJson("/bff/invoices/disputed", {
          method: "GET",
          signal: controller.signal,
        });
        if (controller.signal.aborted) {
          return;
        }
        if (
          typeof data === "object" &&
          data !== null &&
          !Array.isArray(data) &&
          typeof (data as Record<string, unknown>).count === "number" &&
          Number.isInteger((data as Record<string, unknown>).count)
        ) {
          setDisputedCount((data as Record<string, number>).count);
        } else {
          setDisputedCount(null);
        }
      } catch {
        if (!controller.signal.aborted) {
          setDisputedCount(null);
        }
      } finally {
        if (!controller.signal.aborted) {
          setDisputedLoaded(true);
        }
      }
    }

    void Promise.all([loadQueue(), loadDisputedSummary()]);
    return () => controller.abort();
  }, [authStatus, refreshSession, retryCount]);

  const retry = useCallback(() => {
    setQueue({ status: "loading" });
    setRetryCount((count) => count + 1);
  }, []);

  const ranked = useMemo(
    () =>
      queue.status === "loaded"
        ? queue.data.items.map((item, index) => ({ item, rank: index + 1 }))
        : [],
    [queue],
  );
  const visible = useMemo(
    () => ranked.filter(({ item }) => matchesFilters(item, filters)),
    [ranked, filters],
  );
  const totalPages = Math.max(1, Math.ceil(visible.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const pagedVisible = useMemo(
    () => visible.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE),
    [safePage, visible],
  );
  const filtersActive =
    filters.risk !== "all" ||
    filters.tier !== "all" ||
    filters.action !== "all" ||
    filters.search.trim() !== "";

  function reportDateLabel(value: string): string {
    return formatDate(new Date(`${value}T00:00:00.000Z`), locale);
  }

  return (
    <CustomerPageFrame
      title="navigation.collectionQueue"
      authRequiredMessage="queue.authRequired"
    >
      <div className="queue-page">
        {queue.status === "loading" && (
          <section className="customer-state" role="status" aria-live="polite">
            {t("queue.loading")}
          </section>
        )}
        {queue.status === "error" && (
          <section className="customer-state">
            <p role="alert">{t(customerErrorKey(queue.code))}</p>
            <button type="button" className="queue-button" onClick={retry}>
              {t("customers.retry")}
            </button>
          </section>
        )}
        {queue.status === "loaded" && queue.data.items.length === 0 && (
          <p className="customer-empty" role="status">
            {t("queue.empty")}
          </p>
        )}
        {queue.status === "loaded" && queue.data.items.length > 0 && (
          <>
            <form
              className="queue-filters"
              role="search"
              aria-label={t("queue.filters.label")}
              onSubmit={(event) => event.preventDefault()}
            >
              <label>
                <span>{t("queue.filter.risk")}</span>
                <select
                  value={filters.risk}
                  onChange={(event) => {
                    setFilters({
                      ...filters,
                      risk: event.target.value as Filters["risk"],
                    });
                    setPage(1);
                  }}
                >
                  <option value="all">{t("queue.filter.all")}</option>
                  {queueRiskLevels.map((level) => (
                    <option key={level} value={level}>
                      {t(riskLevelKeys[level])}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                <span>{t("queue.filter.tier")}</span>
                <select
                  value={filters.tier}
                  onChange={(event) => {
                    setFilters({
                      ...filters,
                      tier: event.target.value as Filters["tier"],
                    });
                    setPage(1);
                  }}
                >
                  <option value="all">{t("queue.filter.all")}</option>
                  <option value="strategic">
                    {t("customers.tier.strategic")}
                  </option>
                  <option value="regular">{t("customers.tier.regular")}</option>
                </select>
              </label>
              <label>
                <span>{t("queue.filter.action")}</span>
                <select
                  value={filters.action}
                  onChange={(event) => {
                    setFilters({
                      ...filters,
                      action: event.target.value as Filters["action"],
                    });
                    setPage(1);
                  }}
                >
                  <option value="all">{t("queue.filter.all")}</option>
                  {queueSuggestedActions.map((action) => (
                    <option key={action} value={action}>
                      {t(actionKeys[action])}
                    </option>
                  ))}
                </select>
              </label>
              <label className="queue-filter-search">
                <span>{t("queue.filter.search")}</span>
                <input
                  type="search"
                  value={filters.search}
                  onChange={(event) => {
                    setFilters({ ...filters, search: event.target.value });
                    setPage(1);
                  }}
                />
              </label>
              {filtersActive && (
                <button
                  type="button"
                  className="queue-button"
                  onClick={() => {
                    setFilters(emptyFilters);
                    setPage(1);
                  }}
                >
                  {t("queue.filter.clear")}
                </button>
              )}
            </form>

            {isCollector && (
              <p className="queue-scope">{t("queue.scope.collector")}</p>
            )}

            <p className="queue-summary" role="status" aria-live="polite">
              <span>
                {t("queue.results")}: {formatNumber(visible.length, locale)} /{" "}
                {formatNumber(ranked.length, locale)}
              </span>
              <span>
                {t("queue.reportDate")}:{" "}
                {reportDateLabel(queue.data.report_date)}
              </span>
            </p>

            {visible.length === 0 ? (
              <p className="customer-empty" role="status">
                {t("queue.noMatches")}
              </p>
            ) : (
              <>
                <div
                  className="table-scroll-container"
                  role="region"
                  aria-label={t("queue.table.label")}
                  tabIndex={0}
                >
                  <table className="queue-table">
                    <caption className="sr-only">
                      {t("queue.table.label")}
                    </caption>
                    <thead>
                      <tr>
                        <th scope="col">{t("queue.column.rank")}</th>
                        <th scope="col">{t("queue.column.customer")}</th>
                        <th scope="col">{t("queue.column.overdue")}</th>
                        <th scope="col">{t("queue.column.oldest")}</th>
                        <th scope="col">{t("queue.column.risk")}</th>
                        <th scope="col">{t("queue.column.priority")}</th>
                        <th scope="col">{t("queue.column.urgency")}</th>
                        <th scope="col">{t("queue.column.action")}</th>
                        <th scope="col">
                          <span className="sr-only">{t("queue.open")}</span>
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {pagedVisible.map(({ item, rank }) => (
                        <tr key={item.customer_id}>
                          <td data-label={t("queue.column.rank")}>
                            <bdi dir="ltr">{formatNumber(rank, locale)}</bdi>
                          </td>
                          <th scope="row" className="queue-customer">
                            <strong>{item.customer_name}</strong>
                            {item.tier === "strategic" && (
                              <span className="queue-tag queue-tag-strategic">
                                {t("customers.tier.strategic")}
                              </span>
                            )}
                          </th>
                          <td
                            data-label={t("queue.column.overdue")}
                            className="queue-money"
                          >
                            <bdi dir={locale === "ar" ? "rtl" : "ltr"}>
                              {formatMoneyCompact(
                                item.overdue_exposure,
                                t("dashboard.currency"),
                              )}
                            </bdi>
                          </td>
                          <td data-label={t("queue.column.oldest")}>
                            <bdi dir="ltr">
                              {formatNumber(item.max_days_overdue, locale)}
                            </bdi>
                          </td>
                          <td data-label={t("queue.column.risk")}>
                            <span
                              className="queue-risk"
                              data-level={item.risk_level}
                            >
                              {t(riskLevelKeys[item.risk_level])} ·{" "}
                              {formatNumber(item.risk_score, locale)}
                            </span>
                          </td>
                          <td
                            data-label={t("queue.column.priority")}
                            className="queue-priority"
                          >
                            <bdi dir="ltr">
                              {formatNumber(item.priority, locale)}
                            </bdi>
                          </td>
                          <td
                            data-label={t("queue.column.urgency")}
                            className="queue-urgency"
                          >
                            <div className="queue-cell-content">
                              <bdi
                                className="queue-urgency-multiplier"
                                dir="ltr"
                              >
                                ×{item.urgency_multiplier}
                              </bdi>
                              <ul className="queue-urgency-reasons">
                                {item.urgency_reasons.map((reason) => (
                                  <li key={reason}>
                                    {t(urgencyReasonKeys[reason])}
                                  </li>
                                ))}
                              </ul>
                            </div>
                          </td>
                          <td data-label={t("queue.column.action")}>
                            <div className="queue-cell-content">
                              <span>{t(actionKeys[item.suggested_action])}</span>
                              {item.requires_manager_review && (
                                <span className="queue-tag queue-tag-review">
                                  {t("queue.managerReview")}
                                </span>
                              )}
                            </div>
                          </td>
                          <td className="queue-open-cell">
                            <Link
                              className="queue-button"
                              href={`/customers/${encodeURIComponent(item.customer_id)}`}
                              aria-label={`${t("queue.open")}: ${item.customer_name}`}
                            >
                              {t("queue.open")}
                            </Link>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <PaginationControls
                  totalItems={visible.length}
                  currentPage={safePage}
                  pageSize={PAGE_SIZE}
                  onPageChange={setPage}
                />
              </>
            )}
          </>
        )}

        <div className="queue-notes">
          <section aria-labelledby="queue-help-title">
            <h2 id="queue-help-title">{t("queue.help.title")}</h2>
            <p>{t("queue.help.body")}</p>
          </section>
          <section aria-labelledby="queue-disputed-title">
            <h2 id="queue-disputed-title">{t("queue.disputed.title")}</h2>
            <p>{t("queue.disputed.body")}</p>
            {!disputedLoaded ? (
              <p className="customer-subtle" role="status">
                {t("queue.disputed.loading")}
              </p>
            ) : disputedCount !== null ? (
              <p>
                <strong>
                  {t("queue.disputed.count").replace(
                    "{count}",
                    formatNumber(disputedCount, locale),
                  )}
                </strong>
              </p>
            ) : null}
            <p>
              <Link className="queue-button" href="/disputed-invoices">
                {t("queue.disputed.viewAll")}
              </Link>
            </p>
          </section>
        </div>
      </div>
    </CustomerPageFrame>
  );
}
