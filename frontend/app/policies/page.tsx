"use client";

import {
  Fragment,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";

import { useAuth } from "../components/auth-provider";
import { CustomerPageFrame } from "../customers/customer-page-frame";
import type { TranslationKey } from "../i18n/dictionaries";
import { formatDate, formatNumber } from "../i18n/formatters";
import { useLocale } from "../i18n/locale-provider";
import {
  BffApiError,
  isRecord,
  parseDateTimeForDisplay,
  parseIsoDateForDisplay,
  readCsrfToken,
  requestBffJson,
} from "../lib/bff-client";

const DOCUMENT_TYPES = [
  "credit_policy",
  "collection_policy",
  "payment_terms",
  "template",
  "contract",
  "other",
] as const;

type PolicyDocumentType = (typeof DOCUMENT_TYPES)[number];

const RULE_TYPES = [
  "escalation",
  "grace_period",
  "limit",
  "review_required",
] as const;

type PolicyRuleType = (typeof RULE_TYPES)[number];

type PolicyDocument = {
  id: string;
  tenant_id: string;
  name: string;
  type: PolicyDocumentType;
  effective_date: string | null;
  chunk_count: number;
  created_at: string | null;
};

type PolicyRule = {
  id: string;
  tenant_id: string;
  name: string;
  rule_type: PolicyRuleType;
  condition: Record<string, unknown>;
  outcome: Record<string, unknown>;
  source_document_id: string;
  source_section: string;
  confirmed_by: string | null;
  confirmed_at: string | null;
  active: boolean;
};

type LoadState =
  | { status: "loading" }
  | { status: "loaded"; documents: PolicyDocument[]; rules: PolicyRule[] }
  | { status: "error"; messageKey: TranslationKey };

const docTypeKeys: Record<PolicyDocumentType, TranslationKey> = {
  credit_policy: "policies.docType.credit_policy",
  collection_policy: "policies.docType.collection_policy",
  payment_terms: "policies.docType.payment_terms",
  template: "policies.docType.template",
  contract: "policies.docType.contract",
  other: "policies.docType.other",
};

const ruleTypeKeys: Record<PolicyRuleType, TranslationKey> = {
  escalation: "policies.rules.type.escalation",
  grace_period: "policies.rules.type.grace_period",
  limit: "policies.rules.type.limit",
  review_required: "policies.rules.type.review_required",
};

function isDocumentType(value: unknown): value is PolicyDocumentType {
  return (
    typeof value === "string" &&
    (DOCUMENT_TYPES as readonly string[]).includes(value)
  );
}

function isRuleType(value: unknown): value is PolicyRuleType {
  return (
    typeof value === "string" &&
    (RULE_TYPES as readonly string[]).includes(value)
  );
}

function parsePolicyDocument(value: unknown): PolicyDocument | null {
  if (
    !isRecord(value) ||
    typeof value.id !== "string" ||
    typeof value.tenant_id !== "string" ||
    typeof value.name !== "string" ||
    !isDocumentType(value.type) ||
    typeof value.chunk_count !== "number"
  ) {
    return null;
  }

  return {
    id: value.id,
    tenant_id: value.tenant_id,
    name: value.name,
    type: value.type,
    effective_date:
      typeof value.effective_date === "string" ? value.effective_date : null,
    chunk_count: value.chunk_count,
    created_at: typeof value.created_at === "string" ? value.created_at : null,
  };
}

function parsePolicyRule(value: unknown): PolicyRule | null {
  if (
    !isRecord(value) ||
    typeof value.id !== "string" ||
    typeof value.tenant_id !== "string" ||
    typeof value.name !== "string" ||
    !isRuleType(value.rule_type) ||
    !isRecord(value.condition) ||
    !isRecord(value.outcome) ||
    typeof value.source_document_id !== "string" ||
    typeof value.source_section !== "string" ||
    typeof value.active !== "boolean"
  ) {
    return null;
  }

  return {
    id: value.id,
    tenant_id: value.tenant_id,
    name: value.name,
    rule_type: value.rule_type,
    condition: value.condition,
    outcome: value.outcome,
    source_document_id: value.source_document_id,
    source_section: value.source_section,
    confirmed_by:
      typeof value.confirmed_by === "string" ? value.confirmed_by : null,
    confirmed_at:
      typeof value.confirmed_at === "string" ? value.confirmed_at : null,
    active: value.active,
  };
}

function renderTokenWithBreaks(text: string) {
  const parts = text.split("_");
  if (parts.length <= 1) {
    return text;
  }
  return parts.map((part, index) => (
    <Fragment key={`${index}-${part}`}>
      {part}
      {index < parts.length - 1 && (
        <>
          _
          <wbr />
        </>
      )}
    </Fragment>
  ));
}

function renderRuleEntries(obj: Record<string, unknown>) {
  const entries = Object.entries(obj);
  if (entries.length === 0) {
    return <span className="policy-kv-pill" dir="ltr">{"{}"}</span>;
  }
  return (
    <span className="policy-kv-list">
      {entries.map(([key, val]) => {
        const displayValue =
          typeof val === "string" ? val : (JSON.stringify(val) ?? "null");
        return (
          <span key={key} className="policy-kv-pill" dir="ltr">
            {renderTokenWithBreaks(key)}:{" "}
            {renderTokenWithBreaks(displayValue)}
          </span>
        );
      })}
    </span>
  );
}

function uploadErrorKey(error: unknown): TranslationKey {
  if (error instanceof BffApiError) {
    if (error.code === "csrf_invalid") {
      return "policies.error.csrf";
    }
    if (error.status === 401) {
      return "policies.error.unauthorized";
    }
    if (error.status === 409) {
      return "policies.documents.error.duplicate";
    }
    if (error.status === 413) {
      return "policies.documents.error.tooLarge";
    }
    if (error.status === 415) {
      return "policies.documents.error.unsupported";
    }
    if (error.status === 422) {
      return "policies.documents.error.invalid";
    }
    if (error.status === 502 || error.status === 503 || error.status === null) {
      return "policies.documents.error.unavailable";
    }
  }
  return "policies.documents.error.generic";
}

function ruleErrorKey(error: unknown): TranslationKey {
  if (error instanceof BffApiError) {
    if (error.code === "csrf_invalid") {
      return "policies.error.csrf";
    }
    if (error.status === 401) {
      return "policies.error.unauthorized";
    }
    if (error.status === 404) {
      return "policies.rules.error.notFound";
    }
  }
  return "policies.rules.error.generic";
}

export default function PoliciesPage() {
  const { status: authStatus, user, refreshSession } = useAuth();
  const { locale, t } = useLocale();

  const isManager = user?.role === "owner" || user?.role === "finance_manager";
  const [state, setState] = useState<LoadState>({ status: "loading" });
  const [reloadTick, setReloadTick] = useState(0);

  // Document upload form state
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [docType, setDocType] = useState<PolicyDocumentType>("collection_policy");
  const [effectiveDate, setEffectiveDate] = useState("");
  const [isUploading, setIsUploading] = useState(false);
  const [uploadError, setUploadError] = useState<TranslationKey | null>(null);
  const [uploadSuccess, setUploadSuccess] = useState<{
    name: string;
    count: number;
  } | null>(null);

  // Rule create / edit form state
  const [editingRuleId, setEditingRuleId] = useState<string | null>(null);
  const [ruleName, setRuleName] = useState("");
  const [ruleType, setRuleType] = useState<PolicyRuleType>("escalation");
  const [sourceDocumentId, setSourceDocumentId] = useState("");
  const [sourceSection, setSourceSection] = useState("");
  const [conditionText, setConditionText] = useState(
    '{"days_overdue_gte": 60}',
  );
  const [outcomeText, setOutcomeText] = useState(
    '{"action": "ESCALATE_TO_MANAGER"}',
  );
  const [isSavingRule, setIsSavingRule] = useState(false);
  const [busyRuleId, setBusyRuleId] = useState<string | null>(null);
  const [ruleError, setRuleError] = useState<TranslationKey | null>(null);
  const [ruleSuccess, setRuleSuccess] = useState<TranslationKey | null>(null);

  useEffect(() => {
    if (authStatus !== "authenticated" || !isManager) {
      return;
    }

    const controller = new AbortController();

    async function loadData() {
      try {
        const [docsRaw, rulesRaw] = await Promise.all([
          requestBffJson("/bff/documents", {
            method: "GET",
            signal: controller.signal,
          }),
          requestBffJson("/bff/policy-rules", {
            method: "GET",
            signal: controller.signal,
          }),
        ]);

        if (!Array.isArray(docsRaw) || !Array.isArray(rulesRaw)) {
          setState({ status: "error", messageKey: "policies.error.load" });
          return;
        }

        const documents = docsRaw
          .map(parsePolicyDocument)
          .filter((doc): doc is PolicyDocument => doc !== null);
        const rules = rulesRaw
          .map(parsePolicyRule)
          .filter((rule): rule is PolicyRule => rule !== null);

        setState({ status: "loaded", documents, rules });
        setSourceDocumentId((current) =>
          current || documents[0]?.id || "",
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
            messageKey: "policies.error.unauthorized",
          });
          return;
        }
        setState({ status: "error", messageKey: "policies.error.load" });
      }
    }

    void loadData();
    return () => controller.abort();
  }, [authStatus, isManager, refreshSession, reloadTick]);

  const docNameById = useMemo(() => {
    const map = new Map<string, string>();
    if (state.status === "loaded") {
      for (const doc of state.documents) {
        map.set(doc.id, doc.name);
      }
    }
    return map;
  }, [state]);

  const resetRuleForm = useCallback(
    (fallbackDocId = "") => {
      setEditingRuleId(null);
      setRuleName("");
      setRuleType("escalation");
      setSourceDocumentId(fallbackDocId);
      setSourceSection("");
      setConditionText('{"days_overdue_gte": 60}');
      setOutcomeText('{"action": "ESCALATE_TO_MANAGER"}');
    },
    [],
  );

  const handleUploadSubmit = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      setUploadError(null);
      setUploadSuccess(null);

      if (!selectedFile) {
        setUploadError("policies.documents.error.fileRequired");
        return;
      }

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setUploadError("policies.error.csrf");
        return;
      }

      const form = new FormData();
      form.append("file", selectedFile, selectedFile.name);
      form.append("document_type", docType);
      if (effectiveDate.trim()) {
        form.append("effective_date", effectiveDate.trim());
      }

      setIsUploading(true);
      try {
        const raw = await requestBffJson("/bff/documents", {
          method: "POST",
          headers: {
            "X-CSRF-Token": csrfToken,
          },
          body: form,
        });
        const uploaded = parsePolicyDocument(raw);
        if (!uploaded) {
          setUploadError("policies.documents.error.generic");
          return;
        }

        setState((prev) =>
          prev.status === "loaded"
            ? {
                ...prev,
                documents: [uploaded, ...prev.documents],
              }
            : prev,
        );
        setSourceDocumentId((current) => current || uploaded.id);
        setUploadSuccess({ name: uploaded.name, count: uploaded.chunk_count });
        setSelectedFile(null);
        setEffectiveDate("");
        if (fileInputRef.current) {
          fileInputRef.current.value = "";
        }
      } catch (error) {
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
        setUploadError(uploadErrorKey(error));
      } finally {
        setIsUploading(false);
      }
    },
    [docType, effectiveDate, refreshSession, selectedFile],
  );

  const handleRuleSubmit = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      setRuleError(null);
      setRuleSuccess(null);

      const trimmedName = ruleName.trim();
      const trimmedSection = sourceSection.trim();
      if (!trimmedName || !sourceDocumentId || !trimmedSection) {
        setRuleError("policies.rules.error.required");
        return;
      }

      let parsedCondition: unknown;
      let parsedOutcome: unknown;
      try {
        parsedCondition = JSON.parse(conditionText);
        parsedOutcome = JSON.parse(outcomeText);
      } catch {
        setRuleError("policies.rules.error.invalidJson");
        return;
      }

      if (!isRecord(parsedCondition) || !isRecord(parsedOutcome)) {
        setRuleError("policies.rules.error.invalidJson");
        return;
      }

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setRuleError("policies.error.csrf");
        return;
      }

      setIsSavingRule(true);
      try {
        const payload = {
          name: trimmedName,
          rule_type: ruleType,
          condition: parsedCondition,
          outcome: parsedOutcome,
          source_document_id: sourceDocumentId,
          source_section: trimmedSection,
        };

        const raw = editingRuleId
          ? await requestBffJson(`/bff/policy-rules/${editingRuleId}`, {
              method: "PATCH",
              headers: {
                "Content-Type": "application/json",
                "X-CSRF-Token": csrfToken,
              },
              body: JSON.stringify(payload),
            })
          : await requestBffJson("/bff/policy-rules", {
              method: "POST",
              headers: {
                "Content-Type": "application/json",
                "X-CSRF-Token": csrfToken,
              },
              body: JSON.stringify(payload),
            });

        const saved = parsePolicyRule(raw);
        if (!saved) {
          setRuleError("policies.rules.error.generic");
          return;
        }

        setState((prev) => {
          if (prev.status !== "loaded") {
            return prev;
          }
          const exists = prev.rules.some((item) => item.id === saved.id);
          return {
            ...prev,
            rules: exists
              ? prev.rules.map((item) => (item.id === saved.id ? saved : item))
              : [saved, ...prev.rules],
          };
        });

        setRuleSuccess(
          editingRuleId
            ? "policies.rules.success.updated"
            : "policies.rules.success.created",
        );
        resetRuleForm(sourceDocumentId);
      } catch (error) {
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
        setRuleError(ruleErrorKey(error));
      } finally {
        setIsSavingRule(false);
      }
    },
    [
      conditionText,
      editingRuleId,
      outcomeText,
      refreshSession,
      resetRuleForm,
      ruleName,
      ruleType,
      sourceDocumentId,
      sourceSection,
    ],
  );

  const handleConfirmRule = useCallback(
    async (ruleId: string) => {
      setRuleError(null);
      setRuleSuccess(null);

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setRuleError("policies.error.csrf");
        return;
      }

      setBusyRuleId(ruleId);
      try {
        const raw = await requestBffJson(`/bff/policy-rules/${ruleId}/confirm`, {
          method: "POST",
          headers: {
            "X-CSRF-Token": csrfToken,
          },
        });
        const confirmed = parsePolicyRule(raw);
        if (!confirmed) {
          setRuleError("policies.rules.error.generic");
          return;
        }

        setState((prev) =>
          prev.status === "loaded"
            ? {
                ...prev,
                rules: prev.rules.map((item) =>
                  item.id === confirmed.id ? confirmed : item,
                ),
              }
            : prev,
        );
        setRuleSuccess("policies.rules.success.confirmed");
      } catch (error) {
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
        setRuleError(ruleErrorKey(error));
      } finally {
        setBusyRuleId(null);
      }
    },
    [refreshSession],
  );

  const handleDeactivateRule = useCallback(
    async (ruleId: string) => {
      setRuleError(null);
      setRuleSuccess(null);

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setRuleError("policies.error.csrf");
        return;
      }

      setBusyRuleId(ruleId);
      try {
        const raw = await requestBffJson(`/bff/policy-rules/${ruleId}`, {
          method: "PATCH",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
          },
          body: JSON.stringify({ active: false }),
        });
        const updated = parsePolicyRule(raw);
        if (!updated) {
          setRuleError("policies.rules.error.generic");
          return;
        }

        setState((prev) =>
          prev.status === "loaded"
            ? {
                ...prev,
                rules: prev.rules.map((item) =>
                  item.id === updated.id ? updated : item,
                ),
              }
            : prev,
        );
        setRuleSuccess("policies.rules.success.deactivated");
      } catch (error) {
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
        setRuleError(ruleErrorKey(error));
      } finally {
        setBusyRuleId(null);
      }
    },
    [refreshSession],
  );

  function startEditRule(rule: PolicyRule) {
    setRuleError(null);
    setRuleSuccess(null);
    setEditingRuleId(rule.id);
    setRuleName(rule.name);
    setRuleType(rule.rule_type);
    setSourceDocumentId(rule.source_document_id);
    setSourceSection(rule.source_section);
    setConditionText(JSON.stringify(rule.condition, null, 2));
    setOutcomeText(JSON.stringify(rule.outcome, null, 2));
  }

  function displayDate(value: string | null): string {
    if (!value) {
      return t("policies.documents.notSet");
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
      title="navigation.policies"
      authRequiredMessage="policies.authRequired"
    >
      <div className="workspace-page">
        {!isManager ? (
          <section className="workspace-panel">
            <p className="workspace-notice-error" role="alert">
              {t("policies.noPermission")}
            </p>
          </section>
        ) : state.status === "loading" ? (
          <section className="workspace-panel" role="status" aria-live="polite">
            <p>{t("policies.loading")}</p>
          </section>
        ) : state.status === "error" ? (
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
              {t("policies.retry")}
            </button>
          </section>
        ) : (
          <>
            <section className="workspace-panel">
              <h2>{t("policies.documents.title")}</h2>
              <p className="workspace-subtle">
                {t("policies.documents.description")}
              </p>

              {uploadSuccess && (
                <div className="workspace-notice-success" role="status">
                  {t("policies.documents.uploadSuccess")
                    .replace("{name}", uploadSuccess.name)
                    .replace("{count}", formatNumber(uploadSuccess.count, locale))}
                </div>
              )}

              {uploadError && (
                <div className="workspace-notice-error" role="alert">
                  {t(uploadError)}
                </div>
              )}

              <form
                className="workspace-form"
                onSubmit={handleUploadSubmit}
                aria-busy={isUploading}
              >
                <h3>{t("policies.documents.uploadTitle")}</h3>
                <div className="workspace-form-grid">
                  <div className="workspace-field">
                    <label htmlFor="policy-upload-file">
                      {t("policies.documents.fileLabel")}
                    </label>
                    <input
                      ref={fileInputRef}
                      id="policy-upload-file"
                      type="file"
                      accept=".md,.txt,.pdf,.docx"
                      onChange={(event) =>
                        setSelectedFile(event.target.files?.[0] ?? null)
                      }
                    />
                    <span className="workspace-subtle">
                      {t("policies.documents.fileHint")}
                    </span>
                  </div>

                  <div className="workspace-field">
                    <label htmlFor="policy-upload-type">
                      {t("policies.documents.typeLabel")}
                    </label>
                    <select
                      id="policy-upload-type"
                      value={docType}
                      onChange={(event) =>
                        setDocType(event.target.value as PolicyDocumentType)
                      }
                    >
                      {DOCUMENT_TYPES.map((typeOption) => (
                        <option key={typeOption} value={typeOption}>
                          {t(docTypeKeys[typeOption])}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="workspace-field">
                    <label htmlFor="policy-upload-date">
                      {t("policies.documents.effectiveDateLabel")}
                    </label>
                    <input
                      id="policy-upload-date"
                      type="date"
                      value={effectiveDate}
                      onChange={(event) => setEffectiveDate(event.target.value)}
                    />
                  </div>
                </div>
                <div className="workspace-actions">
                  <button type="submit" disabled={isUploading}>
                    {t(
                      isUploading
                        ? "policies.documents.uploading"
                        : "policies.documents.uploadSubmit",
                    )}
                  </button>
                </div>
              </form>

              {state.documents.length === 0 ? (
                <p className="workspace-notice">
                  {t("policies.documents.empty")}
                </p>
              ) : (
                <div className="workspace-table-scroll">
                  <table
                    className="workspace-table policies-documents-table"
                    aria-label={t("policies.documents.tableLabel")}
                  >
                    <thead>
                      <tr>
                        <th scope="col">{t("policies.documents.name")}</th>
                        <th scope="col">{t("policies.documents.type")}</th>
                        <th scope="col">
                          {t("policies.documents.effectiveDate")}
                        </th>
                        <th scope="col">{t("policies.documents.chunks")}</th>
                        <th scope="col">{t("policies.documents.uploadedAt")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {state.documents.map((doc) => (
                        <tr key={doc.id}>
                          <td>
                            <span className="workspace-code" dir="auto">
                              {doc.name}
                            </span>
                          </td>
                          <td>
                            <span className="workspace-badge workspace-badge-info">
                              {t(docTypeKeys[doc.type])}
                            </span>
                          </td>
                          <td>{displayDate(doc.effective_date)}</td>
                          <td>{formatNumber(doc.chunk_count, locale)}</td>
                          <td>{displayDate(doc.created_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            <section className="workspace-panel">
              <h2>{t("policies.rules.title")}</h2>
              <p className="workspace-subtle">
                {t("policies.rules.description")}
              </p>

              {ruleSuccess && (
                <div className="workspace-notice-success" role="status">
                  {t(ruleSuccess)}
                </div>
              )}

              {ruleError && (
                <div className="workspace-notice-error" role="alert">
                  {t(ruleError)}
                </div>
              )}

              {state.rules.length === 0 ? (
                <p className="workspace-notice">{t("policies.rules.empty")}</p>
              ) : (
                <div className="workspace-table-scroll">
                  <table
                    className="workspace-table policies-rules-table"
                    aria-label={t("policies.rules.tableLabel")}
                  >
                    <thead>
                      <tr>
                        <th scope="col">{t("policies.rules.name")}</th>
                        <th scope="col">{t("policies.rules.type")}</th>
                        <th scope="col">{t("policies.rules.status")}</th>
                        <th scope="col">{t("policies.rules.summary")}</th>
                        <th scope="col">{t("policies.rules.source")}</th>
                        <th scope="col">{t("policies.rules.actions")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {state.rules.map((rule) => {
                        const isBusy = busyRuleId === rule.id;
                        const statusClass = rule.active
                          ? "workspace-badge-active"
                          : rule.confirmed_at
                            ? "workspace-badge-inactive"
                            : "workspace-badge-draft";
                        const statusKey: TranslationKey = rule.active
                          ? "policies.rules.status.active"
                          : rule.confirmed_at
                            ? "policies.rules.status.inactive"
                            : "policies.rules.status.draft";
                        const docName =
                          docNameById.get(rule.source_document_id) ??
                          rule.source_document_id;

                        return (
                          <tr key={rule.id}>
                            <td>{rule.name}</td>
                            <td>
                              <span className="workspace-badge workspace-badge-info">
                                {t(ruleTypeKeys[rule.rule_type])}
                              </span>
                            </td>
                            <td>
                              <span className={`workspace-badge ${statusClass}`}>
                                {t(statusKey)}
                              </span>
                            </td>
                            <td>
                              <div className="workspace-diff-list policy-rule-summary">
                                <div className="policy-rule-row">
                                  <strong>
                                    {t("policies.rules.conditionLabel")}:
                                  </strong>{" "}
                                  {renderRuleEntries(rule.condition)}
                                </div>
                                <div className="policy-rule-row">
                                  <strong>
                                    {t("policies.rules.outcomeLabel")}:
                                  </strong>{" "}
                                  {renderRuleEntries(rule.outcome)}
                                </div>
                              </div>
                            </td>
                            <td>
                              <div className="workspace-diff-list">
                                <span className="policy-doc-name">{docName}</span>
                                <bdi
                                  className="workspace-subtle policy-source-section"
                                  dir="ltr"
                                >
                                  {rule.source_section}
                                </bdi>
                              </div>
                            </td>
                            <td>
                              <div className="workspace-actions">
                                {!rule.active && (
                                  <button
                                    type="button"
                                    className="workspace-btn-small"
                                    disabled={isBusy}
                                    onClick={() =>
                                      void handleConfirmRule(rule.id)
                                    }
                                  >
                                    {t(
                                      isBusy
                                        ? "policies.rules.confirming"
                                        : "policies.rules.confirm",
                                    )}
                                  </button>
                                )}
                                <button
                                  type="button"
                                  className="workspace-btn-secondary workspace-btn-small"
                                  disabled={isBusy}
                                  onClick={() => startEditRule(rule)}
                                >
                                  {t("policies.rules.edit")}
                                </button>
                                {rule.active && (
                                  <button
                                    type="button"
                                    className="workspace-btn-secondary workspace-btn-small"
                                    disabled={isBusy}
                                    onClick={() =>
                                      void handleDeactivateRule(rule.id)
                                    }
                                  >
                                    {t(
                                      isBusy
                                        ? "policies.rules.deactivating"
                                        : "policies.rules.deactivate",
                                    )}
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

              {state.documents.length === 0 ? (
                <p className="workspace-notice-warn">
                  {t("policies.rules.noDocumentsHint")}
                </p>
              ) : (
                <form
                  className="workspace-form"
                  onSubmit={handleRuleSubmit}
                  aria-busy={isSavingRule}
                >
                  <h3>
                    {t(
                      editingRuleId
                        ? "policies.rules.editTitle"
                        : "policies.rules.createTitle",
                    )}
                  </h3>
                  <div className="workspace-form-grid">
                    <div className="workspace-field">
                      <label htmlFor="rule-name">
                        {t("policies.rules.form.name")}
                      </label>
                      <input
                        id="rule-name"
                        type="text"
                        required
                        value={ruleName}
                        onChange={(event) => setRuleName(event.target.value)}
                      />
                    </div>

                    <div className="workspace-field">
                      <label htmlFor="rule-type">
                        {t("policies.rules.form.type")}
                      </label>
                      <select
                        id="rule-type"
                        value={ruleType}
                        onChange={(event) =>
                          setRuleType(event.target.value as PolicyRuleType)
                        }
                      >
                        {RULE_TYPES.map((typeOption) => (
                          <option key={typeOption} value={typeOption}>
                            {t(ruleTypeKeys[typeOption])}
                          </option>
                        ))}
                      </select>
                    </div>

                    <div className="workspace-field">
                      <label htmlFor="rule-source-doc">
                        {t("policies.rules.form.sourceDocument")}
                      </label>
                      <select
                        id="rule-source-doc"
                        required
                        value={sourceDocumentId}
                        onChange={(event) =>
                          setSourceDocumentId(event.target.value)
                        }
                      >
                        <option value="">
                          {t("policies.rules.form.selectDocument")}
                        </option>
                        {state.documents.map((doc) => (
                          <option key={doc.id} value={doc.id}>
                            {doc.name}
                          </option>
                        ))}
                      </select>
                    </div>

                    <div className="workspace-field">
                      <label htmlFor="rule-source-section">
                        {t("policies.rules.form.sourceSection")}
                      </label>
                      <input
                        id="rule-source-section"
                        type="text"
                        required
                        placeholder={t(
                          "policies.rules.form.sourceSectionPlaceholder",
                        )}
                        value={sourceSection}
                        onChange={(event) =>
                          setSourceSection(event.target.value)
                        }
                      />
                    </div>
                  </div>

                  <div className="workspace-form-grid">
                    <div className="workspace-field">
                      <label htmlFor="rule-condition">
                        {t("policies.rules.form.condition")}
                      </label>
                      <textarea
                        id="rule-condition"
                        dir="ltr"
                        required
                        value={conditionText}
                        onChange={(event) =>
                          setConditionText(event.target.value)
                        }
                      />
                    </div>

                    <div className="workspace-field">
                      <label htmlFor="rule-outcome">
                        {t("policies.rules.form.outcome")}
                      </label>
                      <textarea
                        id="rule-outcome"
                        dir="ltr"
                        required
                        value={outcomeText}
                        onChange={(event) => setOutcomeText(event.target.value)}
                      />
                    </div>
                  </div>

                  <div className="workspace-actions">
                    <button type="submit" disabled={isSavingRule}>
                      {t(
                        isSavingRule
                          ? "policies.rules.form.saving"
                          : editingRuleId
                            ? "policies.rules.form.updateSubmit"
                            : "policies.rules.form.createSubmit",
                      )}
                    </button>
                    {editingRuleId && (
                      <button
                        type="button"
                        className="workspace-btn-secondary"
                        disabled={isSavingRule}
                        onClick={() =>
                          resetRuleForm(state.documents[0]?.id ?? "")
                        }
                      >
                        {t("policies.rules.form.cancel")}
                      </button>
                    )}
                  </div>
                </form>
              )}
            </section>
          </>
        )}
      </div>
    </CustomerPageFrame>
  );
}
