"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
} from "react";

import { useAuth } from "../components/auth-provider";
import { useLocale } from "../i18n/locale-provider";
import type { TranslationKey } from "../i18n/dictionaries";
import {
  formatDate,
  formatDateTime,
  formatExactCurrency,
} from "../i18n/formatters";
import {
  CustomerApiError,
  customerErrorCode,
  readCsrfToken,
  requestCustomerJson,
} from "./customer-api";
import type { CustomerInvoice, LoadState } from "./customer-data";
import {
  parseCollectionQueue,
  type QueueItem,
  type QueueUrgencyReason,
} from "../queue/queue-data";
import {
  parseGeneratedDraft,
  parseRecommendation,
  parseRecommendations,
  type GeneratedDraft,
  type Recommendation,
  type RecommendationAction,
  type RecommendationDraft,
} from "./recommendation-data";

export type QueueResolutionInfo = {
  item: QueueItem | null;
  rank: number | null;
  nextCustomerId: string | null;
};

type Props = {
  customerId: string;
  invoiceState: LoadState<{ invoices: CustomerInvoice[] }>;
  onQueueResolved?: (info: QueueResolutionInfo) => void;
};

type RecommendationState =
  | { status: "loading" }
  | { status: "loaded"; data: Recommendation[] }
  | { status: "error"; code: number | null };

type RuleActionState =
  | { status: "loading" }
  | { status: "loaded"; item: QueueItem | null }
  | { status: "error"; code: number | null };

type DecisionAction = "approve" | "edit" | "reject";

type Feedback =
  | { type: "error"; recommendationId: string; key: TranslationKey }
  | { type: "success"; recommendationId: string; key: TranslationKey }
  | null;

type GenerateFeedback =
  | { type: "error"; key: TranslationKey }
  | { type: "success"; key: TranslationKey }
  | null;

const toneKeys = {
  formal: "recommendations.tone.formal",
  friendly: "recommendations.tone.friendly",
  firm: "recommendations.tone.firm",
} as const satisfies Record<
  RecommendationDraft["tone"],
  TranslationKey
>;

const actionKeys = {
  CALL: "recommendations.action.call",
  WHATSAPP: "recommendations.action.whatsapp",
  EMAIL: "recommendations.action.email",
  WAIT: "recommendations.action.wait",
  ESCALATE_TO_MANAGER: "recommendations.action.escalate",
  TALK_TO_SALES_REP: "recommendations.action.salesRep",
} as const satisfies Record<RecommendationAction, TranslationKey>;

const urgencyReasonKeys = {
  broken_promise_recent: "queue.urgency.reason.brokenPromiseRecent",
  escalation_trigger_crossed: "queue.urgency.reason.escalationTriggerCrossed",
  promise_due_soon: "queue.urgency.reason.promiseDueSoon",
  follow_up_overdue: "queue.urgency.reason.followUpOverdue",
  default: "queue.urgency.reason.default",
} as const satisfies Record<QueueUrgencyReason, TranslationKey>;

const statusKeys = {
  pending: "recommendations.status.pending",
  approved: "recommendations.status.approved",
  edited: "recommendations.status.edited",
  rejected: "recommendations.status.rejected",
} as const satisfies Record<Recommendation["status"], TranslationKey>;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function displayReason(value: unknown): string | null {
  if (typeof value === "string" && value.trim()) {
    return value;
  }
  if (isRecord(value)) {
    for (const key of ["reason", "detail", "text"]) {
      if (typeof value[key] === "string" && value[key].trim()) {
        return value[key];
      }
    }
  }
  return null;
}

function displayCitation(value: unknown): {
  reference: string | null;
  passage: string | null;
} {
  if (typeof value === "string" && value.trim()) {
    return { reference: value, passage: null };
  }
  if (!isRecord(value)) {
    return { reference: null, passage: null };
  }

  const parts = [
    typeof value.document === "string" ? value.document : null,
    typeof value.section === "string" ? value.section : null,
    typeof value.page === "number" ? String(value.page) : null,
  ].filter((part): part is string => part !== null && part.trim().length > 0);

  return {
    reference: parts.length > 0 ? parts.join(", ") : null,
    passage:
      typeof value.passage === "string"
        ? value.passage
        : typeof value.content === "string"
          ? value.content
          : null,
  };
}

function errorKey(
  status: number | null,
  action?: DecisionAction | "draft" | "generate",
  csrfInvalid = false,
): TranslationKey {
  if (csrfInvalid) {
    return "customers.form.error.csrf";
  }
  if (status === 401) {
    return "recommendations.error.unauthorized";
  }
  if (status === 403) {
    return "recommendations.error.forbidden";
  }
  if (status === 404) {
    return "recommendations.error.notFound";
  }
  if (status === 409) {
    return action === "edit"
      ? "recommendations.error.editConflict"
      : action === "draft"
        ? "recommendations.error.draftConflict"
        : "recommendations.error.conflict";
  }
  if (status === 413) {
    return "recommendations.error.tooLarge";
  }
  if (status === 400 || status === 422) {
    return "recommendations.error.invalid";
  }
  if (status === 500) {
    return "recommendations.error.serverError";
  }
  if (status === 502 || status === 503 || status === null) {
    return "recommendations.error.unavailable";
  }
  return "recommendations.error.generic";
}

function isDecisionResponse(
  value: unknown,
  customerId: string,
  recommendationId: string,
  status: Recommendation["status"],
): value is Recommendation {
  const parsed = parseRecommendations([value]);
  return (
    parsed !== null &&
    parsed.length === 1 &&
    parsed[0].customer_id === customerId &&
    parsed[0].id === recommendationId &&
    parsed[0].status === status
  );
}

export function RecommendationPanel({
  customerId,
  invoiceState,
  onQueueResolved,
}: Props) {
  const { status: authStatus, user, refreshSession } = useAuth();
  const { locale, t } = useLocale();
  const [recommendations, setRecommendations] =
    useState<RecommendationState>({ status: "loading" });
  const [ruleAction, setRuleAction] = useState<RuleActionState>({
    status: "loading",
  });
  const [retryCount, setRetryCount] = useState(0);
  const [busyRecommendationId, setBusyRecommendationId] = useState<
    string | null
  >(null);
  const [generatingRecommendation, setGeneratingRecommendation] =
    useState(false);
  const [generateFeedback, setGenerateFeedback] =
    useState<GenerateFeedback>(null);
  const [feedback, setFeedback] = useState<Feedback>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editText, setEditText] = useState("");
  const [editReason, setEditReason] = useState("");
  const [rejectingId, setRejectingId] = useState<string | null>(null);
  const [rejectReason, setRejectReason] = useState("");
  const [selectedInvoiceId, setSelectedInvoiceId] = useState("");
  const [tone, setTone] = useState<RecommendationDraft["tone"]>("formal");
  const [draftStatus, setDraftStatus] = useState<
    "idle" | "loading" | "error" | "success"
  >("idle");
  const [draftError, setDraftError] = useState<TranslationKey | null>(null);
  const [draftCapConflict, setDraftCapConflict] = useState(false);
  const [generatedDraft, setGeneratedDraft] = useState<GeneratedDraft | null>(
    null,
  );
  const decisionInFlight = useRef(false);
  const draftInFlight = useRef(false);
  const generateInFlight = useRef(false);
  const editTextareaRef = useRef<HTMLTextAreaElement>(null);
  const rejectReasonRef = useRef<HTMLTextAreaElement>(null);
  const editTriggerRef = useRef<HTMLButtonElement>(null);
  const rejectTriggerRef = useRef<HTMLButtonElement>(null);
  const focusRestoreRef = useRef<HTMLButtonElement | null>(null);
  const onQueueResolvedRef = useRef(onQueueResolved);

  useEffect(() => {
    onQueueResolvedRef.current = onQueueResolved;
  }, [onQueueResolved]);

  useEffect(() => {
    if (editingId) {
      editTextareaRef.current?.focus();
      return;
    }
    if (rejectingId) {
      rejectReasonRef.current?.focus();
      return;
    }
    const target = focusRestoreRef.current;
    focusRestoreRef.current = null;
    target?.focus();
  }, [editingId, rejectingId]);

  const retryRecommendations = useCallback(() => {
    setRecommendations({ status: "loading" });
    setRetryCount((count) => count + 1);
  }, []);

  useEffect(() => {
    if (authStatus !== "authenticated" || !customerId) {
      return;
    }

    const controller = new AbortController();
    void (async () => {
      try {
        const data = await requestCustomerJson(
          "/bff/collection/recommendations",
          { method: "GET", signal: controller.signal },
        );
        const parsed = parseRecommendations(data);
        if (parsed === null) {
          setRecommendations({ status: "error", code: null });
          return;
        }
        const filtered = parsed.filter(
          (recommendation) => recommendation.customer_id === customerId,
        );
        setRecommendations({
          status: "loaded",
          data: filtered,
        });
        setEditingId((current) =>
          current &&
          filtered.some(
            (item) => item.id === current && item.status === "pending",
          )
            ? current
            : null,
        );
        setRejectingId((current) =>
          current &&
          filtered.some(
            (item) => item.id === current && item.status === "pending",
          )
            ? current
            : null,
        );
      } catch (error) {
        if (controller.signal.aborted) {
          return;
        }
        const code = customerErrorCode(error);
        setRecommendations({ status: "error", code });
        if (code === 401) {
          await refreshSession();
        }
      }
    })();

    return () => controller.abort();
  }, [authStatus, customerId, refreshSession, retryCount]);

  useEffect(() => {
    if (authStatus !== "authenticated" || !customerId) {
      return;
    }

    const controller = new AbortController();
    void (async () => {
      try {
        const data = await requestCustomerJson("/bff/collection/queue", {
          method: "GET",
          signal: controller.signal,
        });
        const parsed = parseCollectionQueue(data);
        if (parsed === null) {
          setRuleAction({ status: "error", code: null });
          return;
        }
        const index = parsed.items.findIndex(
          (item) => item.customer_id === customerId,
        );
        const matched = index >= 0 ? parsed.items[index] : null;
        const nextCustomerId =
          index >= 0
            ? (parsed.items[index + 1]?.customer_id ?? null)
            : (parsed.items[0]?.customer_id ?? null);
        setRuleAction({
          status: "loaded",
          item: matched,
        });
        onQueueResolvedRef.current?.({
          item: matched,
          rank: index >= 0 ? index + 1 : null,
          nextCustomerId,
        });
      } catch (error) {
        if (controller.signal.aborted) {
          return;
        }
        const code = customerErrorCode(error);
        setRuleAction({ status: "error", code });
        if (code === 401) {
          await refreshSession();
        }
      }
    })();

    return () => controller.abort();
  }, [authStatus, customerId, refreshSession, retryCount]);

  const availableInvoices =
    invoiceState.status === "loaded"
      ? invoiceState.data.invoices.filter((invoice) => invoice.status === "open")
      : [];
  const disputedInvoices =
    invoiceState.status === "loaded"
      ? invoiceState.data.invoices.filter(
          (invoice) => invoice.status === "disputed",
        )
      : [];
  const draftInvoiceId = availableInvoices.some(
    (invoice) => invoice.id === selectedInvoiceId,
  )
    ? selectedInvoiceId
    : (availableInvoices[0]?.id ?? "");

  const isManager = user?.role === "finance_manager" || user?.role === "owner";

  const latestRecommendation =
    recommendations.status === "loaded" && recommendations.data.length > 0
      ? recommendations.data[0]
      : null;

  const generateRecommendation = useCallback(async () => {
    if (generateInFlight.current || !customerId) {
      return;
    }

    const csrfToken = readCsrfToken();
    if (!csrfToken) {
      setGenerateFeedback({
        type: "error",
        key: errorKey(null, "generate", true),
      });
      return;
    }

    generateInFlight.current = true;
    setGeneratingRecommendation(true);
    setGenerateFeedback(null);
    try {
      const data = await requestCustomerJson(
        `/bff/customers/${encodeURIComponent(customerId)}/recommendations/generate`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
          },
          body: JSON.stringify({ include_draft: true }),
        },
      );
      const parsed = parseRecommendation(data);
      if (!parsed || parsed.customer_id !== customerId) {
        throw new CustomerApiError(null);
      }
      setRecommendations((state) => ({
        status: "loaded",
        data: [
          parsed,
          ...(state.status === "loaded"
            ? state.data.filter((item) => item.id !== parsed.id)
            : []),
        ],
      }));
      setGenerateFeedback({
        type: "success",
        key: "recommendations.success.generated",
      });
    } catch (error) {
      const code = customerErrorCode(error);
      const csrfInvalid =
        error instanceof CustomerApiError && error.code === "csrf_invalid";
      setGenerateFeedback({
        type: "error",
        key: errorKey(code, "generate", csrfInvalid),
      });
      if (code === 401) {
        await refreshSession({ preserveOnUnauthorized: true });
      }
    } finally {
      generateInFlight.current = false;
      setGeneratingRecommendation(false);
    }
  }, [customerId, refreshSession]);

  const runDecision = useCallback(
    async (
      recommendation: Recommendation,
      action: DecisionAction,
      payload: Record<string, string> = {},
    ) => {
      if (decisionInFlight.current) {
        return;
      }
      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setFeedback({
          type: "error",
          recommendationId: recommendation.id,
          key: errorKey(null, action, true),
        });
        return;
      }

      decisionInFlight.current = true;
      setBusyRecommendationId(recommendation.id);
      setFeedback(null);
      try {
        const data = await requestCustomerJson(
          `/bff/collection/recommendations/${encodeURIComponent(
            recommendation.id,
          )}/${action === "edit" ? "approve" : action}`,
          {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-CSRF-Token": csrfToken,
            },
            body: JSON.stringify(payload),
          },
        );
        const expectedStatus =
          action === "edit"
            ? "edited"
            : action === "approve"
              ? "approved"
              : "rejected";
        if (
          !isDecisionResponse(
            data,
            customerId,
            recommendation.id,
            expectedStatus,
          )
        ) {
          throw new CustomerApiError(null);
        }
        setRecommendations((state) => {
          if (state.status !== "loaded") {
            return state;
          }
          return {
            status: "loaded",
            data: state.data.map((item) =>
              item.id === recommendation.id ? data : item,
            ),
          };
        });
        setEditingId(null);
        setRejectingId(null);
        setEditText("");
        setEditReason("");
        setRejectReason("");
        setFeedback({
          type: "success",
          recommendationId: recommendation.id,
          key:
            action === "edit"
              ? "recommendations.success.edited"
              : action === "approve"
                ? "recommendations.success.approved"
                : "recommendations.success.rejected",
        });
      } catch (error) {
        const code = customerErrorCode(error);
        const csrfInvalid =
          error instanceof CustomerApiError && error.code === "csrf_invalid";
        setFeedback({
          type: "error",
          recommendationId: recommendation.id,
          key: errorKey(code, action, csrfInvalid),
        });
        if (code === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
      } finally {
        decisionInFlight.current = false;
        setBusyRecommendationId(null);
      }
    },
    [customerId, refreshSession],
  );

  async function requestDraft(overrideReminderCap: boolean) {
    if (draftInFlight.current || !draftInvoiceId) {
      return;
    }
    const csrfToken = readCsrfToken();
    if (!csrfToken) {
      setDraftError(errorKey(null, "draft", true));
      setDraftStatus("error");
      return;
    }

    draftInFlight.current = true;
    setDraftStatus("loading");
    setDraftError(null);
    setDraftCapConflict(false);
    try {
      const body: Record<string, unknown> = {
        invoice_id: draftInvoiceId,
        tone,
      };
      if (overrideReminderCap) {
        body.override_reminder_cap = true;
      }
      const data = await requestCustomerJson(
        `/bff/customers/${encodeURIComponent(customerId)}/drafts`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
          },
          body: JSON.stringify(body),
        },
      );
      const parsed = parseGeneratedDraft(data);
      if (
        !parsed ||
        parsed.customer_id !== customerId ||
        parsed.invoice_id !== draftInvoiceId
      ) {
        throw new CustomerApiError(null);
      }
      setGeneratedDraft(parsed);
      setDraftStatus("success");
    } catch (error) {
      const code = customerErrorCode(error);
      const csrfInvalid =
        error instanceof CustomerApiError && error.code === "csrf_invalid";
      const detail =
        error instanceof CustomerApiError ? (error.detail ?? "") : "";
      const looksLikeReminderCap =
        code === 409 &&
        (/reminder|cap/i.test(detail) ||
          latestRecommendation?.reminder_cap_reached === true);
      setDraftCapConflict(isManager && looksLikeReminderCap);
      setDraftError(errorKey(code, "draft", csrfInvalid));
      setDraftStatus("error");
      if (code === 401) {
        await refreshSession({ preserveOnUnauthorized: true });
      }
    } finally {
      draftInFlight.current = false;
    }
  }

  function generateDraft(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void requestDraft(false);
  }

  function formatTimestamp(value: string): string {
    return formatDateTime(new Date(value), locale);
  }

  function startEditing(recommendation: Recommendation) {
    const draft = recommendation.drafts[0];
    if (!draft) {
      return;
    }
    setEditingId(recommendation.id);
    setEditText(draft.edited_text ?? draft.original_text);
    setEditReason("");
    setRejectingId(null);
    setFeedback(null);
  }

  function cancelEditing() {
    focusRestoreRef.current = editTriggerRef.current;
    setEditingId(null);
  }

  function cancelRejection() {
    focusRestoreRef.current = rejectTriggerRef.current;
    setRejectingId(null);
  }

  function submitEdit(
    event: FormEvent<HTMLFormElement>,
    recommendation: Recommendation,
  ) {
    event.preventDefault();
    const text = editText.trim();
    const reason = editReason.trim();
    if (!text || !reason) {
      setFeedback({
        type: "error",
        recommendationId: recommendation.id,
        key: "recommendations.error.editRequired",
      });
      return;
    }
    void runDecision(recommendation, "edit", {
      edited_text: text,
      reason,
    });
  }

  function submitRejection(
    event: FormEvent<HTMLFormElement>,
    recommendation: Recommendation,
  ) {
    event.preventDefault();
    const reason = rejectReason.trim();
    if (!reason) {
      setFeedback({
        type: "error",
        recommendationId: recommendation.id,
        key: "recommendations.error.rejectRequired",
      });
      return;
    }
    void runDecision(recommendation, "reject", { reason });
  }

  function renderGuardrailBoolean(
    value: boolean | null | undefined,
    trueKey: TranslationKey,
    falseKey: TranslationKey,
  ): string {
    if (value === true) {
      return t(trueKey);
    }
    if (value === false) {
      return t(falseKey);
    }
    return t("recommendations.state.unavailable");
  }

  return (
    <aside className="customer-ai-panel" aria-labelledby="recommendations-title">
      <header className="customer-ai-heading">
        <h2 id="recommendations-title">{t("recommendations.title")}</h2>
        <div className="workspace-actions">
          <button
            type="button"
            className="btn-primary workspace-btn-small"
            onClick={() => void generateRecommendation()}
            disabled={generatingRecommendation}
          >
            {generatingRecommendation
              ? t("recommendations.generatingAction")
              : t("recommendations.generateAction")}
          </button>
          <button
            className="btn-secondary workspace-btn-small customer-ai-refresh"
            type="button"
            onClick={retryRecommendations}
            disabled={recommendations.status === "loading"}
          >
            {t("recommendations.refresh")}
          </button>
        </div>
      </header>
      <p className="customer-ai-note">{t("recommendations.humanApproval")}</p>

      {generateFeedback?.type === "error" && (
        <p className="customer-error" role="alert">
          {t(generateFeedback.key)}
        </p>
      )}
      {generateFeedback?.type === "success" && (
        <p className="customer-success" role="status" aria-live="polite">
          {t(generateFeedback.key)}
        </p>
      )}

      {recommendations.status === "loading" && (
        <p className="customer-state" role="status" aria-live="polite">
          {t("recommendations.loading")}
        </p>
      )}
      {recommendations.status === "error" && (
        <p className="customer-error" role="alert">
          {t(errorKey(recommendations.code))}
        </p>
      )}
      {recommendations.status === "loaded" &&
        recommendations.data.length === 0 && (
          <p className="customer-empty" role="status">
            {t("recommendations.empty")}
          </p>
        )}

      {recommendations.status === "loaded" &&
        recommendations.data.map((recommendation) => {
          const draft = recommendation.drafts[0] ?? null;
          const reasons = recommendation.reasons
            .map(displayReason)
            .filter((reason): reason is string => reason !== null);
          const citations = recommendation.citations.map(displayCitation);
          const policyPassages = (recommendation.policy_passages ?? []).map(
            displayCitation,
          );
          const hasReadableCitation =
            citations.some(
              (citation) => citation.reference || citation.passage,
            ) ||
            policyPassages.some(
              (passage) => passage.reference || passage.passage,
            );
          const hasPassage =
            citations.some((citation) => citation.passage?.trim()) ||
            policyPassages.some((passage) => passage.passage?.trim());
          const memoriesUsed = recommendation.memories_used;
          const busy = busyRecommendationId === recommendation.id;
          const isPending = recommendation.status === "pending";
          const canDecide =
            isPending &&
            (!recommendation.requires_manager_review || isManager);
          const actionUnavailable =
            isPending &&
            recommendation.requires_manager_review &&
            !isManager;
          const itemFeedback =
            feedback?.recommendationId === recommendation.id ? feedback : null;
          const hasDifferentAction =
            ruleAction.status === "loaded" &&
            ruleAction.item !== null &&
            ruleAction.item.suggested_action !== recommendation.action;

          return (
            <article
              className="customer-ai-recommendation"
              key={recommendation.id}
              aria-labelledby={`recommendation-${recommendation.id}`}
            >
              <div className="customer-ai-recommendation-heading">
                <h3 id={`recommendation-${recommendation.id}`}>
                  {t(actionKeys[recommendation.action])}
                </h3>
                <span
                  className={`customer-ai-status customer-ai-status-${recommendation.status}`}
                >
                  {t(statusKeys[recommendation.status])}
                </span>
              </div>
              <section
                className="customer-ai-action-comparison"
                aria-label={t("recommendations.actionComparison")}
              >
                <div>
                  <h4>{t("recommendations.aiActionLabel")}</h4>
                  <p>{t(actionKeys[recommendation.action])}</p>
                </div>
                <div>
                  <h4>{t("recommendations.ruleActionLabel")}</h4>
                  {ruleAction.status === "loading" ? (
                    <p role="status">{t("recommendations.ruleActionLoading")}</p>
                  ) : ruleAction.status === "error" ? (
                    <p role="alert">{t("recommendations.ruleActionError")}</p>
                  ) : ruleAction.item ? (
                    <p>{t(actionKeys[ruleAction.item.suggested_action])}</p>
                  ) : (
                    <p role="status">{t("recommendations.ruleActionUnavailable")}</p>
                  )}
                </div>
                {hasDifferentAction && ruleAction.status === "loaded" && ruleAction.item && (
                  <div className="customer-ai-action-difference" role="status">
                    <h4>{t("recommendations.actionDifference")}</h4>
                    <p>{t("recommendations.actionDifferenceExplanation")}</p>
                    <p>{t("recommendations.aiDifferenceReasons")}</p>
                    {reasons.length > 0 ? (
                      <ul>
                        {reasons.map((reason, index) => (
                          <li key={`${index}-${reason}`} dir="auto">{reason}</li>
                        ))}
                      </ul>
                    ) : (
                      <p>{t("recommendations.reasonsUnavailable")}</p>
                    )}
                    <p>{t("recommendations.ruleDifferenceReasons")}</p>
                    <ul>
                      {ruleAction.item.urgency_reasons.map((reason) => (
                        <li key={reason}>{t(urgencyReasonKeys[reason])}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </section>
              <p className="customer-ai-date">
                {t("recommendations.created")}:{" "}
                <time dateTime={recommendation.created_at}>
                  {formatTimestamp(recommendation.created_at)}
                </time>
              </p>
              {recommendation.requires_manager_review && (
                <p className="customer-ai-review">
                  {t("recommendations.managerReview")}
                </p>
              )}

              {!hasDifferentAction && (
                <section className="customer-ai-section">
                  <h4>{t("recommendations.reasons")}</h4>
                  {reasons.length > 0 ? (
                    <ul>
                      {reasons.map((reason, index) => (
                        <li key={`${index}-${reason}`} dir="auto">
                          {reason}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="customer-subtle">
                      {t("recommendations.reasonsUnavailable")}
                    </p>
                  )}
                </section>
              )}

              <section className="customer-ai-section">
                <h4>{t("recommendations.evidence")}</h4>
                {hasReadableCitation ? (
                  <ul className="customer-ai-citations">
                    {citations.map((citation, index) => (
                      <li key={`citation-${index}-${citation.reference ?? ""}`}>
                        {citation.reference && (
                          <span dir="auto">{citation.reference}</span>
                        )}
                        {citation.passage && (
                          <blockquote dir="auto">{citation.passage}</blockquote>
                        )}
                      </li>
                    ))}
                    {policyPassages.map((passage, index) => (
                      <li key={`passage-${index}-${passage.reference ?? ""}`}>
                        {passage.reference && (
                          <span dir="auto">{passage.reference}</span>
                        )}
                        {passage.passage && (
                          <blockquote dir="auto">{passage.passage}</blockquote>
                        )}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="customer-subtle">
                    {t("recommendations.evidenceUnavailable")}
                  </p>
                )}
                {hasReadableCitation && !hasPassage && (
                  <p className="customer-subtle">
                    {t("recommendations.passageUnavailable")}
                  </p>
                )}
              </section>

              <section className="customer-ai-section">
                <h4>{t("recommendations.memoryUsed")}</h4>
                {memoriesUsed === undefined ? (
                  <p className="customer-subtle">
                    {t("recommendations.memoryUnavailable")}
                  </p>
                ) : memoriesUsed.length === 0 ? (
                  <p className="customer-subtle">
                    {t("recommendations.memoryEmpty")}
                  </p>
                ) : (
                  <ul className="customer-ai-citations">
                    {memoriesUsed.map((memory, index) => (
                      <li key={memory.id ?? `${index}-${memory.text ?? ""}`}>
                        <span dir="auto">{memory.text ?? ""}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </section>

              {draft && (
                <section className="customer-ai-section">
                  <h4>{t("recommendations.linkedDraft")}</h4>
                  <p className="customer-ai-tone">
                    {t("recommendations.tone.label")}: {t(toneKeys[draft.tone])}
                  </p>
                  <p className="customer-ai-draft" dir="rtl" lang="ar">
                    {draft.edited_text ?? draft.original_text}
                  </p>
                  {draft.edited_text && (
                    <p className="customer-ai-original">
                      {t("recommendations.originalDraft")}:{" "}
                      <span dir="rtl" lang="ar">
                        {draft.original_text}
                      </span>
                    </p>
                  )}
                  {draft.edited_text && (
                    <p className="customer-subtle">
                      {t("recommendations.editReason")}:{" "}
                      {draft.edit_reason ?? t("recommendations.notProvided")}
                    </p>
                  )}
                </section>
              )}

              {recommendation.status !== "pending" &&
                recommendation.decision_reason &&
                !(
                  recommendation.status === "edited" &&
                  draft?.edit_reason === recommendation.decision_reason
                ) && (
                  <p className="customer-subtle">
                    {t("recommendations.decisionReason")}:{" "}
                    <span dir="auto">{recommendation.decision_reason}</span>
                  </p>
                )}

              {actionUnavailable && (
                <p className="customer-ai-review" role="status">
                  {t("recommendations.managerRequired")}
                </p>
              )}
              {isPending && !draft && (
                <p className="customer-ai-unavailable" role="status">
                  {t("recommendations.editUnavailable")}
                </p>
              )}

              {itemFeedback?.type === "error" && (
                <p className="customer-error" role="alert">
                  {t(itemFeedback.key)}
                </p>
              )}
              {itemFeedback?.type === "success" && (
                <p className="customer-success" role="status" aria-live="polite">
                  {t(itemFeedback.key)}
                </p>
              )}

              {isPending && canDecide && (
                <div
                  className="customer-ai-actions"
                  hidden={editingId === recommendation.id}
                >
                  <button
                    type="button"
                    className="btn-primary"
                    disabled={busy}
                    onClick={() => void runDecision(recommendation, "approve")}
                  >
                    {busy ? t("recommendations.saving") : t("recommendations.approve")}
                  </button>
                  {draft && (
                    <button
                      type="button"
                      className="btn-secondary"
                      disabled={busy}
                      onClick={(event) => {
                        editTriggerRef.current = event.currentTarget;
                        startEditing(recommendation);
                      }}
                    >
                      {t("recommendations.edit")}
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn-danger"
                    disabled={busy}
                    onClick={(event) => {
                      const closing = rejectingId === recommendation.id;
                      if (closing) {
                        focusRestoreRef.current = rejectTriggerRef.current;
                      } else {
                        rejectTriggerRef.current = event.currentTarget;
                      }
                      setRejectingId(closing ? null : recommendation.id);
                      setRejectReason("");
                      setEditingId(null);
                      setFeedback(null);
                    }}
                  >
                    {t("recommendations.reject")}
                  </button>
                </div>
              )}

              {isPending && canDecide && editingId === recommendation.id && (
                <form
                  className="customer-ai-form"
                  onSubmit={(event) => submitEdit(event, recommendation)}
                >
                  <label htmlFor={`recommendation-edit-${recommendation.id}`}>
                    {t("recommendations.editText")}
                  </label>
                  <textarea
                    id={`recommendation-edit-${recommendation.id}`}
                    ref={editTextareaRef}
                    value={editText}
                    maxLength={5000}
                    required
                    disabled={busy}
                    dir="rtl"
                    lang="ar"
                    onChange={(event) => setEditText(event.target.value)}
                  />
                  <label htmlFor={`recommendation-edit-reason-${recommendation.id}`}>
                    {t("recommendations.editReason")}
                  </label>
                  <textarea
                    id={`recommendation-edit-reason-${recommendation.id}`}
                    value={editReason}
                    maxLength={5000}
                    required
                    disabled={busy}
                    onChange={(event) => setEditReason(event.target.value)}
                  />
                  <div className="customer-ai-actions">
                    <button
                      type="submit"
                      className="btn-primary"
                      disabled={busy}
                    >
                      {busy
                        ? t("recommendations.saving")
                        : t("recommendations.saveEdit")}
                    </button>
                    <button
                      type="button"
                      className="btn-secondary"
                      disabled={busy}
                      onClick={cancelEditing}
                    >
                      {t("recommendations.cancel")}
                    </button>
                  </div>
                </form>
              )}

              {isPending && canDecide && rejectingId === recommendation.id && (
                <form
                  className="customer-ai-form"
                  onSubmit={(event) => submitRejection(event, recommendation)}
                >
                  <label htmlFor={`recommendation-reject-${recommendation.id}`}>
                    {t("recommendations.rejectReason")}
                  </label>
                  <textarea
                    id={`recommendation-reject-${recommendation.id}`}
                    ref={rejectReasonRef}
                    value={rejectReason}
                    maxLength={5000}
                    required
                    disabled={busy}
                    onChange={(event) => setRejectReason(event.target.value)}
                  />
                  <div className="customer-ai-actions">
                    <button
                      type="submit"
                      className="btn-danger"
                      disabled={busy}
                    >
                      {busy
                        ? t("recommendations.saving")
                        : t("recommendations.confirmReject")}
                    </button>
                    <button
                      type="button"
                      className="btn-secondary"
                      disabled={busy}
                      onClick={cancelRejection}
                    >
                      {t("recommendations.cancel")}
                    </button>
                  </div>
                </form>
              )}
            </article>
          );
        })}

      <section className="customer-ai-fr33" aria-labelledby="recommendations-states">
        <h3 id="recommendations-states">{t("recommendations.policyStates")}</h3>
        <dl>
          <div>
            <dt>{t("recommendations.state.noPolicy")}</dt>
            <dd>
              {renderGuardrailBoolean(
                latestRecommendation?.no_relevant_policy_found,
                "recommendations.state.noPolicyFound",
                "recommendations.state.policyMatched",
              )}
            </dd>
          </div>
          <div>
            <dt>{t("recommendations.state.conflict")}</dt>
            <dd>
              {renderGuardrailBoolean(
                latestRecommendation?.conflicting_policies,
                "recommendations.state.conflictDetected",
                "recommendations.state.noConflict",
              )}
            </dd>
          </div>
          <div>
            <dt>{t("recommendations.state.disputed")}</dt>
            <dd>
              {invoiceState.status === "loading"
                ? t("recommendations.state.invoiceLoading")
                : invoiceState.status === "error"
                  ? latestRecommendation?.has_disputed_invoices === true
                    ? t("recommendations.state.disputedDetected")
                    : t("recommendations.state.invoiceUnavailable")
                  : disputedInvoices.length > 0
                    ? disputedInvoices
                        .map((invoice) => invoice.invoice_number)
                        .join(", ")
                    : latestRecommendation?.has_disputed_invoices === true
                      ? t("recommendations.state.disputedDetected")
                      : t("recommendations.state.noDisputedInvoices")}
            </dd>
          </div>
          <div>
            <dt>{t("recommendations.state.reminderCap")}</dt>
            <dd>
              {renderGuardrailBoolean(
                latestRecommendation?.reminder_cap_reached,
                "recommendations.state.capReached",
                "recommendations.state.capNotReached",
              )}
            </dd>
          </div>
        </dl>
      </section>

      <section className="customer-ai-draft-generator">
        <h3>{t("recommendations.generateDraft")}</h3>
        <p className="customer-subtle">
          {t("recommendations.draftNotLinked")}
        </p>
        {invoiceState.status === "loading" && (
          <p role="status">{t("recommendations.state.invoiceLoading")}</p>
        )}
        {invoiceState.status === "error" && (
          <p className="customer-ai-unavailable" role="status">
            {t("recommendations.state.invoiceUnavailable")}
          </p>
        )}
        {invoiceState.status === "loaded" && availableInvoices.length === 0 && (
          <p className="customer-ai-unavailable" role="status">
            {t("recommendations.noOpenInvoices")}
          </p>
        )}
        {invoiceState.status === "loaded" && availableInvoices.length > 0 && (
          <form className="customer-ai-form" onSubmit={generateDraft}>
            <label htmlFor="recommendation-invoice">
              {t("recommendations.invoice")}
            </label>
            <select
              id="recommendation-invoice"
              value={draftInvoiceId}
              required
              disabled={draftStatus === "loading"}
              onChange={(event) => {
                setSelectedInvoiceId(event.target.value);
                setDraftStatus("idle");
                setDraftError(null);
                setDraftCapConflict(false);
              }}
            >
              {availableInvoices.map((invoice) => (
                <option key={invoice.id} value={invoice.id}>
                  {invoice.invoice_number}
                </option>
              ))}
            </select>
            <label htmlFor="recommendation-tone">
              {t("recommendations.tone.label")}
            </label>
            <select
              id="recommendation-tone"
              value={tone}
              disabled={draftStatus === "loading"}
              onChange={(event) => {
                if (
                  event.target.value === "formal" ||
                  event.target.value === "friendly" ||
                  event.target.value === "firm"
                ) {
                  setTone(event.target.value);
                  setDraftStatus("idle");
                  setDraftError(null);
                  setDraftCapConflict(false);
                }
              }}
            >
              <option value="formal">{t(toneKeys.formal)}</option>
              <option value="friendly">{t(toneKeys.friendly)}</option>
              <option value="firm">{t(toneKeys.firm)}</option>
            </select>
            <button
              type="submit"
              className="btn-primary"
              disabled={draftStatus === "loading"}
            >
              {draftStatus === "loading"
                ? t("recommendations.generating")
                : t("recommendations.generate")}
            </button>
          </form>
        )}
        {draftError && (
          <p className="customer-error" role="alert">
            {t(draftError)}
          </p>
        )}
        {draftCapConflict && isManager && (
          <div className="customer-ai-review" role="status">
            <p>{t("recommendations.draft.overrideCapHint")}</p>
            <button
              type="button"
              className="btn-secondary"
              disabled={draftStatus === "loading"}
              onClick={() => void requestDraft(true)}
            >
              {t("recommendations.draft.retryWithOverride")}
            </button>
          </div>
        )}
        {generatedDraft && (
          <div className="customer-ai-generated" role="status">
            <h4>{t("recommendations.generatedDraft")}</h4>
            <p className="customer-ai-draft" dir="rtl" lang="ar">
              {generatedDraft.draft}
            </p>
            <p className="customer-subtle">
              <bdi dir="ltr">{generatedDraft.invoice_number}</bdi>:{" "}
              <bdi dir="ltr">
                {formatExactCurrency(generatedDraft.balance, locale)}
              </bdi>{" "}
              ·{" "}
              {formatDate(
                new Date(`${generatedDraft.due_date}T00:00:00.000Z`),
                locale,
              )}
            </p>
            {generatedDraft.reminder_cap_overridden && (
              <p className="customer-ai-review">
                {t("recommendations.draft.capOverridden")}
              </p>
            )}
            {generatedDraft.policy_citations.length > 0 ? (
              <>
                <ul className="customer-ai-citations">
                  {generatedDraft.policy_citations.map((citation, index) => (
                    <li key={`${citation.document}-${index}`} dir="auto">
                      {citation.document}
                      {citation.section ? `, ${citation.section}` : ""}
                      {citation.page !== null
                        ? `, ${t("recommendations.page")} ${citation.page}`
                        : ""}
                    </li>
                  ))}
                </ul>
                <p className="customer-subtle">
                  {t("recommendations.passageUnavailable")}
                </p>
              </>
            ) : (
              <p className="customer-subtle">
                {t("recommendations.evidenceUnavailable")}
              </p>
            )}
            {generatedDraft.policy_review_required && (
              <p className="customer-ai-review" role="status">
                {t("recommendations.policyReviewRequired")}
              </p>
            )}
            <p className="customer-ai-unavailable">
              {t("recommendations.draftNotLinked")}
            </p>
          </div>
        )}
      </section>

      <p className="customer-ai-note">{t("recommendations.neverSent")}</p>
    </aside>
  );
}
