"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
} from "react";
import Link from "next/link";

import { Shell } from "../../components/shell";
import { useAuth } from "../../components/auth-provider";
import type { TranslationKey } from "../../i18n/dictionaries";
import { formatDate } from "../../i18n/formatters";
import { useLocale } from "../../i18n/locale-provider";

type Customer = { id: string; name: string };
type UsedMemory = {
  id: string;
  customer_id: string;
  text: string;
  note_type: string;
  created_at: string;
  citation: { type: "customer_note"; note_id: string };
};
type Answer = {
  answer: string;
  status?: string;
  memories_used: UsedMemory[];
};

class CustomerRequestError extends Error {
  constructor(readonly status: number) {
    super("Customer request failed");
  }
}

function readCsrfToken(): string | null {
  const entry = document.cookie
    .split("; ")
    .find((cookie) => cookie.startsWith("tahseel_csrf_token="));
  const token = entry?.slice("tahseel_csrf_token=".length);
  return token && /^[a-f0-9]{64}$/.test(token) ? token : null;
}

function isCustomer(value: unknown): value is Customer {
  return (
    typeof value === "object" &&
    value !== null &&
    typeof (value as Record<string, unknown>).id === "string" &&
    typeof (value as Record<string, unknown>).name === "string"
  );
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isAnswer(value: unknown, customerId: string): value is Answer {
  if (
    !isRecord(value) ||
    typeof value.answer !== "string" ||
    (value.status !== undefined && typeof value.status !== "string") ||
    !Array.isArray(value.memories_used)
  ) {
    return false;
  }
  return value.memories_used.every((memory) => {
    if (
      !isRecord(memory) ||
      typeof memory.id !== "string" ||
      memory.customer_id !== customerId ||
      typeof memory.text !== "string" ||
      typeof memory.note_type !== "string" ||
      typeof memory.created_at !== "string" ||
      !Number.isFinite(Date.parse(memory.created_at)) ||
      !isRecord(memory.citation)
    ) {
      return false;
    }
    return (
      memory.citation.type === "customer_note" &&
      memory.citation.note_id === memory.id
    );
  });
}

function answerStatusWarningKey(status: string | undefined): TranslationKey | null {
  if (!status || status === "completed") {
    return null;
  }
  if (status === "tool_limit_exceeded") {
    return "customers.recall.statusToolLimit";
  }
  if (status === "unverified_numbers") {
    return "customers.recall.statusUnverified";
  }
  return "customers.recall.statusFailed";
}

export default function CustomersPage() {
  const { status, user, refreshSession } = useAuth();
  const { locale, t } = useLocale();
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [selectedCustomer, setSelectedCustomer] = useState("");
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [loadingCustomers, setLoadingCustomers] = useState(true);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<
    "load" | "ask" | "forbidden" | "csrf" | "unauthorized" | null
  >(null);
  const askRequestId = useRef(0);
  const activeAskController = useRef<AbortController | null>(null);

  const fetchCustomers = useCallback(async () => {
    const response = await fetch("/bff/customers", {
      cache: "no-store",
      credentials: "same-origin",
    });
    if (!response.ok) {
      throw new CustomerRequestError(response.status);
    }
    const data: unknown = await response.json();
    if (!Array.isArray(data) || !data.every(isCustomer)) {
      throw new Error("Invalid customer response");
    }
    return data;
  }, []);

  const loadCustomers = useCallback(async () => {
    setLoadingCustomers(true);
    setError(null);
    try {
      const data = await fetchCustomers();
      setCustomers(data);
      setSelectedCustomer((current) =>
        data.some((customer) => customer.id === current)
          ? current
          : (data[0]?.id ?? ""),
      );
    } catch (requestError) {
      if (
        requestError instanceof CustomerRequestError &&
        requestError.status === 401
      ) {
        setError("unauthorized");
        await refreshSession();
      } else {
        setError(
          requestError instanceof CustomerRequestError &&
            requestError.status === 403
            ? "forbidden"
            : "load",
        );
      }
    } finally {
      setLoadingCustomers(false);
    }
  }, [fetchCustomers, refreshSession]);

  useEffect(() => {
    if (status !== "authenticated") return;

    let active = true;
    async function loadInitialCustomers() {
      try {
        const data = await fetchCustomers();
        if (!active) return;
        setCustomers(data);
        setSelectedCustomer((current) =>
          data.some((customer) => customer.id === current)
            ? current
            : (data[0]?.id ?? ""),
        );
      } catch (requestError) {
        if (
          requestError instanceof CustomerRequestError &&
          requestError.status === 401
        ) {
          if (active) {
            setError("unauthorized");
          }
          await refreshSession();
        } else if (active) {
          setError(
            requestError instanceof CustomerRequestError &&
              requestError.status === 403
              ? "forbidden"
              : "load",
          );
        }
      } finally {
        if (active) setLoadingCustomers(false);
      }
    }

    void loadInitialCustomers();
    return () => {
      active = false;
    };
  }, [fetchCustomers, refreshSession, status]);

  useEffect(() => {
    return () => {
      askRequestId.current += 1;
      activeAskController.current?.abort();
    };
  }, []);

  async function askAgent(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedCustomer || asking) return;

    const csrfToken = readCsrfToken();
    if (!csrfToken) {
      setError("csrf");
      return;
    }

    const requestId = ++askRequestId.current;
    const controller = new AbortController();
    activeAskController.current?.abort();
    activeAskController.current = controller;
    setAsking(true);
    setError(null);
    setAnswer(null);
    try {
      const response = await fetch(
        `/bff/customers/${selectedCustomer}/agent/ask`,
        {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
          },
          signal: controller.signal,
          body: JSON.stringify({
            query: question,
            language: locale === "ar" ? "Arabic" : "English",
          }),
        },
      );
      if (requestId !== askRequestId.current) return;
      if (response.status === 401) {
        setError("unauthorized");
        await refreshSession({ preserveOnUnauthorized: true });
        return;
      }
      if (response.status === 403) {
        const csrfInvalid =
          response.headers.get("x-tahseel-error-code") === "csrf_invalid";
        setError(csrfInvalid ? "csrf" : "forbidden");
        return;
      }
      const data: unknown = await response.json();
      if (!response.ok || !isAnswer(data, selectedCustomer)) {
        throw new Error("Agent request failed");
      }
      setAnswer(data);
    } catch {
      if (!controller.signal.aborted && requestId === askRequestId.current) {
        setError("ask");
      }
    } finally {
      if (requestId === askRequestId.current) {
        activeAskController.current = null;
        setAsking(false);
      }
    }
  }

  if (status === "loading") {
    return (
      <section className="dashboard-message" role="status">
        {t("auth.session.loading")}
      </section>
    );
  }
  if (status === "unauthenticated") {
    return (
      <section className="dashboard-message">
        <p>{t("dashboard.authRequired")}</p>
        <Link href="/">{t("dashboard.signIn")}</Link>
      </section>
    );
  }
  if (status !== "authenticated") {
    return (
      <section className="dashboard-message" role="alert">
        {t("auth.session.error")}
      </section>
    );
  }

  const warningKey = answer ? answerStatusWarningKey(answer.status) : null;

  return (
    <Shell role={user?.role ?? "collector"} title="customers.recall.title">
      <section className="memory-workspace" aria-busy={loadingCustomers || asking}>
        <p>
          <Link className="customer-back-link" href="/customers">
            {t("customers.recall.back")}
          </Link>
        </p>
        {loadingCustomers ? (
          <p role="status">{t("customers.recall.loading")}</p>
        ) : error === "load" ? (
          <div className="dashboard-message" role="alert">
            <p>{t("customers.loadError")}</p>
            <button type="button" onClick={() => void loadCustomers()}>
              {t("auth.session.retry")}
            </button>
          </div>
        ) : customers.length === 0 && error === "unauthorized" ? (
          <p role="alert">{t("customers.recall.unauthorized")}</p>
        ) : customers.length === 0 && error === "forbidden" ? (
          <p role="alert">{t("customers.accessDenied")}</p>
        ) : customers.length === 0 ? (
          <p>{t("customers.noCustomers")}</p>
        ) : (
          <>
            <form className="memory-ask-form" onSubmit={askAgent}>
              <label>
                <span>{t("customers.select")}</span>
                <select
                  value={selectedCustomer}
                  onChange={(event) => {
                    askRequestId.current += 1;
                    activeAskController.current?.abort();
                    activeAskController.current = null;
                    setAsking(false);
                    setError(null);
                    setSelectedCustomer(event.target.value);
                    setAnswer(null);
                  }}
                  required
                >
                  <option value="" disabled>
                    {t("customers.selectPlaceholder")}
                  </option>
                  {customers.map((customer) => (
                    <option key={customer.id} value={customer.id}>
                      {customer.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                <span>{t("customers.question")}</span>
                <textarea
                  required
                  minLength={1}
                  maxLength={2000}
                  value={question}
                  placeholder={t("customers.questionPlaceholder")}
                  onChange={(event) => setQuestion(event.target.value)}
                  rows={3}
                />
              </label>
              <button type="submit" disabled={!question.trim() || asking}>
                {asking ? t("customers.asking") : t("customers.ask")}
              </button>
            </form>

            {asking && (
              <p role="status" aria-live="polite">
                {t("customers.asking")}
              </p>
            )}
            {error === "csrf" && (
              <p role="alert">{t("customers.recall.csrfError")}</p>
            )}
            {error === "unauthorized" && (
              <p role="alert">{t("customers.recall.unauthorized")}</p>
            )}
            {error === "ask" && <p role="alert">{t("customers.askError")}</p>}
            {error === "forbidden" && (
              <p role="alert">{t("customers.accessDenied")}</p>
            )}
            {answer && (
              <section className="memory-answer" aria-live="polite">
                <h2>{t("customers.answer")}</h2>
                {warningKey && (
                  <p className="customer-ai-review" role="alert">
                    {t(warningKey)}
                  </p>
                )}
                <p className="memory-answer-text" dir="auto">
                  {answer.answer}
                </p>
                <div className="memory-sources">
                  <h3>{t("customers.memoriesUsed")}</h3>
                  {answer.memories_used.length === 0 ? (
                    <p>{t("customers.noMemories")}</p>
                  ) : (
                    <ul>
                      {answer.memories_used.map((memory) => (
                        <li id={`note-${memory.id}`} key={memory.id}>
                          <blockquote dir="auto">{memory.text}</blockquote>
                          <p>
                            <time dateTime={memory.created_at}>
                              {formatDate(new Date(memory.created_at), locale)}
                            </time>
                            <span className="memory-citation">
                              {" · "}
                              <a href={`#note-${memory.id}`}>
                                {memory.citation.type === "customer_note"
                                  ? t("customers.recall.citationType.customerNote")
                                  : memory.citation.type}
                                :{" "}
                                <bdi dir="ltr">{memory.citation.note_id}</bdi>
                              </a>
                            </span>
                          </p>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </section>
            )}
          </>
        )}
      </section>
    </Shell>
  );
}
