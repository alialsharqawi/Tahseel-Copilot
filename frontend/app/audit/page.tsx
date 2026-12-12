"use client";

import Link from "next/link";
import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type FormEvent,
} from "react";

import { useAuth } from "../components/auth-provider";
import { PaginationControls } from "../components/pagination";
import { StatusBadge, type BadgeTone } from "../components/ui/badge";
import { CustomerPageFrame } from "../customers/customer-page-frame";
import type { Locale, TranslationKey } from "../i18n/dictionaries";
import { formatDate, formatNumber } from "../i18n/formatters";
import { useLocale } from "../i18n/locale-provider";
import {
  BffApiError,
  isRecord,
  parseDateTimeForDisplay,
  requestBffJson,
} from "../lib/bff-client";

type AuditLogEntry = {
  id: string;
  timestamp: string;
  actor: string | null;
  action: string;
  entity_type: string;
  entity_id: string | null;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
};

type AuditLoadState =
  | { status: "loading" }
  | { status: "pending_backend" }
  | { status: "loaded"; items: AuditLogEntry[] }
  | { status: "error"; messageKey: TranslationKey };

type AuditCategory = "all" | "policy" | "operations" | "ai" | "auth";

const PAGE_SIZE = 20;

const ACTION_LABEL_KEYS = new Map<string, TranslationKey>([
  ["auth.login", "audit.action.auth.login"],
  ["policy_rule.create", "audit.action.policy_rule.create"],
  ["policy_rule.update", "audit.action.policy_rule.update"],
  ["policy_rule.confirm", "audit.action.policy_rule.confirm"],
  ["invoice.dispute_flag", "audit.action.invoice.dispute_flag"],
  ["invoice.dispute_clear", "audit.action.invoice.dispute_clear"],
  ["recommendation.created", "audit.action.recommendation.created"],
  ["recommendation.approved", "audit.action.recommendation.approved"],
  ["recommendation.rejected", "audit.action.recommendation.rejected"],
  ["agent.tool_call", "audit.action.agent.tool_call"],
  ["agent.tool_call.rejected", "audit.action.agent.tool_call.rejected"],
  ["agent.post_check", "audit.action.agent.post_check"],
  ["agent.post_check.repair", "audit.action.agent.post_check.repair"],
  ["agent.post_check.failed", "audit.action.agent.post_check.failed"],
  ["tenant_settings.update", "audit.action.tenant_settings.update"],
  ["tenant_settings.seed", "audit.action.tenant_settings.seed"],
  ["document.upload", "audit.action.document.upload"],
  ["data_import.confirm", "audit.action.data_import.confirm"],
  ["task.created", "audit.action.task.created"],
  ["task.updated", "audit.action.task.updated"],
  [
    "customer_memory.note.create",
    "audit.action.customer_memory.note.create",
  ],
  [
    "customer_memory.promise.create",
    "audit.action.customer_memory.promise.create",
  ],
  [
    "customer_memory.call_outcome.create",
    "audit.action.customer_memory.call_outcome.create",
  ],
  ["user.create", "audit.action.user.create"],
  ["user.update", "audit.action.user.update"],
  ["demo.seed", "audit.action.demo.seed"],
]);

const ENTITY_LABEL_KEYS = new Map<string, TranslationKey>([
  ["user", "audit.entity.user"],
  ["policy_rule", "audit.entity.policy_rule"],
  ["invoice", "audit.entity.invoice"],
  ["recommendation", "audit.entity.recommendation"],
  ["agent_run", "audit.entity.agent_run"],
  ["agent_tool_call", "audit.entity.agent_tool_call"],
  ["tenant_settings", "audit.entity.tenant_settings"],
  ["document", "audit.entity.document"],
  ["data_import", "audit.entity.data_import"],
  ["task", "audit.entity.task"],
  ["customer_note", "audit.entity.customer_note"],
  ["promise", "audit.entity.promise"],
  ["call_outcome", "audit.entity.call_outcome"],
  ["tenant", "audit.entity.tenant"],
]);

const ENTITY_HREFS = new Map<string, string>([
  ["policy_rule", "/policies"],
  ["document", "/policies?tab=documents"],
  ["tenant_settings", "/settings"],
  ["user", "/settings#users"],
  ["invoice", "/disputed-invoices"],
  ["recommendation", "/queue?tab=recommendations"],
  ["task", "/queue?tab=tasks"],
  ["data_import", "/import"],
]);

const KNOWN_ACTIONS = Array.from(ACTION_LABEL_KEYS.keys());
const KNOWN_ENTITIES = Array.from(ENTITY_LABEL_KEYS.keys());

function parseAuditEntry(raw: unknown, index: number): AuditLogEntry | null {
  if (!isRecord(raw)) {
    return null;
  }

  const action = typeof raw.action === "string" ? raw.action : null;
  const entityType =
    typeof raw.entity_type === "string" ? raw.entity_type : null;
  const timestamp =
    typeof raw.created_at === "string"
      ? raw.created_at
      : typeof raw.timestamp === "string"
        ? raw.timestamp
        : null;

  if (!action || !entityType || !timestamp) {
    return null;
  }

  const actor =
    typeof raw.user_name === "string" && raw.user_name
      ? raw.user_name
      : typeof raw.actor_name === "string" && raw.actor_name
        ? raw.actor_name
        : typeof raw.user_id === "string" && raw.user_id
          ? raw.user_id
          : typeof raw.actor_id === "string" && raw.actor_id
            ? raw.actor_id
            : null;

  return {
    id: typeof raw.id === "string" ? raw.id : `audit-${index}`,
    timestamp,
    actor,
    action,
    entity_type: entityType,
    entity_id: typeof raw.entity_id === "string" ? raw.entity_id : null,
    before: isRecord(raw.before) ? raw.before : null,
    after: isRecord(raw.after) ? raw.after : null,
  };
}

function getActionCategory(action: string): Exclude<AuditCategory, "all"> {
  if (action.startsWith("auth.") || action.startsWith("user.")) {
    return "auth";
  }
  if (
    action.startsWith("agent.") ||
    action.startsWith("recommendation.")
  ) {
    return "ai";
  }
  if (
    action.startsWith("policy_rule.") ||
    action.startsWith("tenant_settings.") ||
    action.startsWith("document.") ||
    action.startsWith("demo.")
  ) {
    return "policy";
  }
  return "operations";
}

function getActionBadgeTone(action: string): BadgeTone {
  if (action.endsWith(".failed") || action.endsWith(".rejected")) {
    return "high";
  }
  if (action.startsWith("agent.")) {
    return "strategic";
  }
  if (
    action.startsWith("policy_rule.") ||
    action.startsWith("tenant_settings.") ||
    action.startsWith("user.") ||
    action.startsWith("document.") ||
    action.startsWith("data_import.")
  ) {
    return "medium";
  }
  if (
    action.startsWith("recommendation.") ||
    action.startsWith("invoice.") ||
    action.startsWith("task.") ||
    action.startsWith("customer_memory.")
  ) {
    return "low";
  }
  return "neutral";
}

function isAiAgentEvent(action: string): boolean {
  return action.startsWith("agent.") || action === "recommendation.created";
}

function getInitials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) {
    return "SY";
  }
  if (parts.length === 1) {
    return parts[0].slice(0, 2).toUpperCase();
  }
  return `${parts[0][0] ?? ""}${parts[parts.length - 1][0] ?? ""}`.toUpperCase();
}

function summarizeSnapshot(
  snapshot: Record<string, unknown>,
  other?: Record<string, unknown> | null,
): string {
  const entries = Object.entries(snapshot);
  if (entries.length === 0) {
    return "{}";
  }
  const changed = other
    ? entries.filter(
        ([k, v]) => JSON.stringify(other[k]) !== JSON.stringify(v),
      )
    : entries;
  const list = changed.length > 0 ? changed : entries;
  const formatted = list
    .map(([key, value]) => {
      const rendered =
        typeof value === "string" ? value : JSON.stringify(value);
      return `${key}: ${rendered}`;
    })
    .join(" · ");
  if (formatted.length > 160) {
    return `${formatted.slice(0, 157)}...`;
  }
  return formatted;
}

function formatAuditTimestampParts(
  value: string,
  locale: Locale,
): { date: string; time: string } {
  const parsed = parseDateTimeForDisplay(value);
  if (!parsed) {
    return { date: value, time: "" };
  }
  try {
    const date = new Intl.DateTimeFormat(locale === "ar" ? "ar-EG" : "en-US", {
      day: "numeric",
      month: locale === "ar" ? "long" : "short",
      year: "numeric",
    }).format(parsed);
    const time = new Intl.DateTimeFormat("en-GB", {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    }).format(parsed);
    return { date, time };
  } catch {
    return { date: formatDate(parsed, locale), time: "" };
  }
}

function escapeCsvCell(value: string): string {
  const escaped = value.replaceAll('"', '""');
  return `"${escaped}"`;
}

async function computeSha256Hex(content: string): Promise<string | null> {
  try {
    if (
      typeof window === "undefined" ||
      !window.crypto ||
      !window.crypto.subtle
    ) {
      return null;
    }
    const encoded = new TextEncoder().encode(content);
    const digest = await window.crypto.subtle.digest("SHA-256", encoded);
    return Array.from(new Uint8Array(digest))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
  } catch {
    return null;
  }
}

export default function AuditLogPage() {
  const { status: authStatus, user, refreshSession } = useAuth();
  const { locale, t } = useLocale();

  const isManager = user?.role === "owner" || user?.role === "finance_manager";

  const [state, setState] = useState<AuditLoadState>({ status: "loading" });
  const [actionInput, setActionInput] = useState("");
  const [entityTypeInput, setEntityTypeInput] = useState("");
  const [limitInput, setLimitInput] = useState("50");

  const [appliedFilters, setAppliedFilters] = useState({
    action: "",
    entityType: "",
    limit: "50",
  });
  const [reloadTick, setReloadTick] = useState(0);

  // Instant client-side filters & UI state
  const [searchQuery, setSearchQuery] = useState("");
  const [actorFilter, setActorFilter] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [hideLogins, setHideLogins] = useState(false);
  const [categoryFilter, setCategoryFilter] = useState<AuditCategory>("all");
  const [page, setPage] = useState(1);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [lastUpdatedTime, setLastUpdatedTime] = useState<string | null>(null);
  const [exportHashNotice, setExportHashNotice] = useState<string | null>(null);

  useEffect(() => {
    if (authStatus !== "authenticated" || !isManager) {
      return;
    }

    const controller = new AbortController();

    async function loadAuditLogs() {
      try {
        const params = new URLSearchParams();
        if (appliedFilters.action) {
          params.set("action", appliedFilters.action);
        }
        if (appliedFilters.entityType) {
          params.set("entity_type", appliedFilters.entityType);
        }
        if (appliedFilters.limit) {
          params.set("limit", appliedFilters.limit);
        }
        const query = params.toString();
        const url = query
          ? `/bff/audit-logs?${query}`
          : "/bff/audit-logs";

        const raw = await requestBffJson(url, {
          method: "GET",
          signal: controller.signal,
        });

        if (!isRecord(raw)) {
          setState({ status: "error", messageKey: "audit.error.load" });
          return;
        }

        if (raw.availability === "pending_backend") {
          setState({ status: "pending_backend" });
          return;
        }

        if (!Array.isArray(raw.items)) {
          setState({ status: "error", messageKey: "audit.error.load" });
          return;
        }

        const items = raw.items
          .map((item, idx) => parseAuditEntry(item, idx))
          .filter((item): item is AuditLogEntry => item !== null);
        setState({ status: "loaded", items });
        setLastUpdatedTime(
          new Intl.DateTimeFormat("en-GB", {
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit",
            hour12: false,
          }).format(new Date()),
        );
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
            messageKey: "audit.error.unauthorized",
          });
          return;
        }
        setState({ status: "error", messageKey: "audit.error.load" });
      }
    }

    void loadAuditLogs();
    return () => controller.abort();
  }, [appliedFilters, authStatus, isManager, refreshSession, reloadTick]);

  const loadedItems = useMemo(
    () => (state.status === "loaded" ? state.items : []),
    [state],
  );

  const actorOptions = useMemo(() => {
    const names = new Set<string>();
    for (const item of loadedItems) {
      if (item.actor) {
        names.add(item.actor);
      }
    }
    return Array.from(names).sort((a, b) => a.localeCompare(b));
  }, [loadedItems]);

  const actionSuggestions = useMemo(() => {
    const set = new Set<string>(KNOWN_ACTIONS);
    for (const item of loadedItems) {
      set.add(item.action);
    }
    return Array.from(set).sort();
  }, [loadedItems]);

  const entitySuggestions = useMemo(() => {
    const set = new Set<string>(KNOWN_ENTITIES);
    for (const item of loadedItems) {
      set.add(item.entity_type);
    }
    return Array.from(set).sort();
  }, [loadedItems]);

  const getActionLabel = useCallback(
    (action: string): string => {
      const key = ACTION_LABEL_KEYS.get(action);
      return key ? t(key) : action;
    },
    [t],
  );

  const getEntityTypeLabel = useCallback(
    (entityType: string): string => {
      const key = ENTITY_LABEL_KEYS.get(entityType);
      return key ? t(key) : entityType;
    },
    [t],
  );

  const filteredItems = useMemo(() => {
    const query = searchQuery.trim().toLocaleLowerCase();
    return loadedItems.filter((entry) => {
      if (hideLogins && entry.action === "auth.login") {
        return false;
      }
      if (
        categoryFilter !== "all" &&
        getActionCategory(entry.action) !== categoryFilter
      ) {
        return false;
      }
      if (actorFilter && entry.actor !== actorFilter) {
        return false;
      }
      if (dateFrom || dateTo) {
        const entryDay = entry.timestamp.slice(0, 10);
        if (dateFrom && entryDay < dateFrom) {
          return false;
        }
        if (dateTo && entryDay > dateTo) {
          return false;
        }
      }
      if (!query) {
        return true;
      }
      const actionLabel = getActionLabel(entry.action).toLocaleLowerCase();
      const entityLabel = getEntityTypeLabel(
        entry.entity_type,
      ).toLocaleLowerCase();
      const diffText = [
        entry.before ? JSON.stringify(entry.before) : "",
        entry.after ? JSON.stringify(entry.after) : "",
      ]
        .join(" ")
        .toLocaleLowerCase();
      return (
        entry.action.toLocaleLowerCase().includes(query) ||
        actionLabel.includes(query) ||
        entry.entity_type.toLocaleLowerCase().includes(query) ||
        entityLabel.includes(query) ||
        (entry.entity_id ?? "").toLocaleLowerCase().includes(query) ||
        (entry.actor ?? "").toLocaleLowerCase().includes(query) ||
        diffText.includes(query)
      );
    });
  }, [
    actorFilter,
    categoryFilter,
    dateFrom,
    dateTo,
    getActionLabel,
    getEntityTypeLabel,
    hideLogins,
    loadedItems,
    searchQuery,
  ]);

  const totalPages = Math.max(1, Math.ceil(filteredItems.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const pagedItems = useMemo(
    () =>
      filteredItems.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE),
    [filteredItems, safePage],
  );

  const handleApplyFilters = useCallback(
    (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      setState({ status: "loading" });
      setPage(1);
      setAppliedFilters({
        action: actionInput.trim(),
        entityType: entityTypeInput.trim(),
        limit: limitInput,
      });
    },
    [actionInput, entityTypeInput, limitInput],
  );

  const handleResetFilters = useCallback(() => {
    setActionInput("");
    setEntityTypeInput("");
    setLimitInput("50");
    setSearchQuery("");
    setActorFilter("");
    setDateFrom("");
    setDateTo("");
    setHideLogins(false);
    setCategoryFilter("all");
    setPage(1);
    setState({ status: "loading" });
    setAppliedFilters({ action: "", entityType: "", limit: "50" });
  }, []);

  const handleCopyEntityId = useCallback(async (id: string) => {
    try {
      await navigator.clipboard?.writeText(id);
      setCopiedId(id);
      window.setTimeout(() => {
        setCopiedId((curr) => (curr === id ? null : curr));
      }, 1500);
    } catch {
      // Clipboard API unavailable in restricted/test contexts
    }
  }, []);

  const handleExportCsv = useCallback(async () => {
    const header = [
      "timestamp",
      "actor",
      "action",
      "action_label",
      "entity_type",
      "entity_id",
      "before",
      "after",
    ].join(",");
    const rows = filteredItems.map((entry) =>
      [
        entry.timestamp,
        entry.actor ?? t("audit.systemActor"),
        entry.action,
        getActionLabel(entry.action),
        entry.entity_type,
        entry.entity_id ?? "",
        entry.before ? JSON.stringify(entry.before) : "",
        entry.after ? JSON.stringify(entry.after) : "",
      ]
        .map(escapeCsvCell)
        .join(","),
    );
    const body = [header, ...rows].join("\n");
    const digest = await computeSha256Hex(body);
    const csv = `\uFEFF${body}${digest ? `\n# SHA-256: ${digest}` : ""}\n`;
    if (digest) {
      setExportHashNotice(digest.slice(0, 16));
    }
    try {
      const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `tahseel-audit-log-${new Date().toISOString().slice(0, 10)}.csv`;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      URL.revokeObjectURL(url);
    } catch {
      // Download API unavailable in test DOM without createObjectURL
    }
  }, [filteredItems, getActionLabel, t]);

  const hasActiveChips = Boolean(
    appliedFilters.action ||
      appliedFilters.entityType ||
      actorFilter ||
      dateFrom ||
      dateTo ||
      hideLogins ||
      categoryFilter !== "all" ||
      searchQuery.trim(),
  );

  const canLoadMore =
    state.status === "loaded" &&
    state.items.length >= Number(appliedFilters.limit) &&
    Number(appliedFilters.limit) < 500;

  return (
    <CustomerPageFrame
      title="navigation.auditLog"
      subtitle="pageSubtitle.audit"
      authRequiredMessage="audit.authRequired"
    >
      <div className="audit-workspace">
        {!isManager ? (
          <section className="le-card">
            <div className="le-card-body">
              <p className="workspace-notice-error" role="alert">
                {t("audit.noPermission")}
              </p>
            </div>
          </section>
        ) : (
          <>
            <section className="ds-toolbar-card disputed-toolbar-stack no-print">
              <div className="policies-pill-group">
                {(
                  [
                    "all",
                    "policy",
                    "operations",
                    "ai",
                    "auth",
                  ] as readonly AuditCategory[]
                ).map((cat) => (
                  <button
                    key={cat}
                    type="button"
                    className="disputed-pill-btn"
                    aria-pressed={categoryFilter === cat}
                    onClick={() => {
                      setCategoryFilter(cat);
                      setPage(1);
                    }}
                  >
                    {t(`audit.filters.category.${cat}` as TranslationKey)}
                  </button>
                ))}
                <button
                  type="button"
                  className="disputed-pill-btn"
                  aria-pressed={hideLogins}
                  onClick={() => {
                    setHideLogins((current) => !current);
                    setPage(1);
                  }}
                >
                  {t("audit.filters.hideLogins")}
                </button>
              </div>

              <form
                className="audit-toolbar-grid"
                aria-label={t("audit.filters.label")}
                onSubmit={handleApplyFilters}
              >
                <label className="audit-search-label">
                  <span>{t("audit.filters.search")}</span>
                  <input
                    type="search"
                    placeholder={t("audit.filters.searchPlaceholder")}
                    value={searchQuery}
                    onChange={(event) => {
                      setSearchQuery(event.target.value);
                      setPage(1);
                    }}
                  />
                </label>

                <label>
                  <span>{t("audit.filters.action")}</span>
                  <input
                    type="text"
                    list="audit-actions-list"
                    placeholder={t("audit.filters.actionPlaceholder")}
                    value={actionInput}
                    onChange={(event) => setActionInput(event.target.value)}
                  />
                </label>

                <label>
                  <span>{t("audit.filters.entityType")}</span>
                  <input
                    type="text"
                    list="audit-entities-list"
                    placeholder={t("audit.filters.entityTypePlaceholder")}
                    value={entityTypeInput}
                    onChange={(event) => setEntityTypeInput(event.target.value)}
                  />
                </label>

                <label>
                  <span>{t("audit.filters.actor")}</span>
                  <select
                    value={actorFilter}
                    onChange={(event) => {
                      setActorFilter(event.target.value);
                      setPage(1);
                    }}
                  >
                    <option value="">{t("audit.filters.actorAll")}</option>
                    {actorOptions.map((actor) => (
                      <option key={actor} value={actor}>
                        {actor}
                      </option>
                    ))}
                  </select>
                </label>

                <label>
                  <span>{t("audit.filters.dateFrom")}</span>
                  <input
                    type="date"
                    lang={locale === "ar" ? "ar" : "en"}
                    value={dateFrom}
                    onChange={(event) => {
                      setDateFrom(event.target.value);
                      setPage(1);
                    }}
                  />
                </label>

                <label>
                  <span>{t("audit.filters.dateTo")}</span>
                  <input
                    type="date"
                    lang={locale === "ar" ? "ar" : "en"}
                    value={dateTo}
                    onChange={(event) => {
                      setDateTo(event.target.value);
                      setPage(1);
                    }}
                  />
                </label>

                <label>
                  <span>{t("audit.filters.limit")}</span>
                  <select
                    value={limitInput}
                    onChange={(event) => setLimitInput(event.target.value)}
                  >
                    <option value="50">{formatNumber(50, locale)}</option>
                    <option value="100">{formatNumber(100, locale)}</option>
                    <option value="250">{formatNumber(250, locale)}</option>
                    <option value="500">{formatNumber(500, locale)}</option>
                  </select>
                </label>

                <div className="workspace-actions">
                  <button type="submit">{t("audit.filters.apply")}</button>
                  <button
                    type="button"
                    className="settings-reset-link"
                    onClick={handleResetFilters}
                  >
                    {t("audit.filters.reset")}
                  </button>
                </div>
              </form>

              <datalist id="audit-actions-list">
                {actionSuggestions.map((act) => (
                  <option
                    key={act}
                    value={act}
                    label={getActionLabel(act)}
                  />
                ))}
              </datalist>
              <datalist id="audit-entities-list">
                {entitySuggestions.map((ent) => (
                  <option
                    key={ent}
                    value={ent}
                    label={getEntityTypeLabel(ent)}
                  />
                ))}
              </datalist>

              {hasActiveChips && (
                <div className="audit-active-chips">
                  {appliedFilters.action && (
                    <button
                      type="button"
                      className="audit-active-chip"
                      onClick={() => {
                        setActionInput("");
                        setState({ status: "loading" });
                        setAppliedFilters((curr) => ({ ...curr, action: "" }));
                      }}
                    >
                      <span>
                        {t("audit.filters.action")}: {appliedFilters.action} ×
                      </span>
                    </button>
                  )}
                  {appliedFilters.entityType && (
                    <button
                      type="button"
                      className="audit-active-chip"
                      onClick={() => {
                        setEntityTypeInput("");
                        setState({ status: "loading" });
                        setAppliedFilters((curr) => ({
                          ...curr,
                          entityType: "",
                        }));
                      }}
                    >
                      <span>
                        {t("audit.filters.entityType")}:{" "}
                        {appliedFilters.entityType} ×
                      </span>
                    </button>
                  )}
                  {actorFilter && (
                    <button
                      type="button"
                      className="audit-active-chip"
                      onClick={() => setActorFilter("")}
                    >
                      <span>
                        {t("audit.filters.actor")}: {actorFilter} ×
                      </span>
                    </button>
                  )}
                </div>
              )}
            </section>

            {state.status === "loaded" && (
              <div className="audit-meta-bar no-print">
                <div className="audit-meta-info">
                  <strong>
                    {t("audit.toolbar.loadedCount")
                      .replace(
                        "{shown}",
                        formatNumber(filteredItems.length, locale),
                      )
                      .replace(
                        "{loaded}",
                        formatNumber(state.items.length, locale),
                      )}
                  </strong>
                  {lastUpdatedTime && (
                    <span>
                      {t("audit.toolbar.lastRefreshed").replace("{time}", "")}{" "}
                      <bdi dir="ltr">{lastUpdatedTime}</bdi>
                    </span>
                  )}
                  {exportHashNotice && (
                    <span className="workspace-cell-meta">
                      {t("audit.toolbar.exportHash")}{" "}
                      <bdi dir="ltr" className="workspace-code">
                        {exportHashNotice}…
                      </bdi>
                    </span>
                  )}
                </div>
                <div className="workspace-actions">
                  <button
                    type="button"
                    className="le-btn-secondary le-btn-sm"
                    onClick={() => {
                      setState({ status: "loading" });
                      setReloadTick((tick) => tick + 1);
                    }}
                  >
                    {t("audit.toolbar.refresh")}
                  </button>
                  <button
                    type="button"
                    className="le-btn-secondary le-btn-sm"
                    disabled={filteredItems.length === 0}
                    onClick={() => void handleExportCsv()}
                  >
                    {t("audit.toolbar.exportCsv")}
                  </button>
                  <button
                    type="button"
                    className="le-btn-secondary le-btn-sm"
                    onClick={() => window.print?.()}
                  >
                    {t("audit.toolbar.printPdf")}
                  </button>
                </div>
              </div>
            )}

            {state.status === "loading" && (
              <section className="le-card" role="status" aria-live="polite">
                <div className="le-card-body">
                  <p className="workspace-subtle">{t("audit.loading")}</p>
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
                    <button
                      type="button"
                      onClick={() => {
                        setState({ status: "loading" });
                        setReloadTick((tick) => tick + 1);
                      }}
                    >
                      {t("audit.retry")}
                    </button>
                  </div>
                </div>
              </section>
            )}

            {state.status === "pending_backend" && (
              <section className="le-card">
                <div className="le-card-body">
                  <div className="workspace-notice" role="status">
                    <h2>{t("audit.pendingBackend.title")}</h2>
                    <p>{t("audit.pendingBackend.body")}</p>
                  </div>
                </div>
              </section>
            )}

            {state.status === "loaded" && (
              <section className="le-card">
                {filteredItems.length === 0 ? (
                  <div className="le-card-body">
                    <p className="workspace-notice">{t("audit.empty")}</p>
                  </div>
                ) : (
                  <>
                    <div
                      className="workspace-table-scroll audit-table-scroll"
                      tabIndex={0}
                    >
                      <table
                        className="le-data-table audit-table"
                        aria-label={t("audit.table.label")}
                      >
                        <thead>
                          <tr>
                            <th scope="col" className="audit-col-time">
                              {t("audit.column.timestamp")}
                            </th>
                            <th scope="col" className="audit-col-actor">
                              {t("audit.column.actor")}
                            </th>
                            <th scope="col" className="audit-col-action">
                              {t("audit.column.action")}
                            </th>
                            <th scope="col" className="audit-col-entity">
                              {t("audit.column.entityType")} /{" "}
                              {t("audit.column.entityId")}
                            </th>
                            <th scope="col" className="audit-col-diff">
                              {t("audit.column.summary")}
                            </th>
                          </tr>
                        </thead>
                        <tbody>
                          {pagedItems.map((entry) => {
                            const actorName =
                              entry.actor ?? t("audit.systemActor");
                            const ts = formatAuditTimestampParts(
                              entry.timestamp,
                              locale,
                            );
                            const isAi = isAiAgentEvent(entry.action);
                            const isLogin = entry.action === "auth.login";
                            const entityHref = ENTITY_HREFS.get(
                              entry.entity_type,
                            );
                            const shortId =
                              entry.entity_id && entry.entity_id.length > 14
                                ? `${entry.entity_id.slice(0, 8)}…`
                                : entry.entity_id;
                            const loginRole =
                              entry.after &&
                              typeof entry.after.role === "string"
                                ? entry.after.role
                                : null;

                            return (
                              <tr key={entry.id}>
                                <td>
                                  <div className="workspace-cell-stack">
                                    <bdi>{ts.date}</bdi>
                                    {ts.time && (
                                      <span className="workspace-cell-meta">
                                        <bdi dir="ltr">{ts.time}</bdi>
                                      </span>
                                    )}
                                  </div>
                                </td>
                                <td>
                                  <div className="audit-actor-cell">
                                    <span
                                      className="audit-avatar"
                                      aria-hidden="true"
                                    >
                                      {getInitials(actorName)}
                                    </span>
                                    <div className="audit-actor-meta">
                                      {isAi && (
                                        <span className="audit-ai-tag">
                                          {t("audit.aiBadge")} ·{" "}
                                          {t("audit.onBehalfOf")}
                                        </span>
                                      )}
                                      <span className="audit-actor-name">
                                        {actorName}
                                      </span>
                                    </div>
                                  </div>
                                </td>
                                <td>
                                  <div className="workspace-cell-stack">
                                    <div>
                                      <StatusBadge
                                        tone={getActionBadgeTone(entry.action)}
                                      >
                                        {getActionLabel(entry.action)}
                                      </StatusBadge>
                                    </div>
                                    <span
                                      className="audit-tech-code"
                                      dir="ltr"
                                    >
                                      {entry.action}
                                    </span>
                                  </div>
                                </td>
                                <td>
                                  <div className="workspace-cell-stack">
                                    <span>
                                      {getEntityTypeLabel(entry.entity_type)}
                                    </span>
                                    {entry.entity_id && (
                                      <div className="audit-entity-id-row">
                                        <span
                                          className="workspace-code"
                                          dir="ltr"
                                          title={entry.entity_id}
                                        >
                                          {shortId}
                                        </span>
                                        <button
                                          type="button"
                                          className="audit-copy-btn no-print"
                                          onClick={() =>
                                            void handleCopyEntityId(
                                              entry.entity_id!,
                                            )
                                          }
                                        >
                                          {copiedId === entry.entity_id
                                            ? t("audit.copied")
                                            : t("audit.copyId")}
                                        </button>
                                      </div>
                                    )}
                                    {entityHref && (
                                      <Link
                                        href={entityHref}
                                        className="policies-doc-link no-print"
                                      >
                                        {t("audit.openSection")}
                                      </Link>
                                    )}
                                  </div>
                                </td>
                                <td>
                                  <div className="audit-diff-stack">
                                    {isLogin ? (
                                      <div className="audit-diff-session">
                                        <span>
                                          {loginRole
                                            ? t("audit.loginSuccess").replace(
                                                "{role}",
                                                loginRole,
                                              )
                                            : getActionLabel(entry.action)}
                                        </span>
                                      </div>
                                    ) : (
                                      <>
                                        {entry.before && (
                                          <div className="audit-diff-before">
                                            <strong>
                                              {t("audit.beforeLabel")}
                                            </strong>
                                            <span dir="auto">
                                              {summarizeSnapshot(
                                                entry.before,
                                                entry.after,
                                              )}
                                            </span>
                                          </div>
                                        )}
                                        {entry.after && (
                                          <div className="audit-diff-after">
                                            <strong>
                                              {t("audit.afterLabel")}
                                            </strong>
                                            <span dir="auto">
                                              {summarizeSnapshot(
                                                entry.after,
                                                entry.before,
                                              )}
                                            </span>
                                          </div>
                                        )}
                                        {!entry.before && !entry.after && (
                                          <span className="workspace-subtle">
                                            {t("audit.noDiff")}
                                          </span>
                                        )}
                                      </>
                                    )}
                                    {(entry.before || entry.after) && (
                                      <details className="audit-json-details no-print">
                                        <summary>
                                          {t("audit.expandDetails")}
                                        </summary>
                                        <pre
                                          className="audit-json-pre"
                                          dir="ltr"
                                        >
                                          {JSON.stringify(
                                            {
                                              before: entry.before,
                                              after: entry.after,
                                            },
                                            null,
                                            2,
                                          )}
                                        </pre>
                                      </details>
                                    )}
                                  </div>
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>

                    {(filteredItems.length > PAGE_SIZE || canLoadMore) && (
                      <div className="le-table-footer policies-footer-bar no-print">
                        <PaginationControls
                          totalItems={filteredItems.length}
                          currentPage={safePage}
                          pageSize={PAGE_SIZE}
                          onPageChange={setPage}
                        />
                        {canLoadMore && (
                          <button
                            type="button"
                            className="le-btn-secondary le-btn-sm"
                            onClick={() => {
                              const nextLimit = Math.min(
                                500,
                                Number(appliedFilters.limit) + 50,
                              );
                              setLimitInput(String(nextLimit));
                              setState({ status: "loading" });
                              setAppliedFilters((curr) => ({
                                ...curr,
                                limit: String(nextLimit),
                              }));
                            }}
                          >
                            {t("audit.toolbar.loadMore").replace(
                              "{next}",
                              formatNumber(
                                Math.min(
                                  500,
                                  Number(appliedFilters.limit) + 50,
                                ),
                                locale,
                              ),
                            )}
                          </button>
                        )}
                      </div>
                    )}
                  </>
                )}
              </section>
            )}
          </>
        )}
      </div>
    </CustomerPageFrame>
  );
}
