"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";

import { useAuth } from "../components/auth-provider";
import { CustomerPageFrame } from "../customers/customer-page-frame";
import type { TranslationKey } from "../i18n/dictionaries";
import { formatDateTime, formatNumber } from "../i18n/formatters";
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

function summarizeSnapshot(snapshot: Record<string, unknown>): string {
  const entries = Object.entries(snapshot);
  if (entries.length === 0) {
    return "{}";
  }
  return entries
    .map(([key, value]) => {
      const rendered =
        typeof value === "string" ? value : JSON.stringify(value);
      return `${key}: ${rendered}`;
    })
    .join(", ");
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

  const handleApplyFilters = useCallback(
    (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      setState({ status: "loading" });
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
    setState({ status: "loading" });
    setAppliedFilters({ action: "", entityType: "", limit: "50" });
  }, []);

  function displayTimestamp(value: string): string {
    const parsed = parseDateTimeForDisplay(value);
    return parsed ? formatDateTime(parsed, locale) : value;
  }

  return (
    <CustomerPageFrame
      title="navigation.auditLog"
      authRequiredMessage="audit.authRequired"
    >
      <div className="workspace-page">
        {!isManager ? (
          <section className="workspace-panel">
            <p className="workspace-notice-error" role="alert">
              {t("audit.noPermission")}
            </p>
          </section>
        ) : (
          <>
            <p className="workspace-subtle">{t("audit.description")}</p>

            <section className="workspace-panel">
              <form
                className="workspace-toolbar"
                aria-label={t("audit.filters.label")}
                onSubmit={handleApplyFilters}
              >
                <label>
                  <span>{t("audit.filters.action")}</span>
                  <input
                    type="text"
                    placeholder={t("audit.filters.actionPlaceholder")}
                    value={actionInput}
                    onChange={(event) => setActionInput(event.target.value)}
                  />
                </label>
                <label>
                  <span>{t("audit.filters.entityType")}</span>
                  <input
                    type="text"
                    placeholder={t("audit.filters.entityTypePlaceholder")}
                    value={entityTypeInput}
                    onChange={(event) => setEntityTypeInput(event.target.value)}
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
                  </select>
                </label>
                <button type="submit">{t("audit.filters.apply")}</button>
                <button
                  type="button"
                  className="workspace-btn-secondary"
                  onClick={handleResetFilters}
                >
                  {t("audit.filters.reset")}
                </button>
              </form>
            </section>

            {state.status === "loading" && (
              <section
                className="workspace-panel"
                role="status"
                aria-live="polite"
              >
                <p>{t("audit.loading")}</p>
              </section>
            )}

            {state.status === "error" && (
              <section className="workspace-panel">
                <p className="workspace-notice-error" role="alert">
                  {t(state.messageKey)}
                </p>
                <button
                  type="button"
                  onClick={() => {
                    setState({ status: "loading" });
                    setReloadTick((tick) => tick + 1);
                  }}
                >
                  {t("audit.retry")}
                </button>
              </section>
            )}

            {state.status === "pending_backend" && (
              <section className="workspace-panel">
                <div className="workspace-notice" role="status">
                  <h2>{t("audit.pendingBackend.title")}</h2>
                  <p>{t("audit.pendingBackend.body")}</p>
                </div>
              </section>
            )}

            {state.status === "loaded" && (
              <section className="workspace-panel">
                {state.items.length === 0 ? (
                  <p className="workspace-notice">{t("audit.empty")}</p>
                ) : (
                  <div className="workspace-table-scroll">
                    <table
                      className="workspace-table"
                      aria-label={t("audit.table.label")}
                    >
                      <thead>
                        <tr>
                          <th scope="col">{t("audit.column.timestamp")}</th>
                          <th scope="col">{t("audit.column.actor")}</th>
                          <th scope="col">{t("audit.column.action")}</th>
                          <th scope="col">{t("audit.column.entityType")}</th>
                          <th scope="col">{t("audit.column.entityId")}</th>
                          <th scope="col">{t("audit.column.summary")}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {state.items.map((entry) => (
                          <tr key={entry.id}>
                            <td>{displayTimestamp(entry.timestamp)}</td>
                            <td>{entry.actor ?? t("audit.systemActor")}</td>
                            <td>
                              <span className="workspace-badge workspace-badge-info">
                                {entry.action}
                              </span>
                            </td>
                            <td>{entry.entity_type}</td>
                            <td>
                              {entry.entity_id ? (
                                <span className="workspace-code" dir="ltr">
                                  {entry.entity_id}
                                </span>
                              ) : (
                                "—"
                              )}
                            </td>
                            <td>
                              <div className="workspace-diff-list">
                                {entry.before && (
                                  <span>
                                    <strong>{t("audit.beforeLabel")}</strong>{" "}
                                    <span className="workspace-code" dir="ltr">
                                      {summarizeSnapshot(entry.before)}
                                    </span>
                                  </span>
                                )}
                                {entry.after && (
                                  <span>
                                    <strong>{t("audit.afterLabel")}</strong>{" "}
                                    <span className="workspace-code" dir="ltr">
                                      {summarizeSnapshot(entry.after)}
                                    </span>
                                  </span>
                                )}
                                {!entry.before && !entry.after && (
                                  <span className="workspace-subtle">
                                    {t("audit.noDiff")}
                                  </span>
                                )}
                              </div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            )}
          </>
        )}
      </div>
    </CustomerPageFrame>
  );
}
