"use client";

import {
  Fragment,
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";

import { useAuth } from "../components/auth-provider";
import type { TranslationKey } from "../i18n/dictionaries";
import { formatDateTime, formatNumber } from "../i18n/formatters";
import { useLocale } from "../i18n/locale-provider";
import {
  CustomerApiError,
  customerErrorCode,
  readCsrfToken,
  requestCustomerJson,
} from "./customer-api";
import { isRecord } from "./customer-data";
import type { PolicyCitation } from "./recommendation-data";

type Props = {
  customerId: string;
  reportDate?: string | null;
  onCollapse?: () => void;
};

type ConversationSummary = {
  id: string;
  customer_id: string | null;
  created_at: string;
  message_count: number;
  last_message_preview: string | null;
};

type CopilotMemory = {
  id?: string;
  text: string;
  note_type?: string;
  created_at?: string;
};

type ChatTurn = {
  id: string;
  role: "user" | "assistant";
  content: string;
  created_at: string;
  is_summary?: boolean;
  status?: string;
  tools_used?: string[];
  policy_citations?: PolicyCitation[];
  memories_used?: CopilotMemory[];
  requires_human_review?: boolean;
  no_relevant_policy_found?: boolean;
};

type CopilotAskResponse = {
  answer: string;
  status: string;
  agent_run_id: string;
  conversation_id: string;
  tools_used: string[];
  policy_citations: PolicyCitation[];
  memories_used: CopilotMemory[];
  requires_human_review: boolean;
  no_relevant_policy_found: boolean;
};

const QUICK_PROMPTS: readonly TranslationKey[] = [
  "copilot.prompts.whatNext",
  "copilot.prompts.lastAgreement",
  "copilot.prompts.whichPolicy",
];

const TOOL_LABEL_KEYS: Record<string, TranslationKey> = {
  get_receivables: "copilot.tool.get_receivables",
  calculate_risk: "copilot.tool.calculate_risk",
  calculate_priority: "copilot.tool.calculate_priority",
  get_customer_history: "copilot.tool.get_customer_history",
  get_portfolio_kpis: "copilot.tool.get_portfolio_kpis",
  forecast_cash: "copilot.tool.forecast_cash",
  retrieve_policy: "copilot.tool.retrieve_policy",
  recall_memory: "copilot.tool.recall_memory",
};

function stripPreviewMarkdown(text: string): string {
  return text
    .replace(/[*#`]+/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function renderInlineMarkdown(line: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let tokenIndex = 0;
  while ((match = pattern.exec(line)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(line.slice(lastIndex, match.index));
    }
    const token = match[0];
    if (token.startsWith("**") && token.endsWith("**")) {
      nodes.push(
        <strong key={`b-${tokenIndex}`}>{token.slice(2, -2)}</strong>,
      );
    } else if (token.startsWith("`") && token.endsWith("`")) {
      nodes.push(
        <code key={`c-${tokenIndex}`} className="le-md-code" dir="ltr">
          {token.slice(1, -1)}
        </code>,
      );
    }
    tokenIndex += 1;
    lastIndex = pattern.lastIndex;
  }
  if (lastIndex < line.length) {
    nodes.push(line.slice(lastIndex));
  }
  return nodes.length > 0 ? nodes : [line];
}

function CopilotMarkdownContent({ content }: { content: string }) {
  const lines = content.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let listItems: string[] = [];
  let listType: "ul" | "ol" | null = null;
  let blockKey = 0;

  function flushList() {
    if (!listType || listItems.length === 0) {
      return;
    }
    const items = listItems.map((item, idx) => (
      <li key={`li-${idx}`}>{renderInlineMarkdown(item)}</li>
    ));
    blocks.push(
      listType === "ol" ? (
        <ol key={`blk-${blockKey++}`} className="le-md-list le-md-olist">
          {items}
        </ol>
      ) : (
        <ul key={`blk-${blockKey++}`} className="le-md-list">
          {items}
        </ul>
      ),
    );
    listItems = [];
    listType = null;
  }

  for (const rawLine of lines) {
    const trimmed = rawLine.trim();
    if (!trimmed) {
      flushList();
      continue;
    }
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      flushList();
      blocks.push(<hr key={`blk-${blockKey++}`} className="le-md-hr" />);
      continue;
    }
    const headingMatch = /^#{1,4}\s+(.+)$/.exec(trimmed);
    if (headingMatch) {
      flushList();
      blocks.push(
        <h4 key={`blk-${blockKey++}`} className="le-md-heading">
          {renderInlineMarkdown(headingMatch[1])}
        </h4>,
      );
      continue;
    }
    const ulMatch = /^[-*•]\s+(.+)$/.exec(trimmed);
    if (ulMatch) {
      if (listType !== "ul") {
        flushList();
        listType = "ul";
      }
      listItems.push(ulMatch[1]);
      continue;
    }
    const olMatch = /^\d+[.)]\s+(.+)$/.exec(trimmed);
    if (olMatch) {
      if (listType !== "ol") {
        flushList();
        listType = "ol";
      }
      listItems.push(olMatch[1]);
      continue;
    }
    flushList();
    blocks.push(
      <p key={`blk-${blockKey++}`} className="le-md-p">
        {renderInlineMarkdown(trimmed)}
      </p>,
    );
  }
  flushList();

  return <Fragment>{blocks}</Fragment>;
}

function parseConversationSummary(value: unknown): ConversationSummary | null {
  if (
    !isRecord(value) ||
    typeof value.id !== "string" ||
    !value.id ||
    (value.customer_id !== null && typeof value.customer_id !== "string") ||
    typeof value.created_at !== "string" ||
    Number.isNaN(Date.parse(value.created_at)) ||
    typeof value.message_count !== "number" ||
    !Number.isInteger(value.message_count) ||
    (value.last_message_preview !== undefined &&
      value.last_message_preview !== null &&
      typeof value.last_message_preview !== "string")
  ) {
    return null;
  }
  return {
    id: value.id,
    customer_id: value.customer_id,
    created_at: value.created_at,
    message_count: value.message_count,
    last_message_preview:
      typeof value.last_message_preview === "string"
        ? value.last_message_preview
        : null,
  };
}

function parseConversationDetail(
  value: unknown,
): { id: string; messages: ChatTurn[] } | null {
  if (
    !isRecord(value) ||
    typeof value.id !== "string" ||
    !value.id ||
    !Array.isArray(value.messages)
  ) {
    return null;
  }
  const turns: ChatTurn[] = [];
  for (const item of value.messages) {
    if (
      !isRecord(item) ||
      typeof item.id !== "string" ||
      typeof item.content !== "string" ||
      typeof item.created_at !== "string" ||
      Number.isNaN(Date.parse(item.created_at)) ||
      typeof item.is_summary !== "boolean"
    ) {
      return null;
    }
    if (item.role === "user" || item.role === "assistant") {
      turns.push({
        id: item.id,
        role: item.role,
        content: item.content,
        created_at: item.created_at,
        is_summary: item.is_summary,
      });
    }
  }
  return { id: value.id, messages: turns };
}

function parseCopilotMemory(value: unknown): CopilotMemory | null {
  if (!isRecord(value) || typeof value.text !== "string" || !value.text.trim()) {
    return null;
  }
  return {
    ...(typeof value.id === "string" ? { id: value.id } : {}),
    text: value.text,
    ...(typeof value.note_type === "string" ? { note_type: value.note_type } : {}),
    ...(typeof value.created_at === "string"
      ? { created_at: value.created_at }
      : {}),
  };
}

function parseCopilotCitation(value: unknown): PolicyCitation | null {
  if (
    !isRecord(value) ||
    typeof value.document !== "string" ||
    !value.document.trim() ||
    (value.section !== null &&
      value.section !== undefined &&
      typeof value.section !== "string") ||
    (value.page !== null &&
      value.page !== undefined &&
      (typeof value.page !== "number" || !Number.isInteger(value.page)))
  ) {
    return null;
  }
  return {
    document: value.document,
    section: typeof value.section === "string" ? value.section : null,
    page: typeof value.page === "number" ? value.page : null,
  };
}

function parseCopilotAskResponse(value: unknown): CopilotAskResponse | null {
  if (
    !isRecord(value) ||
    typeof value.answer !== "string" ||
    typeof value.status !== "string" ||
    typeof value.agent_run_id !== "string" ||
    typeof value.conversation_id !== "string" ||
    !value.conversation_id ||
    !Array.isArray(value.tools_used) ||
    !Array.isArray(value.policy_citations) ||
    !Array.isArray(value.memories_used) ||
    typeof value.requires_human_review !== "boolean" ||
    typeof value.no_relevant_policy_found !== "boolean"
  ) {
    return null;
  }

  const toolsUsed = value.tools_used.filter(
    (tool): tool is string => typeof tool === "string" && tool.trim().length > 0,
  );
  const policyCitations = value.policy_citations
    .map(parseCopilotCitation)
    .filter((item): item is PolicyCitation => item !== null);
  const memoriesUsed = value.memories_used
    .map(parseCopilotMemory)
    .filter((item): item is CopilotMemory => item !== null);

  return {
    answer: value.answer,
    status: value.status,
    agent_run_id: value.agent_run_id,
    conversation_id: value.conversation_id,
    tools_used: toolsUsed,
    policy_citations: policyCitations,
    memories_used: memoriesUsed,
    requires_human_review: value.requires_human_review,
    no_relevant_policy_found: value.no_relevant_policy_found,
  };
}

function copilotErrorKey(
  status: number | null,
  csrfInvalid = false,
): TranslationKey {
  if (csrfInvalid) {
    return "copilot.error.csrf";
  }
  if (status === 401) {
    return "copilot.error.unauthorized";
  }
  if (status === 403) {
    return "copilot.error.forbidden";
  }
  if (status === 404) {
    return "copilot.error.notFound";
  }
  if (status === 502 || status === 503 || status === null) {
    return "copilot.error.unavailable";
  }
  return "copilot.error.generic";
}

function statusWarningKey(status: string | undefined): TranslationKey | null {
  if (!status || status === "completed") {
    return null;
  }
  if (status === "tool_limit_exceeded") {
    return "copilot.status.toolLimit";
  }
  if (status === "unverified_numbers") {
    return "copilot.status.unverifiedNumbers";
  }
  return "copilot.status.failed";
}

export function CopilotChat({
  customerId,
  reportDate = null,
  onCollapse,
}: Props) {
  const { status: authStatus, refreshSession } = useAuth();
  const { locale, t } = useLocale();
  const [threads, setThreads] = useState<ConversationSummary[]>([]);
  const [threadsLoading, setThreadsLoading] = useState(true);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [question, setQuestion] = useState("");
  const [sending, setSending] = useState(false);
  const [loadingThreadId, setLoadingThreadId] = useState<string | null>(null);
  const [errorKey, setErrorKey] = useState<TranslationKey | null>(null);
  const [lastFailedQuery, setLastFailedQuery] = useState<string | null>(null);
  const askInFlight = useRef(false);

  useEffect(() => {
    if (authStatus !== "authenticated" || !customerId) {
      return;
    }

    const controller = new AbortController();
    void (async () => {
      try {
        const data = await requestCustomerJson(
          `/bff/customers/${encodeURIComponent(customerId)}/copilot/conversations`,
          { method: "GET", signal: controller.signal },
        );
        if (controller.signal.aborted) {
          return;
        }
        if (Array.isArray(data)) {
          const parsed = data
            .map(parseConversationSummary)
            .filter((item): item is ConversationSummary => item !== null);
          setThreads(parsed);
        }
      } catch (error) {
        if (controller.signal.aborted) {
          return;
        }
        if (customerErrorCode(error) === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
      } finally {
        if (!controller.signal.aborted) {
          setThreadsLoading(false);
        }
      }
    })();

    return () => controller.abort();
  }, [authStatus, customerId, refreshSession]);

  const loadConversation = useCallback(
    async (targetConversationId: string) => {
      if (askInFlight.current) {
        return;
      }
      setErrorKey(null);
      setLoadingThreadId(targetConversationId);
      try {
        const data = await requestCustomerJson(
          `/bff/customers/${encodeURIComponent(customerId)}/copilot/conversations/${encodeURIComponent(
            targetConversationId,
          )}`,
          { method: "GET" },
        );
        const parsed = parseConversationDetail(data);
        if (!parsed) {
          throw new CustomerApiError(null);
        }
        setConversationId(parsed.id);
        setTurns(parsed.messages);
      } catch (error) {
        const code = customerErrorCode(error);
        setErrorKey(copilotErrorKey(code));
        if (code === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
      } finally {
        setLoadingThreadId(null);
      }
    },
    [customerId, refreshSession],
  );

  const startNewConversation = useCallback(() => {
    setConversationId(null);
    setTurns([]);
    setErrorKey(null);
  }, []);

  const submitQuestion = useCallback(
    async (rawQuery: string) => {
      const trimmed = rawQuery.trim();
      if (!trimmed || askInFlight.current) {
        return;
      }

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setErrorKey("copilot.error.csrf");
        return;
      }

      askInFlight.current = true;
      setSending(true);
      setErrorKey(null);
      setLastFailedQuery(null);

      try {
        const payload: Record<string, unknown> = {
          query: trimmed,
          language: locale === "ar" ? "Arabic" : "English",
        };
        if (reportDate) {
          payload.report_date = reportDate;
        }
        if (conversationId) {
          payload.conversation_id = conversationId;
        }

        const data = await requestCustomerJson(
          `/bff/customers/${encodeURIComponent(customerId)}/copilot/ask`,
          {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-CSRF-Token": csrfToken,
            },
            body: JSON.stringify(payload),
          },
        );
        const parsed = parseCopilotAskResponse(data);
        if (!parsed) {
          throw new CustomerApiError(null);
        }

        const now = new Date().toISOString();
        const userTurn: ChatTurn = {
          id: `user-${parsed.agent_run_id}`,
          role: "user",
          content: trimmed,
          created_at: now,
        };
        const assistantTurn: ChatTurn = {
          id: `assistant-${parsed.agent_run_id}`,
          role: "assistant",
          content: parsed.answer,
          created_at: now,
          status: parsed.status,
          tools_used: parsed.tools_used,
          policy_citations: parsed.policy_citations,
          memories_used: parsed.memories_used,
          requires_human_review: parsed.requires_human_review,
          no_relevant_policy_found: parsed.no_relevant_policy_found,
        };

        setConversationId(parsed.conversation_id);
        setTurns((previous) => [...previous, userTurn, assistantTurn]);
        setQuestion("");
        setThreads((previous) => {
          const existing = previous.find(
            (item) => item.id === parsed.conversation_id,
          );
          const updatedSummary: ConversationSummary = {
            id: parsed.conversation_id,
            customer_id: customerId,
            created_at: existing?.created_at ?? now,
            message_count: (existing?.message_count ?? 0) + 2,
            last_message_preview: trimmed.slice(0, 80),
          };
          return [
            updatedSummary,
            ...previous.filter((item) => item.id !== parsed.conversation_id),
          ];
        });
      } catch (error) {
        const code = customerErrorCode(error);
        const csrfInvalid =
          error instanceof CustomerApiError && error.code === "csrf_invalid";
        setErrorKey(copilotErrorKey(code, csrfInvalid));
        setLastFailedQuery(trimmed);
        if (code === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
      } finally {
        askInFlight.current = false;
        setSending(false);
      }
    },
    [conversationId, customerId, locale, refreshSession, reportDate],
  );

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void submitQuestion(question);
  }

  return (
    <section
      className="customer-panel copilot-panel le-chat-card"
      aria-labelledby="customer-copilot-title"
      aria-busy={sending || loadingThreadId !== null}
    >
      <div className="copilot-header le-chat-header">
        <div>
          <div className="customer-ai-title-wrap">
            <h2 id="customer-copilot-title" className="le-card-title">
              {t("copilot.title")}
            </h2>
          </div>
          <p className="le-card-subtitle">{t("copilot.subtitle")}</p>
        </div>
        <div className="workspace-actions">
          <button
            type="button"
            className="le-btn-secondary le-btn-sm"
            onClick={startNewConversation}
            disabled={sending}
          >
            {t("copilot.threads.new")}
          </button>
          {onCollapse && (
            <button
              type="button"
              className="le-btn-secondary le-btn-sm"
              onClick={onCollapse}
            >
              {t("copilot.toggleHide")}
            </button>
          )}
        </div>
      </div>

      {(threadsLoading || threads.length > 0) && (
        <details
          className="le-threads-accordion"
          role="region"
          aria-label={t("copilot.threads.label")}
        >
          <summary className="le-threads-summary">
            {threadsLoading
              ? t("copilot.threads.loading")
              : t("copilot.threads.toggle").replace(
                  "{count}",
                  formatNumber(threads.length, locale),
                )}
          </summary>
          {!threadsLoading && (
            <div className="copilot-threads le-chat-threads-list">
              {threads.map((thread) => (
                <button
                  key={thread.id}
                  type="button"
                  className={`copilot-thread-button${
                    conversationId === thread.id ? " is-active" : ""
                  }`}
                  disabled={sending || loadingThreadId === thread.id}
                  onClick={() => void loadConversation(thread.id)}
                >
                  <span dir="auto">
                    {thread.last_message_preview
                      ? stripPreviewMarkdown(thread.last_message_preview)
                      : t("copilot.threads.untitled")}
                  </span>{" "}
                  (
                  {t("copilot.threads.messagesCount").replace(
                    "{count}",
                    formatNumber(thread.message_count, locale),
                  )}
                  )
                </button>
              ))}
            </div>
          )}
        </details>
      )}

      <div className="le-chat-stream">
        {turns.length === 0 ? (
          <div className="le-chat-empty-center" role="status">
            <p className="le-chat-empty-title">{t("copilot.emptyTitle")}</p>
            <p className="le-chat-empty-sub">{t("copilot.empty")}</p>
            <div
              className="le-chat-starter-grid"
              role="group"
              aria-label={t("copilot.prompts.label")}
            >
              {QUICK_PROMPTS.map((promptKey) => {
                const promptText = t(promptKey);
                return (
                  <button
                    key={promptKey}
                    type="button"
                    className="le-chat-starter-btn"
                    disabled={sending}
                    onClick={() => {
                      setQuestion(promptText);
                      void submitQuestion(promptText);
                    }}
                  >
                    {promptText}
                  </button>
                );
              })}
            </div>
          </div>
        ) : (
          <ol className="copilot-messages le-chat-messages" aria-live="polite">
            {turns.map((turn) => {
              const warningKey = statusWarningKey(turn.status);
              return (
                <li
                  key={turn.id}
                  className={`copilot-turn ${
                    turn.is_summary
                      ? "copilot-turn-summary"
                      : turn.role === "user"
                        ? "copilot-turn-user"
                        : "copilot-turn-assistant"
                  }`}
                >
                  <div className="copilot-turn-header">
                    <strong>
                      {turn.role === "user"
                        ? t("copilot.role.user")
                        : t("copilot.role.assistant")}
                    </strong>
                    <time dateTime={turn.created_at}>
                      {formatDateTime(new Date(turn.created_at), locale)}
                    </time>
                  </div>

                  {turn.is_summary && (
                    <p className="customer-subtle" role="note">
                      {t("copilot.summaryNote")}
                    </p>
                  )}

                  {turn.role === "assistant" ? (
                    <div className="copilot-turn-content le-md-body" dir="auto">
                      <CopilotMarkdownContent content={turn.content} />
                    </div>
                  ) : (
                    <p className="copilot-turn-content" dir="auto">
                      {turn.content}
                    </p>
                  )}

                  {warningKey && (
                    <p className="customer-ai-review" role="alert">
                      {t(warningKey)}
                    </p>
                  )}

                  {turn.requires_human_review && (
                    <div className="copilot-badges">
                      <span className="copilot-badge copilot-badge-warning">
                        {t("copilot.requiresReview")}
                      </span>
                    </div>
                  )}

                  {turn.no_relevant_policy_found && (
                    <p className="customer-subtle">{t("copilot.noPolicyFound")}</p>
                  )}

                  {turn.tools_used && turn.tools_used.length > 0 && (
                    <div
                      className="copilot-badges"
                      aria-label={t("copilot.toolsUsed")}
                    >
                      {turn.tools_used.map((tool) => {
                        const labelKey = TOOL_LABEL_KEYS[tool];
                        return (
                          <span
                            className="copilot-badge"
                            key={tool}
                            dir={labelKey ? undefined : "ltr"}
                          >
                            {labelKey ? t(labelKey) : tool}
                          </span>
                        );
                      })}
                    </div>
                  )}

                  {turn.policy_citations && turn.policy_citations.length > 0 && (
                    <div>
                      <strong className="customer-subtle">
                        {t("copilot.citations")}
                      </strong>
                      <ul className="customer-ai-citations">
                        {turn.policy_citations.map((citation, index) => (
                          <li key={`${citation.document}-${index}`} dir="auto">
                            {citation.document}
                            {citation.section ? `, ${citation.section}` : ""}
                            {citation.page !== null
                              ? `, ${t("recommendations.page")} ${citation.page}`
                              : ""}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {turn.memories_used && turn.memories_used.length > 0 && (
                    <div>
                      <strong className="customer-subtle">
                        {t("copilot.memoriesUsed")}
                      </strong>
                      <ul className="customer-ai-citations">
                        {turn.memories_used.map((memory, index) => (
                          <li key={memory.id ?? `${index}-${memory.text}`} dir="auto">
                            {memory.text}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </li>
              );
            })}
          </ol>
        )}
      </div>

      {errorKey && (
        <div className="le-chat-error" role="alert">
          <p className="customer-error">{t(errorKey)}</p>
          {lastFailedQuery && (
            <button
              type="button"
              className="le-btn-secondary le-btn-sm"
              disabled={sending}
              onClick={() => void submitQuestion(lastFailedQuery)}
            >
              {t("copilot.retry")}
            </button>
          )}
        </div>
      )}

      {turns.length > 0 && (
        <div
          className="copilot-prompts le-chat-prompts"
          role="group"
          aria-label={t("copilot.prompts.label")}
        >
          {QUICK_PROMPTS.map((promptKey) => {
            const promptText = t(promptKey);
            return (
              <button
                key={promptKey}
                type="button"
                className="copilot-prompt-chip"
                disabled={sending}
                onClick={() => {
                  setQuestion(promptText);
                  void submitQuestion(promptText);
                }}
              >
                {promptText}
              </button>
            );
          })}
        </div>
      )}

      <form className="copilot-form le-chat-input-bar" onSubmit={handleSubmit}>
        <label htmlFor={`copilot-input-${customerId}`} className="sr-only">
          {t("copilot.input.label")}
        </label>
        <textarea
          id={`copilot-input-${customerId}`}
          rows={1}
          value={question}
          maxLength={2000}
          placeholder={t("copilot.input.placeholder")}
          disabled={sending}
          onChange={(event) => {
            setQuestion(event.target.value);
            if (errorKey) {
              setErrorKey(null);
            }
          }}
        />
        <button
          type="submit"
          className="le-btn-primary"
          disabled={sending || question.trim().length === 0}
        >
          {sending ? t("copilot.sending") : t("copilot.send")}
        </button>
      </form>
    </section>
  );
}
