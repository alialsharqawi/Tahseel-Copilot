"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { useAuth } from "../components/auth-provider";
import { PaginationControls } from "../components/pagination";
import { StatusBadge, type BadgeTone } from "../components/ui/badge";
import { ChevronInlineIcon } from "../components/ui/icons";
import { InfoTip } from "../components/ui/info-tip";
import { formatAccountCount } from "../components/ui/plurals";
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
import {
  CollectionTasksPanel,
  RecommendationsInboxPanel,
} from "./queue-tabs";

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
  managerReviewOnly: boolean;
  search: string;
};

type QueueWorkspaceTab = "priority" | "recommendations" | "tasks";

const emptyFilters: Filters = {
  risk: "all",
  tier: "all",
  action: "all",
  managerReviewOnly: false,
  search: "",
};

const PAGE_SIZE = 20;

function sumDecimalStrings(values: readonly string[]): string {
  const hundred = BigInt(100);
  let totalCents = BigInt(0);
  for (const raw of values) {
    const match = /^(\d+)(?:\.(\d{1,2})\d*)?$/.exec(raw.trim());
    if (!match) {
      continue;
    }
    const whole = BigInt(match[1]);
    const frac = BigInt((match[2] ?? "").padEnd(2, "0"));
    totalCents += whole * hundred + frac;
  }
  const whole = totalCents / hundred;
  const cents = totalCents % hundred;
  return `${whole.toString()}.${cents.toString().padStart(2, "0")}`;
}

function hasPositiveDecimal(value: string | undefined): boolean {
  if (!value) {
    return false;
  }
  return /[1-9]/.test(value);
}

function urgencyMeta(multiplier: string): {
  labelKey: TranslationKey;
  tone: BadgeTone;
} {
  const numeric = Number.parseFloat(multiplier);
  if (Number.isFinite(numeric) && numeric >= 2) {
    return { labelKey: "queue.urgency.level.urgent", tone: "critical" };
  }
  if (Number.isFinite(numeric) && numeric >= 1.5) {
    return { labelKey: "queue.urgency.level.elevated", tone: "high" };
  }
  return { labelKey: "queue.urgency.level.normal", tone: "neutral" };
}

function matchesFilters(
  item: QueueItem,
  filters: Filters,
): boolean {
  const search = filters.search.trim().toLocaleLowerCase();
  return (
    (filters.risk === "all" || item.risk_level === filters.risk) &&
    (filters.tier === "all" || item.tier === filters.tier) &&
    (filters.action === "all" || item.suggested_action === filters.action) &&
    (!filters.managerReviewOnly || item.requires_manager_review) &&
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
  const [activeTab, setActiveTab] = useState<QueueWorkspaceTab>("priority");
  const [taskRecommendationId, setTaskRecommendationId] = useState<string | null>(
    null,
  );

  useEffect(() => {
    if (typeof window === "undefined") {
      return;
    }
    let active = true;
    const tabParam = new URLSearchParams(window.location.search).get("tab");
    if (
      tabParam === "priority" ||
      tabParam === "recommendations" ||
      tabParam === "tasks"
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
  }, []);
  const isCollector = user?.role === "collector";
  const isManager =
    user?.role === "owner" || user?.role === "finance_manager";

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
    filters.managerReviewOnly ||
    filters.search.trim() !== "";

  const customerNames = useMemo(() => {
    const map = new Map<string, string>();
    if (queue.status === "loaded") {
      for (const item of queue.data.items) {
        map.set(item.customer_id, item.customer_name);
      }
    }
    return map;
  }, [queue]);

  const summaryStats = useMemo(() => {
    const items = visible.map(({ item }) => item);
    return {
      count: items.length,
      totalOverdue: sumDecimalStrings(items.map((item) => item.overdue_exposure)),
      managerReviewCount: items.filter((item) => item.requires_manager_review)
        .length,
    };
  }, [visible]);

  function reportDateLabel(value: string): string {
    return formatDate(new Date(`${value}T00:00:00.000Z`), locale);
  }

  return (
    <CustomerPageFrame
      title="navigation.collectionQueue"
      subtitle="pageSubtitle.queue"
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
            <section
              className="dashboard-metrics queue-kpi-strip"
              aria-label={t("queue.tabs.priority")}
            >
              <article className="dashboard-card kpi kpi-total">
                <div className="dashboard-card-head">
                  <h2>{t("queue.summary.accounts")}</h2>
                </div>
                <p className="dashboard-value">
                  <bdi dir="ltr">{formatNumber(summaryStats.count, locale)}</bdi>
                </p>
                <p className="dashboard-subtitle">
                  {formatAccountCount(ranked.length, locale)}
                </p>
              </article>

              <article className="dashboard-card kpi kpi-overdue">
                <div className="dashboard-card-head">
                  <h2>{t("queue.summary.collectibleOverdue")}</h2>
                  <InfoTip
                    label={t("queue.summary.collectibleInfoLabel")}
                    content={t("queue.summary.collectibleInfoText")}
                  />
                </div>
                <p className="dashboard-value">
                  <bdi
                    className="dashboard-money"
                    dir={locale === "ar" ? "rtl" : "ltr"}
                    title={`${t("dashboard.currency")} ${summaryStats.totalOverdue}`}
                  >
                    {formatMoneyCompact(
                      summaryStats.totalOverdue,
                      t("dashboard.currency"),
                    )}
                  </bdi>
                </p>
                <p className="dashboard-subtitle">
                  {t("queue.reportDate")}:{" "}
                  {reportDateLabel(queue.data.report_date)}
                </p>
              </article>

              <article className="dashboard-card kpi kpi-risk">
                <div className="dashboard-card-head">
                  <h2>{t("queue.summary.managerReview")}</h2>
                  <InfoTip
                    label={t("queue.summary.managerReviewInfoLabel")}
                    content={t("queue.summary.managerReviewInfoText")}
                  />
                </div>
                <p className="dashboard-value">
                  <bdi dir="ltr">
                    {formatNumber(summaryStats.managerReviewCount, locale)}
                  </bdi>
                </p>
                <button
                  type="button"
                  className="dashboard-kpi-link queue-kpi-action"
                  onClick={() => {
                    setActiveTab("priority");
                    setFilters((current) => ({
                      ...current,
                      managerReviewOnly: !current.managerReviewOnly,
                    }));
                    setPage(1);
                  }}
                >
                  <span>{t("queue.summary.managerReviewFilter")}</span>
                  <ChevronInlineIcon size={13} rtl={locale === "ar"} />
                </button>
              </article>

              <article className="dashboard-card kpi kpi-adbt">
                <div className="dashboard-card-head">
                  <h2>{t("queue.summary.disputedPaused")}</h2>
                  <InfoTip
                    label={t("queue.summary.disputedInfoLabel")}
                    content={t("queue.summary.disputedInfoText")}
                  />
                </div>
                <p className="dashboard-value">
                  <bdi dir="ltr">
                    {!disputedLoaded
                      ? "…"
                      : disputedCount !== null
                        ? formatNumber(disputedCount, locale)
                        : "—"}
                  </bdi>
                </p>
                <Link
                  href="/disputed-invoices"
                  className="dashboard-kpi-link"
                >
                  <span>{t("queue.disputed.viewAll")}</span>
                  <ChevronInlineIcon size={13} rtl={locale === "ar"} />
                </Link>
              </article>
            </section>

            <div
              className="le-tabs queue-workspace-tabs"
              role="tablist"
              aria-label={t("queue.tabs.label")}
            >
              {(
                [
                  { id: "priority", labelKey: "queue.tabs.priority" },
                  {
                    id: "recommendations",
                    labelKey: "queue.tabs.recommendations",
                    isAi: true,
                  },
                  { id: "tasks", labelKey: "queue.tabs.tasks" },
                ] as ReadonlyArray<{
                  id: QueueWorkspaceTab;
                  labelKey: TranslationKey;
                  isAi?: boolean;
                }>
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={activeTab === tab.id}
                  className={`le-tab-btn${activeTab === tab.id ? " is-active" : ""}`}
                  onClick={() => setActiveTab(tab.id)}
                >
                  {t(tab.labelKey)}
                  {tab.isAi && (
                    <span className="le-ai-tab-pill" aria-hidden="true">
                      ✦ AI
                    </span>
                  )}
                </button>
              ))}
            </div>

            {activeTab === "recommendations" && (
              <RecommendationsInboxPanel
                customerNames={customerNames}
                isManager={isManager}
                onAssignTask={(recommendationId) => {
                  setTaskRecommendationId(recommendationId);
                  setActiveTab("tasks");
                }}
              />
            )}

            {activeTab === "tasks" && (
              <CollectionTasksPanel
                customerNames={customerNames}
                isManager={isManager}
                preselectedRecommendationId={taskRecommendationId}
                onSwitchToRecommendations={() =>
                  setActiveTab("recommendations")
                }
              />
            )}

            {activeTab === "priority" && (
              <>
                <div className="ds-toolbar-card">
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
                        <option value="regular">
                          {t("customers.tier.regular")}
                        </option>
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
                        placeholder={t("queue.filter.searchPlaceholder")}
                        value={filters.search}
                        onChange={(event) => {
                          setFilters({ ...filters, search: event.target.value });
                          setPage(1);
                        }}
                      />
                    </label>
                    <button
                      type="button"
                      className={`ds-preset-pill queue-review-toggle${filters.managerReviewOnly ? " is-active" : ""}`}
                      aria-pressed={filters.managerReviewOnly}
                      onClick={() => {
                        setFilters({
                          ...filters,
                          managerReviewOnly: !filters.managerReviewOnly,
                        });
                        setPage(1);
                      }}
                    >
                      {t("queue.filter.managerReviewOnly")}
                    </button>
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
                </div>

                {isCollector && (
                  <p className="queue-scope">{t("queue.scope.collector")}</p>
                )}

                <p className="queue-summary" role="status" aria-live="polite">
                  <span>
                    {t("queue.results")}: {formatNumber(visible.length, locale)}{" "}
                    / {formatNumber(ranked.length, locale)}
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
                            <th scope="col">
                              <span className="dashboard-th-with-tip">
                                <span>{t("queue.column.overdue")}</span>
                                <InfoTip
                                  label={t("queue.column.overdueInfoLabel")}
                                  content={t("queue.column.overdueInfoText")}
                                />
                              </span>
                            </th>
                            <th scope="col">
                              <span className="dashboard-th-with-tip">
                                <span>{t("queue.column.oldest")}</span>
                                <InfoTip
                                  label={t("queue.column.oldestInfoLabel")}
                                  content={t("queue.column.oldestInfoText")}
                                />
                              </span>
                            </th>
                            <th scope="col">
                              <span className="dashboard-th-with-tip">
                                <span>{t("queue.column.risk")}</span>
                                <InfoTip
                                  label={t("queue.column.riskInfoLabel")}
                                  content={t("queue.column.riskInfoText")}
                                />
                              </span>
                            </th>
                            <th scope="col">
                              <span className="dashboard-th-with-tip">
                                <span>{t("queue.column.priority")}</span>
                                <InfoTip
                                  label={t("queue.column.priorityInfoLabel")}
                                  content={t("queue.column.priorityInfoText")}
                                />
                              </span>
                            </th>
                            <th scope="col">
                              <span className="dashboard-th-with-tip">
                                <span>{t("queue.column.urgency")}</span>
                                <InfoTip
                                  label={t("queue.column.urgencyInfoLabel")}
                                  content={t("queue.column.urgencyInfoText")}
                                />
                              </span>
                            </th>
                            <th scope="col">
                              <span className="dashboard-th-with-tip">
                                <span>{t("queue.column.action")}</span>
                                <InfoTip
                                  label={t("queue.column.actionInfoLabel")}
                                  content={t("queue.column.actionInfoText")}
                                />
                              </span>
                            </th>
                            <th scope="col">
                              <span className="sr-only">{t("queue.open")}</span>
                            </th>
                          </tr>
                        </thead>
                        <tbody>
                          {pagedVisible.map(({ item, rank }) => {
                            const exactOverdue = `${t("dashboard.currency")} ${item.overdue_exposure}`;
                            return (
                              <tr key={item.customer_id}>
                                <td data-label={t("queue.column.rank")}>
                                  <bdi dir="ltr">{formatNumber(rank, locale)}</bdi>
                                </td>
                                <th scope="row" className="queue-customer">
                                  <Link
                                    className="queue-customer-link"
                                    href={`/customers/${encodeURIComponent(item.customer_id)}`}
                                  >
                                    <strong>{item.customer_name}</strong>
                                  </Link>
                                  {item.tier === "strategic" && (
                                    <span className="queue-tag-wrap">
                                      <StatusBadge tone="strategic">
                                        {t("customers.tier.strategic")}
                                      </StatusBadge>
                                    </span>
                                  )}
                                </th>
                                <td
                                  data-label={t("queue.column.overdue")}
                                  className="queue-money"
                                >
                                  <div className="queue-cell-content">
                                    <bdi
                                      dir={locale === "ar" ? "rtl" : "ltr"}
                                      title={exactOverdue}
                                      data-exact={exactOverdue}
                                    >
                                      {formatMoneyCompact(
                                        item.overdue_exposure,
                                        t("dashboard.currency"),
                                      )}
                                    </bdi>
                                    {hasPositiveDecimal(item.credit_balance) &&
                                      item.credit_balance && (
                                        <span className="queue-credit-note">
                                          {t("queue.creditBalance").replace(
                                            "{amount}",
                                            formatMoneyCompact(
                                              item.credit_balance,
                                              t("dashboard.currency"),
                                            ),
                                          )}
                                        </span>
                                      )}
                                  </div>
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
                                    {(() => {
                                      const urgency = urgencyMeta(
                                        item.urgency_multiplier,
                                      );
                                      return (
                                        <div className="queue-urgency-head">
                                          <StatusBadge tone={urgency.tone}>
                                            {t(urgency.labelKey)}
                                          </StatusBadge>
                                          <bdi
                                            className="queue-urgency-weight"
                                            dir="ltr"
                                          >
                                            ×{item.urgency_multiplier}
                                          </bdi>
                                        </div>
                                      );
                                    })()}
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
                                    <span>
                                      {t(actionKeys[item.suggested_action])}
                                    </span>
                                    {item.requires_manager_review && (
                                      <span className="queue-tag queue-tag-review">
                                        {t("queue.managerReview")}
                                      </span>
                                    )}
                                  </div>
                                </td>
                                <td className="queue-open-cell">
                                  <Link
                                    className="queue-button queue-button-open"
                                    href={`/customers/${encodeURIComponent(item.customer_id)}`}
                                    aria-label={`${t("queue.open")}: ${item.customer_name}`}
                                  >
                                    <span>{t("queue.open")}</span>
                                    <ChevronInlineIcon
                                      size={13}
                                      rtl={locale === "ar"}
                                    />
                                  </Link>
                                </td>
                              </tr>
                            );
                          })}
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
          </>
        )}
      </div>
    </CustomerPageFrame>
  );
}
