"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";

import { StatusBadge, riskLevelToTone, type BadgeTone } from "../components/ui/badge";
import { ChevronInlineIcon } from "../components/ui/icons";
import { InfoTip } from "../components/ui/info-tip";
import { formatDaysValue } from "../components/ui/plurals";
import { formatMoneyCompact } from "../dashboard/formatters";
import type { Locale, TranslationKey } from "../i18n/dictionaries";
import { formatDate, formatDateTime, formatNumber } from "../i18n/formatters";
import { useLocale } from "../i18n/locale-provider";
import {
  BffApiError,
  isRecord,
  parseDateTimeForDisplay,
  readCsrfToken,
  requestBffJson,
} from "../lib/bff-client";

export type QueueRecommendationRecord = {
  id: string;
  customer_id: string;
  action: string;
  reasons: string[];
  requires_manager_review: boolean;
  status: string;
  created_at: string;
};

export type CollectionTaskRecord = {
  id: string;
  customer_id: string;
  customer_name: string | null;
  recommendation_id: string;
  assigned_to: string;
  assigned_to_name: string | null;
  priority: string;
  action: string;
  due_at: string;
  status: string;
  notes: string | null;
  created_at: string;
};

const actionLabelMap: Record<string, TranslationKey> = {
  CALL: "queue.action.CALL",
  WHATSAPP: "queue.action.WHATSAPP",
  EMAIL: "queue.action.EMAIL",
  WAIT: "queue.action.WAIT",
  ESCALATE_TO_MANAGER: "queue.action.ESCALATE_TO_MANAGER",
  TALK_TO_SALES_REP: "queue.action.TALK_TO_SALES_REP",
};

const riskLabelMap: Record<string, TranslationKey> = {
  LOW: "customers.riskLevel.low",
  MEDIUM: "customers.riskLevel.medium",
  HIGH: "customers.riskLevel.high",
  CRITICAL: "customers.riskLevel.critical",
};

const urgencyTriggerLabelMap: Record<string, TranslationKey> = {
  broken_promise_recent: "queue.urgency.reason.brokenPromiseRecent",
  escalation_trigger_crossed: "queue.urgency.reason.escalationTriggerCrossed",
  promise_due_soon: "queue.urgency.reason.promiseDueSoon",
  follow_up_overdue: "queue.urgency.reason.followUpOverdue",
  default: "queue.urgency.reason.default",
};

const recStatusMap: Record<string, { key: TranslationKey; tone: BadgeTone }> = {
  pending: { key: "queue.recommendations.status.pending", tone: "medium" },
  approved: { key: "queue.recommendations.status.approved", tone: "low" },
  edited: { key: "queue.recommendations.status.edited", tone: "low" },
  rejected: { key: "queue.recommendations.status.rejected", tone: "critical" },
};

const taskStatusMap: Record<string, { key: TranslationKey; tone: BadgeTone }> = {
  pending: { key: "queue.tasks.status.pending", tone: "medium" },
  done: { key: "queue.tasks.status.done", tone: "low" },
  cancelled: { key: "queue.tasks.status.cancelled", tone: "neutral" },
};

/**
 * Translate structured machine-generated backend recommendation reasons into
 * natural Arabic/English so users never see snake_case codes or flipped RTL punctuation.
 */
function formatRecommendationReason(
  rawReason: string,
  locale: Locale,
  t: (key: TranslationKey) => string,
): { text: string; localized: boolean } {
  const trimmed = rawReason.trim();
  const currency = t("dashboard.currency");

  // Pattern 1: "Urgency trigger: broken_promise_recent."
  const urgencyMatch = /^Urgency trigger:\s*([a-z_]+)\.?$/i.exec(trimmed);
  if (urgencyMatch) {
    const key = urgencyTriggerLabelMap[urgencyMatch[1].toLowerCase()];
    if (key) {
      const label = t(key);
      return {
        text:
          locale === "ar" ? `سبب الاستعجال: ${label}` : `Urgency: ${label}`,
        localized: true,
      };
    }
  }

  // Pattern 2: "Customer risk score is 36/100 (MEDIUM)."
  const riskScoreMatch =
    /^Customer risk score is (\d+)\/100 \(([A-Z]+)\)\.?$/i.exec(trimmed);
  if (riskScoreMatch) {
    const score = riskScoreMatch[1];
    const levelKey = riskLabelMap[riskScoreMatch[2].toUpperCase()];
    const levelLabel = levelKey ? t(levelKey) : riskScoreMatch[2];
    return {
      text:
        locale === "ar"
          ? `درجة مخاطرة العميل: ${score}/100 (${levelLabel})`
          : `Customer risk score: ${score}/100 (${levelLabel})`,
      localized: true,
    };
  }

  // Pattern 3: "Risk level MEDIUM (score 38); overdue exposure 625962.35 EGP; max 327 days overdue."
  const riskSummaryMatch =
    /^Risk level ([A-Z]+) \(score (\d+)\);\s*overdue exposure ([\d.]+)\s*EGP;\s*max (\d+) days overdue\.?$/i.exec(
      trimmed,
    );
  if (riskSummaryMatch) {
    const levelKey = riskLabelMap[riskSummaryMatch[1].toUpperCase()];
    const levelLabel = levelKey ? t(levelKey) : riskSummaryMatch[1];
    const score = riskSummaryMatch[2];
    const amount = formatMoneyCompact(riskSummaryMatch[3], currency);
    const days = formatDaysValue(riskSummaryMatch[4], locale);
    return {
      text:
        locale === "ar"
          ? `المخاطرة ${levelLabel} (${score}) · متأخرات ${amount} · أقدم تأخير ${days}`
          : `${levelLabel} risk (${score}) · ${amount} overdue · oldest ${days}`,
      localized: true,
    };
  }

  // Pattern 4: "Invoice SYN-11111111-0246 has 551065.60 EGP overdue by 234 days (due 2026-04-25)."
  const invoiceMatch =
    /^Invoice ([^\s]+) has ([\d.]+)\s*EGP overdue by (\d+) days \(due (\d{4}-\d{2}-\d{2})\)\.?$/i.exec(
      trimmed,
    );
  if (invoiceMatch) {
    const invNum = invoiceMatch[1];
    const amount = formatMoneyCompact(invoiceMatch[2], currency);
    const days = formatDaysValue(invoiceMatch[3], locale);
    const dueDate = invoiceMatch[4];
    return {
      text:
        locale === "ar"
          ? `الفاتورة ${invNum} متأخرة بـ ${days} بمبلغ ${amount} (استحقاق ${dueDate})`
          : `Invoice ${invNum}: ${amount} overdue by ${days} (due ${dueDate})`,
      localized: true,
    };
  }

  // Pattern 5: "Account exceeds the 30-day Finance Manager review threshold (SD-003 §3.1)."
  const thresholdMatch =
    /^Account exceeds the (\d+)-day Finance Manager review threshold \(([^)]+)\)\.?$/i.exec(
      trimmed,
    );
  if (thresholdMatch) {
    const days = formatDaysValue(thresholdMatch[1], locale);
    return {
      text:
        locale === "ar"
          ? `تجاوز الحساب حد مراجعة المدير المالي البالغ ${days} (\u2066${thresholdMatch[2]}\u2069)`
          : trimmed,
      localized: true,
    };
  }

  // Pattern 6: "Strategic account requires sales representative coordination..."
  const strategicMatch =
    /^Strategic account requires sales representative coordination before direct outreach \(([^)]+)\)\.?$/i.exec(
      trimmed,
    );
  if (strategicMatch) {
    return {
      text:
        locale === "ar"
          ? `حساب استراتيجي يتطلب التنسيق مع مندوب المبيعات قبل التواصل المباشر (\u2066${strategicMatch[1]}\u2069)`
          : trimmed,
      localized: true,
    };
  }

  return { text: trimmed, localized: false };
}

function parseRecommendationList(raw: unknown): QueueRecommendationRecord[] | null {
  if (!Array.isArray(raw)) {
    return null;
  }
  const items: QueueRecommendationRecord[] = [];
  for (const item of raw) {
    if (
      !isRecord(item) ||
      typeof item.id !== "string" ||
      typeof item.customer_id !== "string" ||
      typeof item.action !== "string" ||
      typeof item.status !== "string" ||
      typeof item.created_at !== "string"
    ) {
      return null;
    }
    items.push({
      id: item.id,
      customer_id: item.customer_id,
      action: item.action,
      reasons: Array.isArray(item.reasons)
        ? item.reasons.filter((entry): entry is string => typeof entry === "string")
        : [],
      requires_manager_review: Boolean(item.requires_manager_review),
      status: item.status,
      created_at: item.created_at,
    });
  }
  return items;
}

function parseTaskList(raw: unknown): CollectionTaskRecord[] | null {
  if (!Array.isArray(raw)) {
    return null;
  }
  const items: CollectionTaskRecord[] = [];
  for (const item of raw) {
    if (
      !isRecord(item) ||
      typeof item.id !== "string" ||
      typeof item.customer_id !== "string" ||
      typeof item.recommendation_id !== "string" ||
      typeof item.assigned_to !== "string" ||
      typeof item.priority !== "string" ||
      typeof item.action !== "string" ||
      typeof item.due_at !== "string" ||
      typeof item.status !== "string" ||
      typeof item.created_at !== "string"
    ) {
      return null;
    }
    items.push({
      id: item.id,
      customer_id: item.customer_id,
      customer_name:
        typeof item.customer_name === "string" ? item.customer_name : null,
      recommendation_id: item.recommendation_id,
      assigned_to: item.assigned_to,
      assigned_to_name:
        typeof item.assigned_to_name === "string" ? item.assigned_to_name : null,
      priority: item.priority,
      action: item.action,
      due_at: item.due_at,
      status: item.status,
      notes: typeof item.notes === "string" ? item.notes : null,
      created_at: item.created_at,
    });
  }
  return items;
}

function defaultDueAtInput(): string {
  const tomorrow = new Date(Date.now() + 24 * 60 * 60 * 1000);
  const year = tomorrow.getFullYear();
  const month = String(tomorrow.getMonth() + 1).padStart(2, "0");
  const day = String(tomorrow.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function RecommendationsInboxPanel({
  customerNames,
  isManager,
  onAssignTask,
}: {
  customerNames: ReadonlyMap<string, string>;
  isManager: boolean;
  onAssignTask: (recommendationId: string) => void;
}) {
  const { t, locale } = useLocale();
  const [state, setState] = useState<"loading" | "loaded" | "error">("loading");
  const [items, setItems] = useState<QueueRecommendationRecord[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [reloadTick, setReloadTick] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      setState("loading");
      try {
        const raw = await requestBffJson("/bff/collection/recommendations", {
          method: "GET",
          signal: controller.signal,
        });
        const parsed = parseRecommendationList(raw);
        if (!parsed) {
          setState("error");
          return;
        }
        setItems(parsed);
        setState("loaded");
      } catch {
        if (!controller.signal.aborted) {
          setState("error");
        }
      }
    }
    void load();
    return () => controller.abort();
  }, [reloadTick]);

  const counts = useMemo(() => {
    const map: Record<string, number> = {
      all: items.length,
      pending: 0,
      approved: 0,
      edited: 0,
      rejected: 0,
    };
    for (const item of items) {
      map[item.status] = (map[item.status] ?? 0) + 1;
    }
    return map;
  }, [items]);

  const filtered = useMemo(() => {
    if (statusFilter === "all") {
      return items;
    }
    return items.filter((item) => item.status === statusFilter);
  }, [items, statusFilter]);

  if (state === "loading") {
    return (
      <section className="customer-state" role="status" aria-live="polite">
        {t("queue.recommendations.loading")}
      </section>
    );
  }

  if (state === "error") {
    return (
      <section className="customer-state">
        <p role="alert">{t("queue.recommendations.error")}</p>
        <button
          type="button"
          className="queue-button"
          onClick={() => setReloadTick((tick) => tick + 1)}
        >
          {t("customers.retry")}
        </button>
      </section>
    );
  }

  return (
    <div className="queue-subpanel">
      <section className="ds-explainer-banner le-ai-banner">
        <div className="ds-explainer-copy">
          <div className="customer-ai-title-wrap">
            <h2>{t("queue.recommendations.explainerTitle")}</h2>
            <StatusBadge tone="ai">{t("customers.ai.badge")}</StatusBadge>
          </div>
          <p>{t("queue.recommendations.explainerBody")}</p>
        </div>
        <div className="ds-explainer-steps">
          <span className="ds-explainer-step">{t("queue.recommendations.step1")}</span>
          <span className="ds-explainer-step">{t("queue.recommendations.step2")}</span>
          <span className="ds-explainer-step">{t("queue.recommendations.step3")}</span>
        </div>
      </section>

      <div className="ds-toolbar-card">
        <div
          className="invoice-filter-bar queue-filter-pills"
          role="group"
          aria-label={t("queue.recommendations.column.status")}
        >
          {(["all", "pending", "approved", "edited", "rejected"] as const).map(
            (statusKey) => (
              <button
                key={statusKey}
                type="button"
                className={`filter-pill${statusFilter === statusKey ? " is-active" : ""}`}
                aria-pressed={statusFilter === statusKey}
                onClick={() => setStatusFilter(statusKey)}
              >
                {statusKey === "all"
                  ? t("queue.recommendations.filterAll")
                  : t(recStatusMap[statusKey].key)}{" "}
                <span className="ds-pill-count">
                  ({formatNumber(counts[statusKey] ?? 0, locale)})
                </span>
              </button>
            ),
          )}
        </div>
      </div>

      {filtered.length === 0 ? (
        <p className="customer-empty" role="status">
          {t("queue.recommendations.empty")}
        </p>
      ) : (
        <div className="table-scroll-container" tabIndex={0}>
          <table className="queue-table">
            <thead>
              <tr>
                <th scope="col">
                  <span className="dashboard-th-with-tip">
                    <span>{t("queue.recommendations.column.customer")}</span>
                    <InfoTip
                      label={t("queue.recommendations.column.customer")}
                      content={t("queue.recommendations.column.customerInfo")}
                    />
                  </span>
                </th>
                <th scope="col">
                  <span className="dashboard-th-with-tip">
                    <span>{t("queue.recommendations.column.action")}</span>
                    <InfoTip
                      label={t("queue.recommendations.column.action")}
                      content={t("queue.recommendations.column.actionInfo")}
                    />
                  </span>
                </th>
                <th scope="col">
                  <span className="dashboard-th-with-tip">
                    <span>{t("queue.recommendations.column.status")}</span>
                    <InfoTip
                      label={t("queue.recommendations.column.status")}
                      content={t("queue.recommendations.column.statusInfo")}
                    />
                  </span>
                </th>
                <th scope="col">
                  <span className="dashboard-th-with-tip">
                    <span>{t("queue.recommendations.column.reasons")}</span>
                    <InfoTip
                      label={t("queue.recommendations.column.reasons")}
                      content={t("queue.recommendations.column.reasonsInfo")}
                    />
                  </span>
                </th>
                <th scope="col">
                  <span className="dashboard-th-with-tip">
                    <span>{t("queue.recommendations.column.created")}</span>
                    <InfoTip
                      label={t("queue.recommendations.column.created")}
                      content={t("queue.recommendations.column.createdInfo")}
                    />
                  </span>
                </th>
                <th scope="col">
                  <span className="sr-only">{t("queue.open")}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((rec) => {
                const name =
                  customerNames.get(rec.customer_id) ??
                  `${rec.customer_id.slice(0, 8)}…`;
                const actionKey = actionLabelMap[rec.action.toUpperCase()];
                const statusInfo = recStatusMap[rec.status] ?? {
                  key: "queue.recommendations.status.pending" as TranslationKey,
                  tone: "neutral" as BadgeTone,
                };
                const createdDate = parseDateTimeForDisplay(rec.created_at);
                const canAssignTask =
                  isManager &&
                  (rec.status === "approved" || rec.status === "edited");

                return (
                  <tr key={rec.id}>
                    <th scope="row" className="queue-customer">
                      <Link
                        className="queue-customer-link"
                        href={`/customers/${encodeURIComponent(rec.customer_id)}`}
                      >
                        <strong>{name}</strong>
                      </Link>
                    </th>
                    <td>
                      <div className="queue-cell-content">
                        <StatusBadge tone="info">
                          {actionKey ? t(actionKey) : rec.action}
                        </StatusBadge>
                        {rec.requires_manager_review && (
                          <StatusBadge tone="high">
                            {t("queue.managerReview")}
                          </StatusBadge>
                        )}
                      </div>
                    </td>
                    <td>
                      <StatusBadge tone={statusInfo.tone}>
                        {t(statusInfo.key)}
                      </StatusBadge>
                    </td>
                    <td>
                      <ul className="queue-urgency-reasons queue-rec-reasons">
                        {rec.reasons.slice(0, 2).map((reason, idx) => {
                          const formatted = formatRecommendationReason(
                            reason,
                            locale,
                            t,
                          );
                          return (
                            <li key={idx}>
                              {formatted.localized ? (
                                formatted.text
                              ) : (
                                <bdi dir="auto">{formatted.text}</bdi>
                              )}
                            </li>
                          );
                        })}
                      </ul>
                    </td>
                    <td className="queue-money">
                      {createdDate
                        ? formatDateTime(createdDate, locale)
                        : rec.created_at}
                    </td>
                    <td className="queue-open-cell">
                      <div className="queue-row-actions">
                        <Link
                          className="queue-button queue-button-compact"
                          href={`/customers/${encodeURIComponent(rec.customer_id)}?tab=ai`}
                        >
                          <span>{t("queue.recommendations.openCustomer")}</span>
                          <ChevronInlineIcon size={13} rtl={locale === "ar"} />
                        </Link>
                        {canAssignTask && (
                          <button
                            type="button"
                            className="btn-primary queue-button-compact"
                            onClick={() => onAssignTask(rec.id)}
                          >
                            {t("queue.recommendations.assignTask")}
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function CollectionTasksPanel({
  customerNames,
  isManager,
  preselectedRecommendationId,
  onSwitchToRecommendations,
}: {
  customerNames: ReadonlyMap<string, string>;
  isManager: boolean;
  preselectedRecommendationId: string | null;
  onSwitchToRecommendations?: () => void;
}) {
  const { t, locale } = useLocale();
  const [state, setState] = useState<"loading" | "loaded" | "error">("loading");
  const [tasks, setTasks] = useState<CollectionTaskRecord[]>([]);
  const [approvedRecs, setApprovedRecs] = useState<QueueRecommendationRecord[]>([]);
  const [selectedRecId, setSelectedRecId] = useState<string>(
    preselectedRecommendationId ?? "",
  );
  const [statusFilter, setStatusFilter] = useState<
    "all" | "pending" | "done" | "cancelled"
  >("all");
  const [createOpen, setCreateOpen] = useState<boolean>(
    Boolean(preselectedRecommendationId),
  );
  const [dueDate, setDueDate] = useState<string>(defaultDueAtInput);
  const [notes, setNotes] = useState<string>("");
  const [submitting, setSubmitting] = useState(false);
  const [createError, setCreateError] = useState<TranslationKey | null>(null);
  const [updatingTaskId, setUpdatingTaskId] = useState<string | null>(null);
  const [updateError, setUpdateError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);

  useEffect(() => {
    if (!preselectedRecommendationId) {
      return;
    }
    let active = true;
    queueMicrotask(() => {
      if (active) {
        setSelectedRecId(preselectedRecommendationId);
        setCreateOpen(true);
      }
    });
    return () => {
      active = false;
    };
  }, [preselectedRecommendationId]);

  useEffect(() => {
    const controller = new AbortController();

    async function loadTasksAndRecs() {
      try {
        const [tasksRaw, recsRaw] = await Promise.all([
          requestBffJson("/bff/tasks", {
            method: "GET",
            signal: controller.signal,
          }),
          isManager
            ? requestBffJson("/bff/collection/recommendations", {
                method: "GET",
                signal: controller.signal,
              }).catch(() => [])
            : Promise.resolve([]),
        ]);
        const parsedTasks = parseTaskList(tasksRaw);
        if (!parsedTasks) {
          setState("error");
          return;
        }
        setTasks(parsedTasks);
        const parsedRecs = parseRecommendationList(recsRaw) ?? [];
        const eligible = parsedRecs.filter(
          (rec) => rec.status === "approved" || rec.status === "edited",
        );
        setApprovedRecs(eligible);
        setSelectedRecId((current) => {
          if (current && eligible.some((rec) => rec.id === current)) {
            return current;
          }
          return eligible[0]?.id ?? "";
        });
        setState("loaded");
      } catch {
        if (!controller.signal.aborted) {
          setState("error");
        }
      }
    }

    void loadTasksAndRecs();
    return () => controller.abort();
  }, [isManager, reloadTick]);

  async function handleCreateTask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedRecId || !dueDate) {
      return;
    }
    const csrfToken = readCsrfToken();
    if (!csrfToken) {
      setCreateError("queue.tasks.createError");
      return;
    }
    setSubmitting(true);
    setCreateError(null);
    try {
      await requestBffJson("/bff/tasks", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify({
          recommendation_id: selectedRecId,
          due_at: `${dueDate}T17:00:00Z`,
          notes: notes.trim() || undefined,
        }),
      });
      setNotes("");
      setCreateOpen(false);
      setStatusFilter("all");
      setReloadTick((tick) => tick + 1);
    } catch (error) {
      if (error instanceof BffApiError && error.status === 409) {
        setCreateError("queue.tasks.conflictError");
      } else {
        setCreateError("queue.tasks.createError");
      }
    } finally {
      setSubmitting(false);
    }
  }

  async function handleTaskStatus(taskId: string, nextStatus: "done" | "cancelled") {
    const csrfToken = readCsrfToken();
    if (!csrfToken) {
      setUpdateError(t("queue.tasks.updateError"));
      return;
    }
    setUpdatingTaskId(taskId);
    setUpdateError(null);
    try {
      await requestBffJson(`/bff/tasks/${encodeURIComponent(taskId)}`, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify({ status: nextStatus }),
      });
      setReloadTick((tick) => tick + 1);
    } catch {
      setUpdateError(t("queue.tasks.updateError"));
    } finally {
      setUpdatingTaskId(null);
    }
  }

  const taskCounts = useMemo(() => {
    const counts = { all: tasks.length, pending: 0, done: 0, cancelled: 0 };
    for (const task of tasks) {
      if (task.status === "pending") counts.pending += 1;
      else if (task.status === "done") counts.done += 1;
      else if (task.status === "cancelled") counts.cancelled += 1;
    }
    return counts;
  }, [tasks]);

  const filteredTasks = useMemo(() => {
    if (statusFilter === "all") {
      return tasks;
    }
    return tasks.filter((task) => task.status === statusFilter);
  }, [tasks, statusFilter]);

  const selectedRec = useMemo(
    () => approvedRecs.find((rec) => rec.id === selectedRecId) ?? null,
    [approvedRecs, selectedRecId],
  );

  if (state === "loading") {
    return (
      <section className="customer-state" role="status" aria-live="polite">
        {t("queue.tasks.loading")}
      </section>
    );
  }

  if (state === "error") {
    return (
      <section className="customer-state">
        <p role="alert">{t("queue.tasks.error")}</p>
        <button
          type="button"
          className="queue-button"
          onClick={() => setReloadTick((tick) => tick + 1)}
        >
          {t("customers.retry")}
        </button>
      </section>
    );
  }

  return (
    <div className="queue-subpanel">
      <section className="ds-explainer-banner">
        <div className="ds-explainer-copy">
          <h2>{t("queue.tasks.explainerTitle")}</h2>
          <p>
            {t(
              isManager
                ? "queue.tasks.explainerManager"
                : "queue.tasks.explainerCollector",
            )}
          </p>
        </div>
      </section>

      <div className="ds-toolbar-card queue-tasks-toolbar">
        <div
          className="invoice-filter-bar queue-filter-pills"
          role="group"
          aria-label={t("queue.tasks.column.status")}
        >
          {(["all", "pending", "done", "cancelled"] as const).map((statusKey) => (
            <button
              key={statusKey}
              type="button"
              className={`filter-pill${statusFilter === statusKey ? " is-active" : ""}`}
              aria-pressed={statusFilter === statusKey}
              onClick={() => setStatusFilter(statusKey)}
            >
              {statusKey === "all"
                ? t("queue.tasks.filterAll")
                : t(taskStatusMap[statusKey].key)}{" "}
              <span className="ds-pill-count">
                ({formatNumber(taskCounts[statusKey], locale)})
              </span>
            </button>
          ))}
        </div>

        {isManager && (
          <button
            type="button"
            className={createOpen ? "queue-button" : "btn-primary"}
            aria-expanded={createOpen}
            onClick={() => {
              setCreateError(null);
              setCreateOpen((open) => !open);
            }}
          >
            {t(
              createOpen
                ? "queue.tasks.closeForm"
                : "queue.tasks.newTaskButton",
            )}
          </button>
        )}
      </div>

      {isManager && createOpen && (
        <section className="ds-toolbar-card queue-task-drawer">
          <h2 className="queue-subpanel-title">{t("queue.tasks.createTitle")}</h2>
          <p className="queue-subpanel-subtitle">
            {t("queue.tasks.createSubtitle")}
          </p>
          {approvedRecs.length === 0 ? (
            <div className="queue-empty-inline">
              <p className="dashboard-subtitle">
                {t("queue.tasks.noApprovedRecs")}
              </p>
              {onSwitchToRecommendations && (
                <button
                  type="button"
                  className="queue-button queue-button-compact"
                  onClick={onSwitchToRecommendations}
                >
                  {t("queue.tasks.goToRecommendations")}
                </button>
              )}
            </div>
          ) : (
            <form className="queue-task-form-v2" onSubmit={handleCreateTask}>
              <label className="queue-task-full-row">
                <span>{t("queue.tasks.recommendationLabel")}</span>
                <select
                  value={selectedRecId}
                  onChange={(event) => setSelectedRecId(event.target.value)}
                  required
                >
                  {approvedRecs.map((rec) => {
                    const name =
                      customerNames.get(rec.customer_id) ??
                      `${rec.customer_id.slice(0, 8)}…`;
                    const actionKey = actionLabelMap[rec.action.toUpperCase()];
                    const created = parseDateTimeForDisplay(rec.created_at);
                    const datePart = created
                      ? ` (${formatDate(created, locale)})`
                      : "";
                    return (
                      <option key={rec.id} value={rec.id}>
                        {`${name} — ${actionKey ? t(actionKey) : rec.action}${datePart}`}
                      </option>
                    );
                  })}
                </select>
              </label>

              {selectedRec && selectedRec.reasons.length > 0 && (
                <div className="queue-task-preview">
                  <strong>{t("queue.tasks.previewHeading")}</strong>
                  <ul className="queue-urgency-reasons queue-rec-reasons">
                    {selectedRec.reasons.slice(0, 2).map((reason, idx) => {
                      const formatted = formatRecommendationReason(
                        reason,
                        locale,
                        t,
                      );
                      return (
                        <li key={idx}>
                          {formatted.localized ? (
                            formatted.text
                          ) : (
                            <bdi dir="auto">{formatted.text}</bdi>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                </div>
              )}

              <div className="queue-task-details-row">
                <label>
                  <span>{t("queue.tasks.dueAtLabel")}</span>
                  <input
                    type="date"
                    required
                    value={dueDate}
                    onChange={(event) => setDueDate(event.target.value)}
                  />
                </label>
                <label className="queue-task-notes-field">
                  <span>{t("queue.tasks.notesLabel")}</span>
                  <input
                    type="text"
                    value={notes}
                    placeholder={t("queue.tasks.notesPlaceholder")}
                    onChange={(event) => setNotes(event.target.value)}
                  />
                </label>
              </div>

              <div className="queue-task-actions-row">
                <button
                  type="submit"
                  className="btn-primary"
                  disabled={submitting}
                >
                  {t(
                    submitting
                      ? "queue.tasks.creating"
                      : "queue.tasks.createButton",
                  )}
                </button>
                <button
                  type="button"
                  className="queue-button"
                  onClick={() => setCreateOpen(false)}
                >
                  {t("queue.tasks.closeForm")}
                </button>
              </div>
            </form>
          )}
          {createError && (
            <p className="dashboard-error" role="alert">
              {t(createError)}
            </p>
          )}
        </section>
      )}

      {updateError && (
        <p className="dashboard-error" role="alert">
          {updateError}
        </p>
      )}

      {tasks.length === 0 ? (
        <section className="queue-empty-card" role="status">
          <p>{t(isManager ? "queue.tasks.empty" : "queue.tasks.emptyCollector")}</p>
          {onSwitchToRecommendations && (
            <button
              type="button"
              className="queue-button"
              onClick={onSwitchToRecommendations}
            >
              <span>{t("queue.tasks.goToRecommendations")}</span>
              <ChevronInlineIcon size={13} rtl={locale === "ar"} />
            </button>
          )}
        </section>
      ) : filteredTasks.length === 0 ? (
        <p className="customer-empty" role="status">
          {t("queue.tasks.emptyFiltered")}
        </p>
      ) : (
        <div className="table-scroll-container" tabIndex={0}>
          <table className="queue-table">
            <thead>
              <tr>
                <th scope="col">
                  <span className="dashboard-th-with-tip">
                    <span>{t("queue.tasks.column.customer")}</span>
                    <InfoTip
                      label={t("queue.tasks.column.customer")}
                      content={t("queue.tasks.column.customerInfo")}
                    />
                  </span>
                </th>
                <th scope="col">
                  <span className="dashboard-th-with-tip">
                    <span>{t("queue.tasks.column.assignee")}</span>
                    <InfoTip
                      label={t("queue.tasks.column.assignee")}
                      content={t("queue.tasks.column.assigneeInfo")}
                    />
                  </span>
                </th>
                <th scope="col">
                  <span className="dashboard-th-with-tip">
                    <span>{t("queue.tasks.column.action")}</span>
                    <InfoTip
                      label={t("queue.tasks.column.action")}
                      content={t("queue.tasks.column.actionInfo")}
                    />
                  </span>
                </th>
                <th scope="col">
                  <span className="dashboard-th-with-tip">
                    <span>{t("queue.tasks.column.priority")}</span>
                    <InfoTip
                      label={t("queue.tasks.column.priority")}
                      content={t("queue.tasks.column.priorityInfo")}
                    />
                  </span>
                </th>
                <th scope="col">
                  <span className="dashboard-th-with-tip">
                    <span>{t("queue.tasks.column.due")}</span>
                    <InfoTip
                      label={t("queue.tasks.column.due")}
                      content={t("queue.tasks.column.dueInfo")}
                    />
                  </span>
                </th>
                <th scope="col">
                  <span className="dashboard-th-with-tip">
                    <span>{t("queue.tasks.column.status")}</span>
                    <InfoTip
                      label={t("queue.tasks.column.status")}
                      content={t("queue.tasks.column.statusInfo")}
                    />
                  </span>
                </th>
                <th scope="col">
                  <span className="dashboard-th-with-tip">
                    <span>{t("queue.tasks.column.notes")}</span>
                    <InfoTip
                      label={t("queue.tasks.column.notes")}
                      content={t("queue.tasks.column.notesInfo")}
                    />
                  </span>
                </th>
                <th scope="col">
                  <span className="sr-only">{t("queue.open")}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {filteredTasks.map((task) => {
                const name =
                  task.customer_name ??
                  customerNames.get(task.customer_id) ??
                  `${task.customer_id.slice(0, 8)}…`;
                const assigneeName =
                  task.assigned_to_name ?? `${task.assigned_to.slice(0, 8)}…`;
                const actionKey = actionLabelMap[task.action.toUpperCase()];
                const priorityKey = riskLabelMap[task.priority.toUpperCase()];
                const statusInfo = taskStatusMap[task.status] ?? {
                  key: "queue.tasks.status.pending" as TranslationKey,
                  tone: "neutral" as BadgeTone,
                };
                const dueDateParsed = parseDateTimeForDisplay(task.due_at);
                const isPending = task.status === "pending";

                return (
                  <tr key={task.id}>
                    <th scope="row" className="queue-customer">
                      <Link
                        className="queue-customer-link"
                        href={`/customers/${encodeURIComponent(task.customer_id)}`}
                      >
                        <strong>{name}</strong>
                      </Link>
                    </th>
                    <td>{assigneeName}</td>
                    <td>
                      <StatusBadge tone="info">
                        {actionKey ? t(actionKey) : task.action}
                      </StatusBadge>
                    </td>
                    <td>
                      <StatusBadge tone={riskLevelToTone(task.priority)}>
                        {priorityKey ? t(priorityKey) : task.priority}
                      </StatusBadge>
                    </td>
                    <td className="queue-money">
                      {dueDateParsed
                        ? formatDate(dueDateParsed, locale)
                        : task.due_at}
                    </td>
                    <td>
                      <StatusBadge tone={statusInfo.tone}>
                        {t(statusInfo.key)}
                      </StatusBadge>
                    </td>
                    <td>{task.notes ?? "—"}</td>
                    <td className="queue-open-cell">
                      {isPending && (
                        <div className="queue-row-actions">
                          <button
                            type="button"
                            className="btn-primary queue-button-compact"
                            disabled={updatingTaskId === task.id}
                            onClick={() => void handleTaskStatus(task.id, "done")}
                          >
                            {t("queue.tasks.markDone")}
                          </button>
                          <button
                            type="button"
                            className="queue-button queue-button-compact"
                            disabled={updatingTaskId === task.id}
                            onClick={() =>
                              void handleTaskStatus(task.id, "cancelled")
                            }
                          >
                            {t("queue.tasks.cancel")}
                          </button>
                        </div>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
