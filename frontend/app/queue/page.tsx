"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { useAuth } from "../components/auth-provider";
import {
  customerErrorCode,
  customerErrorKey,
  requestCustomerJson,
} from "../customers/customer-api";
import { CustomerPageFrame } from "../customers/customer-page-frame";
import { parseCustomerList, type LoadState } from "../customers/customer-data";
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

type Filters = {
  assignedToMe: boolean;
  risk: QueueRiskLevel | "all";
  tier: QueueItem["tier"] | "all";
  action: QueueSuggestedAction | "all";
  search: string;
};

const emptyFilters: Filters = {
  assignedToMe: false,
  risk: "all",
  tier: "all",
  action: "all",
  search: "",
};

// null means the assignment data is not available: the toggle is then shown disabled.
type AssignedIds = ReadonlySet<string> | null;

function matchesFilters(
  item: QueueItem,
  filters: Filters,
  assignedIds: AssignedIds,
): boolean {
  const search = filters.search.trim().toLocaleLowerCase();
  return (
    (!filters.assignedToMe ||
      (assignedIds !== null && assignedIds.has(item.customer_id))) &&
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
  const [retryCount, setRetryCount] = useState(0);
  const [filters, setFilters] = useState<Filters>(emptyFilters);
  const [assignedIds, setAssignedIds] = useState<AssignedIds>(null);
  const userId = user?.id ?? null;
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

    void loadQueue();
    return () => controller.abort();
  }, [authStatus, refreshSession, retryCount]);

  // Collectors already receive only their assigned customers from the backend, so
  // the toggle is for managers, who receive every customer in their tenant. The
  // assignment comes from the existing customer list and the signed-in user's id
  // (from the verified session), never from a value typed or supplied by the client.
  useEffect(() => {
    if (authStatus !== "authenticated" || !userId || isCollector) {
      return;
    }

    const controller = new AbortController();

    async function loadAssignments() {
      try {
        const data = await requestCustomerJson("/bff/customers", {
          method: "GET",
          signal: controller.signal,
        });
        const customers = parseCustomerList(data);
        setAssignedIds(
          customers
            ? new Set(
                customers
                  .filter((customer) => customer.assigned_collector === userId)
                  .map((customer) => customer.id),
              )
            : null,
        );
      } catch {
        if (!controller.signal.aborted) {
          setAssignedIds(null);
        }
      }
    }

    void loadAssignments();
    return () => controller.abort();
  }, [authStatus, userId, isCollector, retryCount]);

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
    () => ranked.filter(({ item }) => matchesFilters(item, filters, assignedIds)),
    [ranked, filters, assignedIds],
  );
  const filtersActive =
    filters.assignedToMe ||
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
                  onChange={(event) =>
                    setFilters({
                      ...filters,
                      risk: event.target.value as Filters["risk"],
                    })
                  }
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
                  onChange={(event) =>
                    setFilters({
                      ...filters,
                      tier: event.target.value as Filters["tier"],
                    })
                  }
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
                  onChange={(event) =>
                    setFilters({
                      ...filters,
                      action: event.target.value as Filters["action"],
                    })
                  }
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
                  onChange={(event) =>
                    setFilters({ ...filters, search: event.target.value })
                  }
                />
              </label>
              {!isCollector && (
                <label className="queue-filter-check">
                  <input
                    type="checkbox"
                    checked={filters.assignedToMe}
                    disabled={assignedIds === null}
                    onChange={(event) =>
                      setFilters({
                        ...filters,
                        assignedToMe: event.target.checked,
                      })
                    }
                  />
                  <span>
                    {t("queue.filter.assignedToMe")}
                    {assignedIds === null &&
                      ` (${t("queue.filter.assignedUnavailable")})`}
                  </span>
                </label>
              )}
              {filtersActive && (
                <button
                  type="button"
                  className="queue-button"
                  onClick={() => setFilters(emptyFilters)}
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
              <table className="queue-table">
                <caption className="queue-visually-hidden">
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
                    <th scope="col">{t("queue.column.action")}</th>
                    <th scope="col">
                      <span className="queue-visually-hidden">
                        {t("queue.open")}
                      </span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {visible.map(({ item, rank }) => (
                    <tr key={item.customer_id}>
                      <td data-label={t("queue.column.rank")}>
                        {formatNumber(rank, locale)}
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
                        {formatMoneyCompact(item.overdue_exposure, "EGP")}
                      </td>
                      <td data-label={t("queue.column.oldest")}>
                        {formatNumber(item.max_days_overdue, locale)}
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
                        {formatNumber(item.priority, locale)}
                      </td>
                      <td data-label={t("queue.column.action")}>
                        <span>{t(actionKeys[item.suggested_action])}</span>
                        {item.requires_manager_review && (
                          <span className="queue-tag queue-tag-review">
                            {t("queue.managerReview")}
                          </span>
                        )}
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
            <p className="queue-unavailable">{t("queue.disputed.unavailable")}</p>
          </section>
        </div>
      </div>
    </CustomerPageFrame>
  );
}
