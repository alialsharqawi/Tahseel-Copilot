"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import Link from "next/link";

import { Shell } from "../components/shell";
import { useAuth } from "../components/auth-provider";
import { useLocale } from "../i18n/locale-provider";
import type { Locale, TranslationKey } from "../i18n/dictionaries";

type DateRange = {
  reportDate: string;
  periodStart: string;
  periodEnd: string;
};

type Availability = "available" | "unavailable";
type DecimalString = string;

type DashboardMetric = {
  availability: Availability;
  value: DecimalString | null;
  reason: string | null;
};

type DashboardResponse = {
  report_date: string;
  period_start: string;
  period_end: string;
  data_state: "available" | "empty";
  kpis: {
    availability: "available";
    total_receivables: DecimalString;
    overdue_receivables: DecimalString;
    overdue_ratio: DecimalString | null;
    disputed_outstanding: DecimalString;
    adbt_days: DecimalString | null;
    dso: {
      value: DecimalString | null;
      opening_ar_assumed: boolean;
      null_reason: "zero_credit_sales" | null;
    };
    high_risk_exposure: DashboardMetric;
  };
  expected_cash: {
    availability: Availability;
    reason: string | null;
    next_7_days: {
      low: DecimalString | null;
      expected: DecimalString | null;
      high: DecimalString | null;
      confidence: string | null;
    };
    next_30_days: {
      low: DecimalString | null;
      expected: DecimalString | null;
      high: DecimalString | null;
      confidence: string | null;
    };
  };
  aging: {
    availability: "available";
    buckets: Array<{
      key: string;
      lower_day: number | null;
      upper_day: number | null;
      total: DecimalString;
      disputed: DecimalString;
    }>;
  };
  top_accounts: {
    availability: "available";
    ordering: "overdue_amount_descending";
    items: Array<{
      customer_id: string;
      customer_name: string;
      overdue_amount: DecimalString;
      disputed_overdue_amount: DecimalString;
    }>;
  };
};

type LoadState = "loading" | "loaded" | "error";
type LoadError = "forbidden" | "invalid" | "unavailable" | "failed" | "unauthorized";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isDecimalString(value: unknown): value is DecimalString {
  return typeof value === "string" && /^-?\d+(?:\.\d+)?$/.test(value);
}

function isNullableDecimalString(
  value: unknown,
): value is DecimalString | null {
  return value === null || isDecimalString(value);
}

function isAvailability(value: unknown): value is Availability {
  return value === "available" || value === "unavailable";
}

function isDashboardMetric(value: unknown): value is DashboardMetric {
  return (
    isRecord(value) &&
    isAvailability(value.availability) &&
    isNullableDecimalString(value.value) &&
    (value.reason === null || typeof value.reason === "string")
  );
}

function isDashboardResponse(value: unknown): value is DashboardResponse {
  if (
    !isRecord(value) ||
    typeof value.report_date !== "string" ||
    typeof value.period_start !== "string" ||
    typeof value.period_end !== "string" ||
    (value.data_state !== "available" && value.data_state !== "empty") ||
    !isRecord(value.kpis) ||
    !isRecord(value.kpis.dso) ||
    value.kpis.availability !== "available" ||
    !isDecimalString(value.kpis.total_receivables) ||
    !isDecimalString(value.kpis.overdue_receivables) ||
    !isNullableDecimalString(value.kpis.overdue_ratio) ||
    !isDecimalString(value.kpis.disputed_outstanding) ||
    !isNullableDecimalString(value.kpis.adbt_days) ||
    !isNullableDecimalString(value.kpis.dso.value) ||
    typeof value.kpis.dso.opening_ar_assumed !== "boolean" ||
    (value.kpis.dso.null_reason !== null &&
      value.kpis.dso.null_reason !== "zero_credit_sales") ||
    !isDashboardMetric(value.kpis.high_risk_exposure) ||
    !isRecord(value.expected_cash) ||
    !isAvailability(value.expected_cash.availability) ||
    (value.expected_cash.reason !== null &&
      typeof value.expected_cash.reason !== "string") ||
    !isRecord(value.expected_cash.next_7_days) ||
    !isRecord(value.expected_cash.next_30_days) ||
    !isRecord(value.aging) ||
    value.aging.availability !== "available" ||
    !Array.isArray(value.aging.buckets) ||
    !isRecord(value.top_accounts) ||
    value.top_accounts.availability !== "available" ||
    value.top_accounts.ordering !== "overdue_amount_descending" ||
    !Array.isArray(value.top_accounts.items)
  ) {
    return false;
  }

  const isForecastWindow = (window: unknown): boolean =>
    isRecord(window) &&
    isNullableDecimalString(window.low) &&
    isNullableDecimalString(window.expected) &&
    isNullableDecimalString(window.high) &&
    (window.confidence === null || typeof window.confidence === "string");

  return (
    isForecastWindow(value.expected_cash.next_7_days) &&
    isForecastWindow(value.expected_cash.next_30_days) &&
    value.aging.buckets.every(
      (bucket) =>
        isRecord(bucket) &&
        typeof bucket.key === "string" &&
        (bucket.lower_day === null || Number.isInteger(bucket.lower_day)) &&
        (bucket.upper_day === null || Number.isInteger(bucket.upper_day)) &&
        isDecimalString(bucket.total) &&
        isDecimalString(bucket.disputed),
    ) &&
    value.top_accounts.items.every(
      (account) =>
        isRecord(account) &&
        typeof account.customer_id === "string" &&
        typeof account.customer_name === "string" &&
        isDecimalString(account.overdue_amount) &&
        isDecimalString(account.disputed_overdue_amount),
    )
  );
}

function formatUtcDate(value: Date): string {
  const year = String(value.getUTCFullYear()).padStart(4, "0");
  const month = String(value.getUTCMonth() + 1).padStart(2, "0");
  const day = String(value.getUTCDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function defaultDateRange(): DateRange {
  const today = new Date();
  const periodStart = new Date(today);
  periodStart.setUTCDate(periodStart.getUTCDate() - 29);
  const reportDate = formatUtcDate(today);

  return {
    reportDate,
    periodStart: formatUtcDate(periodStart),
    periodEnd: reportDate,
  };
}

function isValidDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    return false;
  }

  const parsed = new Date(`${value}T00:00:00.000Z`);
  return (
    !Number.isNaN(parsed.getTime()) &&
    parsed.toISOString().slice(0, 10) === value
  );
}

/** Compact money for display; the exact decimal string is kept on hover/focus. */
function formatMoneyCompact(
  value: DecimalString,
  locale: Locale,
  currency: string,
): string {
  const num = Number(value);
  const abs = Math.abs(num);
  let scaled: string;
  let suffix = "";

  if (abs >= 1e12) {
    scaled = (num / 1e12).toFixed(1);
    suffix = "T";
  } else if (abs >= 1e9) {
    scaled = (num / 1e9).toFixed(1);
    suffix = "B";
  } else if (abs >= 1e6) {
    scaled = (num / 1e6).toFixed(1);
    suffix = "M";
  } else if (abs >= 1e3) {
    scaled = (num / 1e3).toFixed(1);
    suffix = "K";
  } else {
    scaled = num.toFixed(2);
  }

  return `${currency} ${scaled}${suffix}`;
}

function MoneyAmount({
  value,
  locale,
  currency,
}: {
  value: DecimalString;
  locale: Locale;
  currency: string;
}) {
  const exactAmount = `${currency} ${value}`;

  return (
    <span
      className="dashboard-money"
      dir="ltr"
      tabIndex={0}
      aria-label={exactAmount}
      data-exact={exactAmount}
    >
      <span aria-hidden="true">
        {formatMoneyCompact(value, locale, currency)}
      </span>
    </span>
  );
}

function formatPercentage(value: DecimalString | null): string {
  if (value === null || !/^-?\d+(?:\.\d+)?$/.test(value)) {
    return "N/A";
  }

  const negative = value.startsWith("-");
  const unsigned = negative ? value.slice(1) : value;
  const [whole, fraction = ""] = unsigned.split(".");
  const digits = `${whole}${fraction}`;
  const percentDecimalPosition = whole.length + 2;
  const paddedDigits = digits.padEnd(percentDecimalPosition, "0");
  const integer = paddedDigits
    .slice(0, percentDecimalPosition)
    .replace(/^0+(?=\d)/, "");
  const decimal = paddedDigits.slice(percentDecimalPosition).replace(/0+$/, "");
  const amount = decimal ? `${integer}.${decimal}` : integer;

  return `${negative ? "-" : ""}${amount}%`;
}

function formatBucketLabel(
  bucket: DashboardResponse["aging"]["buckets"][number],
  t: (key: TranslationKey) => string,
): string {
  if (bucket.key === "Current") {
    return t("dashboard.aging.current");
  }
  if (bucket.upper_day === null && bucket.lower_day !== null) {
    return t("dashboard.aging.overDays").replace(
      "{days}",
      String(bucket.lower_day - 1),
    );
  }
  return `${bucket.lower_day}–${bucket.upper_day} ${t("dashboard.aging.days")}`;
}

export default function ExecutiveDashboardPage() {
  const { locale, t } = useLocale();
  const { status: authStatus, user, refreshSession } = useAuth();
  const [initialDates] = useState(defaultDateRange);
  const [draftDates, setDraftDates] = useState<DateRange>(initialDates);
  const [appliedDates, setAppliedDates] = useState<DateRange>(initialDates);
  const [dateError, setDateError] = useState(false);
  const [loadState, setLoadState] = useState<LoadState>("loading");
  const [loadError, setLoadError] = useState<LoadError>("failed");
  const [dashboard, setDashboard] = useState<DashboardResponse | null>(null);
  const [retryCount, setRetryCount] = useState(0);

  const canViewDashboard =
    user?.role === "owner" || user?.role === "finance_manager";

  useEffect(() => {
    if (
      authStatus !== "authenticated" ||
      !canViewDashboard
    ) {
      return;
    }

    const controller = new AbortController();
    const dates = appliedDates;

    async function loadDashboard() {
      const query = new URLSearchParams({
        report_date: dates.reportDate,
        period_start: dates.periodStart,
        period_end: dates.periodEnd,
      });

      try {
        const response = await fetch(
          `/bff/dashboard/executive?${query.toString()}`,
          {
            method: "GET",
            cache: "no-store",
            credentials: "same-origin",
            signal: controller.signal,
          },
        );

        if (response.status === 401) {
          await refreshSession();
          if (!controller.signal.aborted) {
            setLoadError("unauthorized");
            setLoadState("error");
          }
          return;
        }

        if (!response.ok) {
          setLoadError(
            response.status === 403
              ? "forbidden"
              : response.status === 400 || response.status === 422
                ? "invalid"
                : response.status === 502 || response.status === 503
                  ? "unavailable"
                  : "failed",
          );
          setLoadState("error");
          return;
        }

        const data: unknown = await response.json();
        if (!isDashboardResponse(data)) {
          setLoadError("failed");
          setLoadState("error");
          return;
        }

        setDashboard(data);
        setLoadState("loaded");
      } catch {
        if (!controller.signal.aborted) {
          setLoadError("unavailable");
          setLoadState("error");
        }
      }
    }

    void loadDashboard();

    return () => controller.abort();
  }, [
    appliedDates,
    authStatus,
    canViewDashboard,
    refreshSession,
    retryCount,
  ]);

  function applyDateRange(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();

    if (
      !draftDates ||
      !isValidDate(draftDates.reportDate) ||
      !isValidDate(draftDates.periodStart) ||
      !isValidDate(draftDates.periodEnd) ||
      draftDates.periodStart > draftDates.periodEnd ||
      draftDates.reportDate < draftDates.periodStart ||
      draftDates.reportDate > draftDates.periodEnd
    ) {
      setDateError(true);
      return;
    }

    setDateError(false);
    setDashboard(null);
    setLoadState("loading");
    setAppliedDates({ ...draftDates });
  }

  const retryDashboard = useCallback(() => {
    setDashboard(null);
    setLoadState("loading");
    setRetryCount((current) => current + 1);
  }, []);

  const loadErrorKey = {
    forbidden: "dashboard.error.forbidden",
    invalid: "dashboard.error.invalid",
    unavailable: "dashboard.error.unavailable",
    failed: "dashboard.error.generic",
    unauthorized: "dashboard.error.unauthorized",
  } as const;

  return (
    <>
      {authStatus === "loading" && (
        <section className="dashboard-message" role="status" aria-live="polite">
          {t("auth.session.loading")}
        </section>
      )}

      {authStatus === "error" && (
        <section className="dashboard-message">
          <p role="alert">{t("auth.session.error")}</p>
          <button type="button" onClick={() => void refreshSession()}>
            {t("auth.session.retry")}
          </button>
        </section>
      )}

      {authStatus === "unauthenticated" && (
        <section className="dashboard-message">
          <p>{t("dashboard.authRequired")}</p>
          <Link href="/">{t("dashboard.signIn")}</Link>
        </section>
      )}

      {authStatus === "authenticated" && (
        <Shell role={user?.role ?? "collector"} title="dashboard.title">
          {!canViewDashboard && (
            <section className="dashboard-message">
              <p role="alert">{t("dashboard.noPermission")}</p>
            </section>
          )}

          {canViewDashboard && (
            <>
              <form className="dashboard-date-form" onSubmit={applyDateRange}>
                <label>
                  {t("dashboard.filters.reportDate")}
                  <input
                    type="date"
                    required
                    value={draftDates?.reportDate ?? ""}
                    onChange={(event) =>
                      setDraftDates((current) =>
                        current
                          ? { ...current, reportDate: event.target.value }
                          : current,
                      )
                    }
                  />
                </label>
                <label>
                  {t("dashboard.filters.periodStart")}
                  <input
                    type="date"
                    required
                    value={draftDates?.periodStart ?? ""}
                    onChange={(event) =>
                      setDraftDates((current) =>
                        current
                          ? { ...current, periodStart: event.target.value }
                          : current,
                      )
                    }
                  />
                </label>
                <label>
                  {t("dashboard.filters.periodEnd")}
                  <input
                    type="date"
                    required
                    value={draftDates?.periodEnd ?? ""}
                    onChange={(event) =>
                      setDraftDates((current) =>
                        current
                          ? { ...current, periodEnd: event.target.value }
                          : current,
                      )
                    }
                  />
                </label>
                <button type="submit">
                  {t("dashboard.filters.apply")}
                </button>
              </form>

              {dateError && (
                <p className="dashboard-error" role="alert">
                  {t("dashboard.filters.invalid")}
                </p>
              )}

              {loadState === "loading" && (
                <section className="dashboard-message" role="status" aria-live="polite">
                  {t("dashboard.loading")}
                </section>
              )}

              {loadState === "error" && (
                <section className="dashboard-message">
                  <p className="dashboard-error" role="alert">
                    {t(loadErrorKey[loadError])}
                  </p>
                  <button type="button" onClick={retryDashboard}>
                    {t("dashboard.retry")}
                  </button>
                </section>
              )}

              {loadState === "loaded" && dashboard && (
                <>
                  {dashboard.data_state === "empty" && (
                    <p className="dashboard-empty" role="status">
                      {t("dashboard.empty")}
                    </p>
                  )}

                  <section
                    className="dashboard-metrics"
                    aria-label={t("dashboard.metrics")}
                  >
                    <article className="dashboard-card kpi">
                      <h2>{t("dashboard.metric.totalReceivables")}</h2>
                      <p className="dashboard-value">
                        <MoneyAmount
                          value={dashboard.kpis.total_receivables}
                          locale={locale}
                          currency={t("dashboard.currency")}
                        />
                      </p>
                      <p className="dashboard-subtitle">
                        {t("dashboard.metric.subtitleTotalReceivables")}
                      </p>
                    </article>
                    <article className="dashboard-card kpi">
                      <h2>{t("dashboard.metric.overdueReceivables")}</h2>
                      <p className="dashboard-value">
                        <MoneyAmount
                          value={dashboard.kpis.overdue_receivables}
                          locale={locale}
                          currency={t("dashboard.currency")}
                        />
                      </p>
                      <p className="dashboard-subtitle">
                        {t("dashboard.metric.subtitleOverdue").replace(
                          "{ratio}",
                          formatPercentage(dashboard.kpis.overdue_ratio),
                        )}
                      </p>
                    </article>
                    <article className="dashboard-card kpi">
                      <h2>{t("dashboard.metric.highRiskExposure")}</h2>
                      <p className="dashboard-value">
                        {dashboard.kpis.high_risk_exposure.availability === "available" &&
                        dashboard.kpis.high_risk_exposure.value !== null
                          ? <MoneyAmount
                              value={dashboard.kpis.high_risk_exposure.value}
                              locale={locale}
                              currency={t("dashboard.currency")}
                            />
                          : t("dashboard.notAvailable")}
                      </p>
                      <p className="dashboard-subtitle">
                        {t("dashboard.metric.subtitleHighRisk")}
                      </p>
                    </article>
                    <article className="dashboard-card kpi">
                      <h2>{t("dashboard.metric.adbt")}</h2>
                      <p className="dashboard-value" dir="ltr">
                        {dashboard.kpis.adbt_days === null
                          ? t("dashboard.notAvailable")
                          : `${Math.trunc(Number(dashboard.kpis.adbt_days))} ${t(
                              "dashboard.days",
                            )}`}
                      </p>
                      <p className="dashboard-subtitle">
                        {dashboard.kpis.dso.value === null
                          ? t("dashboard.na")
                          : t("dashboard.metric.dsoSecondary").replace(
                              "{dso}",
                              Math.trunc(
                                Number(dashboard.kpis.dso.value),
                              ).toString(),
                            )}
                      </p>
                      {dashboard.kpis.dso.opening_ar_assumed && (
                        <p className="dashboard-subtotal-note">
                          {t("dashboard.dso.assumed")}
                        </p>
                      )}
                    </article>
                  </section>

                  <section className="dashboard-card dashboard-section">
                    <h2>{t("dashboard.expectedCash.title")}</h2>
                    <div className="dashboard-forecast">
                      {[7, 30].map((days) => (
                        <article key={days}>
                          <h3>
                            {days === 7
                              ? t("dashboard.expectedCash.sevenDays")
                              : t("dashboard.expectedCash.thirtyDays")}
                          </h3>
                          {(() => {
                            const window =
                              days === 7
                                ? dashboard.expected_cash.next_7_days
                                : dashboard.expected_cash.next_30_days;
                            const expected = window.expected;
                            const available =
                              dashboard.expected_cash.availability === "available" &&
                              expected !== null;

                            return (
                              <>
                                <p>
                                  {available && expected !== null
                                    ? <MoneyAmount
                                        value={expected}
                                        locale={locale}
                                        currency={t("dashboard.currency")}
                                      />
                                    : t("dashboard.notAvailable")}
                                </p>
                                <p>
                                  {t("dashboard.expectedCash.range")}:{" "}
                                  {available &&
                                  window.low !== null &&
                                  window.high !== null
                                    ? <>
                                        <MoneyAmount
                                          value={window.low}
                                          locale={locale}
                                          currency={t("dashboard.currency")}
                                        />{" "}
                                        –{" "}
                                        <MoneyAmount
                                          value={window.high}
                                          locale={locale}
                                          currency={t("dashboard.currency")}
                                        />
                                      </>
                                    : t("dashboard.notAvailable")}
                                </p>
                                <p>
                                  {t("dashboard.expectedCash.confidence")}:{" "}
                                  {available && window.confidence !== null
                                    ? window.confidence
                                    : t("dashboard.notAvailable")}
                                </p>
                              </>
                            );
                          })()}
                        </article>
                      ))}
                    </div>
                  </section>

                  <section className="dashboard-card dashboard-section">
                    <h2>{t("dashboard.aging.title")}</h2>
                    <div className="dashboard-table-scroll">
                      <table>
                        <thead>
                          <tr>
                            <th scope="col">{t("dashboard.aging.bucket")}</th>
                            <th scope="col">{t("dashboard.aging.total")}</th>
                            <th scope="col">{t("dashboard.aging.disputed")}</th>
                          </tr>
                        </thead>
                        <tbody>
                          {dashboard.aging.buckets.map((bucket) => (
                            <tr key={bucket.key}>
                              <th scope="row">
                                {formatBucketLabel(bucket, t)}
                              </th>
                              <td>
                                <MoneyAmount
                                  value={bucket.total}
                                  locale={locale}
                                  currency={t("dashboard.currency")}
                                />
                              </td>
                              <td>
                                <MoneyAmount
                                  value={bucket.disputed}
                                  locale={locale}
                                  currency={t("dashboard.currency")}
                                />
                                <small className="dashboard-subtotal-note">
                                  {t("dashboard.aging.includedInTotal")}
                                </small>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </section>

                  <section className="dashboard-card dashboard-section">
                    <h2>{t("dashboard.topAccounts.title")}</h2>
                    {dashboard.top_accounts.items.length === 0 ? (
                      <p>{t("dashboard.topAccounts.empty")}</p>
                    ) : (
                      <div className="dashboard-table-scroll">
                        <table>
                          <thead>
                            <tr>
                              <th scope="col">{t("dashboard.topAccounts.rank")}</th>
                              <th scope="col">
                                {t("dashboard.topAccounts.customer")}
                              </th>
                              <th scope="col">
                                {t("dashboard.topAccounts.overdue")}
                              </th>
                              <th scope="col">
                                {t("dashboard.topAccounts.disputed")}
                              </th>
                            </tr>
                          </thead>
                          <tbody>
                            {dashboard.top_accounts.items
                              .slice(0, 5)
                              .map((account, index) => (
                                <tr key={account.customer_id}>
                                  <td>{index + 1}</td>
                                  <th scope="row">{account.customer_name}</th>
                                  <td>
                                    <MoneyAmount
                                      value={account.overdue_amount}
                                      locale={locale}
                                      currency={t("dashboard.currency")}
                                    />
                                  </td>
                                  <td>
                                    <MoneyAmount
                                      value={account.disputed_overdue_amount}
                                      locale={locale}
                                      currency={t("dashboard.currency")}
                                    />
                                    <small className="dashboard-subtotal-note">
                                      {t("dashboard.aging.includedInTotal")}
                                    </small>
                                  </td>
                                </tr>
                              ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </section>
                </>
              )}
            </>
          )}
        </Shell>
      )}
    </>
  );
}

