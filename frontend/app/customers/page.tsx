"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import Link from "next/link";

import { Shell } from "../components/shell";
import { useAuth } from "../components/auth-provider";
import { useLocale } from "../i18n/locale-provider";

type Customer = { id: string; name: string };
type UsedMemory = {
  id: string;
  text: string;
  note_type: string;
  created_at: string;
  citation: { type: string; note_id: string };
};
type Answer = { answer: string; memories_used: UsedMemory[] };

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

function isAnswer(value: unknown): value is Answer {
  return (
    typeof value === "object" &&
    value !== null &&
    typeof (value as Record<string, unknown>).answer === "string" &&
    Array.isArray((value as Record<string, unknown>).memories_used) &&
    (value as Record<string, unknown>).memories_used.every((memory) =>
      typeof memory === "object" &&
      memory !== null &&
      typeof (memory as Record<string, unknown>).id === "string" &&
      typeof (memory as Record<string, unknown>).text === "string" &&
      typeof (memory as Record<string, unknown>).created_at === "string" &&
      typeof (memory as Record<string, unknown>).citation === "object",
    )
  );
}

export default function CustomersPage() {
  const { status, user } = useAuth();
  const { locale, t } = useLocale();
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [selectedCustomer, setSelectedCustomer] = useState("");
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [loadingCustomers, setLoadingCustomers] = useState(true);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<"load" | "ask" | null>(null);

  const fetchCustomers = useCallback(async () => {
    const response = await fetch("/bff/customers", {
      cache: "no-store",
      credentials: "same-origin",
    });
    const data: unknown = await response.json();
    if (!response.ok || !Array.isArray(data) || !data.every(isCustomer)) {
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
    } catch {
      setError("load");
    } finally {
      setLoadingCustomers(false);
    }
  }, [fetchCustomers]);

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
      } catch {
        if (active) setError("load");
      } finally {
        if (active) setLoadingCustomers(false);
      }
    }

    void loadInitialCustomers();
    return () => {
      active = false;
    };
  }, [fetchCustomers, status]);

  async function askAgent(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const csrfToken = readCsrfToken();
    if (!selectedCustomer || !csrfToken || asking) return;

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
          body: JSON.stringify({
            query: question,
            language: locale === "ar" ? "Arabic" : "English",
          }),
        },
      );
      const data: unknown = await response.json();
      if (!response.ok || !isAnswer(data)) throw new Error("Agent request failed");
      setAnswer(data);
    } catch {
      setError("ask");
    } finally {
      setAsking(false);
    }
  }

  if (status === "loading") {
    return <section className="dashboard-message" role="status">{t("auth.session.loading")}</section>;
  }
  if (status === "unauthenticated") {
    return <section className="dashboard-message"><p>{t("dashboard.authRequired")}</p><Link href="/">{t("dashboard.signIn")}</Link></section>;
  }
  if (status !== "authenticated") {
    return <section className="dashboard-message" role="alert">{t("auth.session.error")}</section>;
  }

  return (
    <Shell role={user?.role ?? "collector"} title="customers.title">
      <section className="memory-workspace" aria-busy={loadingCustomers || asking}>
        {loadingCustomers ? (
          <p role="status">{t("customers.loading")}</p>
        ) : error === "load" ? (
          <div className="dashboard-message" role="alert">
            <p>{t("customers.loadError")}</p>
            <button type="button" onClick={() => void loadCustomers()}>{t("auth.session.retry")}</button>
          </div>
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
                    setSelectedCustomer(event.target.value);
                    setAnswer(null);
                  }}
                  required
                >
                  <option value="" disabled>{t("customers.selectPlaceholder")}</option>
                  {customers.map((customer) => (
                    <option key={customer.id} value={customer.id}>{customer.name}</option>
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

            {asking && <p role="status" aria-live="polite">{t("customers.asking")}</p>}
            {error === "ask" && <p role="alert">{t("customers.askError")}</p>}
            {answer && (
              <section className="memory-answer" aria-live="polite">
                <h2>{t("customers.answer")}</h2>
                <p className="memory-answer-text" dir="auto">{answer.answer}</p>
                <div className="memory-sources">
                  <h3>{t("customers.memoriesUsed")}</h3>
                  {answer.memories_used.length === 0 ? (
                    <p>{t("customers.noMemories")}</p>
                  ) : (
                    <ul>
                      {answer.memories_used.map((memory) => (
                        <li key={memory.id}>
                          <blockquote dir="auto">{memory.text}</blockquote>
                          <p>
                            <time dateTime={memory.created_at}>
                              {new Intl.DateTimeFormat(locale, { dateStyle: "medium" }).format(new Date(memory.created_at))}
                            </time>
                            <span className="memory-citation"> · {memory.citation.type}: {memory.citation.note_id}</span>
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
