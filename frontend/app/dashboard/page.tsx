"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { LanguageSwitcher } from "../components/language-switcher";
import {
  DashboardApiError,
  DashboardAuthError,
  fetchExecutiveDashboard,
  getAccessToken,
  type DashboardForecastWindow,
  type ExecutiveDashboardResponse,
} from "./dashboard-api";
import { formatCurrency, formatDate, formatNumber } from "../i18n/formatters";
import { useLocale } from "../i18n/locale-provider";
import type { TranslationKey } from "../i18n/dictionaries";

type DashboardState =
  | { status: "loading" }
  | { status: "error"; error: Error }
  | { status: "loaded"; data: ExecutiveDashboardResponse };

type DashboardTranslationKey = Extract<TranslationKey, `dashboard.${string}`>;
type DashboardTranslator = (key: DashboardTranslationKey) => string;

const agingTranslationKeys: Record<string, DashboardTranslationKey> = {
  Current: "dashboard.aging.Current",
  "1-30": "dashboard.aging.1-30",
  "31-60": "dashboard.aging.31-60",
  "61-90": "dashboard.aging.61-90",
  "Over 90": "dashboard.aging.90+",
};

const reasonTranslationKeys: Record<string, DashboardTranslationKey> = {
  forecast_service_not_implemented: "dashboard.reason.forecast_service_not_implemented",
  risk_service_not_implemented: "dashboard.reason.risk_service_not_implemented",
  zero_credit_sales: "dashboard.reason.zero_credit_sales",
};

function formatDateValue(value: string, locale: "en" | "ar"): string {
  return formatDate(new Date(`${value}T12:00:00`), locale);
}

function amount(value: string, locale: "en" | "ar"): string {
  return formatCurrency(Number(value), locale);
}

function dayValue(value: string, locale: "en" | "ar"): string {
  return formatNumber(Number(value), locale);
}

function percentValue(value: string, locale: "en" | "ar"): string {
  return new Intl.NumberFormat(locale === "ar" ? "ar-EG" : "en-EG", {
    numberingSystem: "latn",
    style: "percent",
    maximumFractionDigits: 2,
  }).format(Number(value));
}

function reasonLabel(reason: string | null, t: DashboardTranslator): string {
  if (!reason) {
    return "";
  }
  const key = reasonTranslationKeys[reason];
  return key ? t(key) : reason;
}

function MetricCard({
  label,
  value,
  detail,
}: {
  label: string;
  value: string;
  detail?: string;
}) {
  return (
    <div className="dashboard-kpi">
      <dt>{label}</dt>
      <dd>
        <bdi>{value}</bdi>
      </dd>
      {detail ? <p>{detail}</p> : null}
    </div>
  );
}

function ForecastValue({
  value,
  locale,
  unavailable,
}: {
  value: string | null;
  locale: "en" | "ar";
  unavailable: string;
}) {
  return <bdi>{value === null ? unavailable : amount(value, locale)}</bdi>;
}

function ForecastTable({
  next7,
  next30,
  locale,
  t,
}: {
  next7: DashboardForecastWindow;
  next30: DashboardForecastWindow;
  locale: "en" | "ar";
  t: DashboardTranslator;
}) {
  const unavailable = t("dashboard.valueUnavailable");
  const rows = [
    { label: t("dashboard.next7Days"), window: next7 },
    { label: t("dashboard.next30Days"), window: next30 },
  ];

  return (
    <div className="dashboard-table-wrap">
      <table>
        <caption className="visually-hidden">{t("dashboard.expectedCash")}</caption>
        <thead>
          <tr>
            <th scope="col">{t("dashboard.period")}</th>
            <th scope="col">{t("dashboard.expected")}</th>
            <th scope="col">{t("dashboard.range")}</th>
            <th scope="col">{t("dashboard.confidence")}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(({ label, window }) => (
            <tr key={label}>
              <th scope="row">{label}</th>
              <td>
                <ForecastValue value={window.expected} locale={locale} unavailable={unavailable} />
              </td>
              <td>
                <bdi>
                  {window.low === null || window.high === null
                    ? unavailable
                    : `${amount(window.low, locale)} – ${amount(window.high, locale)}`}
                </bdi>
              </td>
              <td>{window.confidence ?? unavailable}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function ExecutiveDashboardPage() {
  const { locale, t } = useLocale();
  const [state, setState] = useState<DashboardState>({ status: "loading" });

  const loadDashboard = useCallback((signal?: AbortSignal) => {
    return fetchExecutiveDashboard(getAccessToken(), signal).then(
      (data) => setState({ status: "loaded", data }),
      (error: unknown) => {
        if (error instanceof Error && error.name === "AbortError") {
          return;
        }
        setState({
          status: "error",
          error:
            error instanceof Error ? error : new Error("The dashboard request failed."),
        });
      },
    );
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadDashboard(controller.signal);
    return () => controller.abort();
  }, [loadDashboard]);

  const retry = () => {
    setState({ status: "loading" });
    void loadDashboard();
  };

  const dashboard = state.status === "loaded" ? state.data : null;
  const buckets = dashboard?.aging.buckets ?? [];
  const largestBucket = Math.max(0, ...buckets.map((bucket) => Number(bucket.total)));

  function bucketLabel(key: string): string {
    const translationKey = agingTranslationKeys[key];
    return translationKey ? t(translationKey) : key;
  }

  function metricValue(value: string | null): string {
    return value === null
      ? t("dashboard.valueUnavailable")
      : dayValue(value, locale);
  }

  function unavailableReason(reason: string | null): string {
    if (!reason) {
      return t("dashboard.reasonNotProvided");
    }
    return `${reasonLabel(reason, t)} (${reason})`;
  }

  return (
    <>
      <header className="app-header dashboard-header">
        <Link className="brand" href="/">
          {t("brand")}
        </Link>
        <LanguageSwitcher />
      </header>
      <main
        className="dashboard-main"
        lang={locale}
        dir={locale === "ar" ? "rtl" : "ltr"}
      >
        <div className="dashboard-title">
          <h1>{t("dashboard.title")}</h1>
          {dashboard ? (
            <p>
              <span>
                {t("dashboard.reportDate")}:{" "}
                <bdi>{formatDateValue(dashboard.report_date, locale)}</bdi>
              </span>
              <span>
                {t("dashboard.reportingPeriod")}:{" "}
                <bdi>
                  {formatDateValue(dashboard.period_start, locale)} –{" "}
                  {formatDateValue(dashboard.period_end, locale)}
                </bdi>
              </span>
            </p>
          ) : null}
        </div>

        {state.status === "loading" ? (
          <p className="dashboard-message" role="status" aria-live="polite">
            {t("dashboard.loading")}
          </p>
        ) : null}

        {state.status === "error" ? (
          <section className="dashboard-message dashboard-error" role="alert">
            <h2>
              {state.error instanceof DashboardAuthError
                ? t("dashboard.authRequired")
                : state.error instanceof DashboardApiError && state.error.status === 403
                  ? t("dashboard.forbidden")
                  : state.error instanceof DashboardApiError && state.error.status === 401
                    ? t("dashboard.sessionExpired")
                    : t("dashboard.apiError")}
            </h2>
            <p>{t("dashboard.authHelp")}</p>
            <button type="button" onClick={retry}>
              {t("dashboard.retry")}
            </button>
          </section>
        ) : null}

        {dashboard ? (
          <>
            {dashboard.data_state === "empty" ? (
              <p className="dashboard-message dashboard-empty" role="status">
                {t("dashboard.emptyData")}
              </p>
            ) : null}

            <section aria-labelledby="dashboard-kpis-title">
              <h2 id="dashboard-kpis-title" className="visually-hidden">
                {t("dashboard.keyMetrics")}
              </h2>
              <dl className="dashboard-kpis">
                <MetricCard
                  label={t("dashboard.totalReceivables")}
                  value={amount(dashboard.kpis.total_receivables, locale)}
                  detail={t("dashboard.outstandingAllCustomers")}
                />
                <MetricCard
                  label={t("dashboard.overdueReceivables")}
                  value={amount(dashboard.kpis.overdue_receivables, locale)}
                />
                <MetricCard
                  label={t("dashboard.overdueRatio")}
                  value={
                    dashboard.kpis.overdue_ratio === null
                      ? t("dashboard.valueUnavailable")
                      : percentValue(dashboard.kpis.overdue_ratio, locale)
                  }
                />
                <MetricCard
                  label={t("dashboard.disputedOutstanding")}
                  value={amount(dashboard.kpis.disputed_outstanding, locale)}
                  detail={t("dashboard.disputedIncludedNote")}
                />
                <MetricCard
                  label={t("dashboard.adbt")}
                  value={metricValue(dashboard.kpis.adbt_days)}
                  detail={dashboard.kpis.adbt_days === null ? undefined : t("dashboard.days")}
                />
                <MetricCard
                  label={t("dashboard.dso")}
                  value={metricValue(dashboard.kpis.dso.value)}
                  detail={
                    dashboard.kpis.dso.value !== null
                      ? `${t("dashboard.days")}${
                          dashboard.kpis.dso.opening_ar_assumed
                            ? ` · ${t("dashboard.openingArAssumed")}`
                            : ""
                        }`
                      : dashboard.kpis.dso.null_reason
                        ? unavailableReason(dashboard.kpis.dso.null_reason)
                        : undefined
                  }
                />
              </dl>
            </section>

            <div className="dashboard-sections">
              <section className="dashboard-panel" aria-labelledby="dashboard-aging-title">
                <h2 id="dashboard-aging-title">{t("dashboard.agingTitle")}</h2>
                {buckets.length ? (
                  <ul className="aging-list">
                    {buckets.map((bucket) => {
                      const total = Number(bucket.total);
                      const percentage =
                        largestBucket > 0 ? Math.round((total / largestBucket) * 100) : 0;
                      return (
                        <li key={bucket.key}>
                          <div className="aging-row">
                            <span>{bucketLabel(bucket.key)}</span>
                            <strong>
                              <bdi>{amount(bucket.total, locale)}</bdi>
                            </strong>
                          </div>
                          <progress
                            aria-label={`${bucketLabel(bucket.key)}: ${amount(
                              bucket.total,
                              locale,
                            )}`}
                            max="100"
                            value={percentage}
                          />
                          <p>
                            {t("dashboard.disputedInBucket")}:{" "}
                            <bdi>{amount(bucket.disputed, locale)}</bdi>
                          </p>
                        </li>
                      );
                    })}
                  </ul>
                ) : (
                  <p>{t("dashboard.noAgingData")}</p>
                )}
              </section>

              <section className="dashboard-panel" aria-labelledby="dashboard-cash-title">
                <h2 id="dashboard-cash-title">{t("dashboard.expectedCash")}</h2>
                <p className="dashboard-note">{t("dashboard.notGuaranteed")}</p>
                {dashboard.expected_cash.availability === "unavailable" ? (
                  <div className="unavailable-panel" role="status">
                    <strong>{t("dashboard.metricUnavailable")}</strong>
                    <p>{unavailableReason(dashboard.expected_cash.reason)}</p>
                  </div>
                ) : (
                  <>
                    {dashboard.expected_cash.reason ? (
                      <p className="dashboard-note">
                        {unavailableReason(dashboard.expected_cash.reason)}
                      </p>
                    ) : null}
                    <ForecastTable
                      next7={dashboard.expected_cash.next_7_days}
                      next30={dashboard.expected_cash.next_30_days}
                      locale={locale}
                      t={t}
                    />
                  </>
                )}
              </section>

              <section className="dashboard-panel" aria-labelledby="dashboard-accounts-title">
                <h2 id="dashboard-accounts-title">{t("dashboard.topAccounts")}</h2>
                <p className="dashboard-note">{t("dashboard.topAccountsOrdering")}</p>
                <div className="dashboard-table-wrap">
                  <table>
                    <caption className="visually-hidden">
                      {t("dashboard.topAccounts")}
                    </caption>
                    <thead>
                      <tr>
                        <th scope="col">{t("dashboard.customer")}</th>
                        <th scope="col">{t("dashboard.overdueAmount")}</th>
                        <th scope="col">{t("dashboard.disputedOverdue")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {dashboard.top_accounts.items.length ? (
                        dashboard.top_accounts.items.map((account) => (
                          <tr key={account.customer_id}>
                            <th scope="row">
                              <bdi>{account.customer_name}</bdi>
                            </th>
                            <td>
                              <bdi>{amount(account.overdue_amount, locale)}</bdi>
                            </td>
                            <td>
                              <bdi>{amount(account.disputed_overdue_amount, locale)}</bdi>
                            </td>
                          </tr>
                        ))
                      ) : (
                        <tr>
                          <td colSpan={3}>{t("dashboard.noOverdueAccounts")}</td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </section>

              <section
                className="dashboard-panel"
                aria-labelledby="dashboard-risk-title"
              >
                <h2 id="dashboard-risk-title">{t("dashboard.highRiskExposure")}</h2>
                {dashboard.kpis.high_risk_exposure.availability === "unavailable" ? (
                  <div className="unavailable-panel" role="status">
                    <strong>{t("dashboard.metricUnavailable")}</strong>
                    <p>{unavailableReason(dashboard.kpis.high_risk_exposure.reason)}</p>
                  </div>
                ) : dashboard.kpis.high_risk_exposure.value === null ? (
                  <div className="unavailable-panel" role="status">
                    <strong>{t("dashboard.valueUnavailable")}</strong>
                    {dashboard.kpis.high_risk_exposure.reason ? (
                      <p>{unavailableReason(dashboard.kpis.high_risk_exposure.reason)}</p>
                    ) : null}
                  </div>
                ) : (
                  <p className="dashboard-large-value">
                    <bdi>{amount(dashboard.kpis.high_risk_exposure.value, locale)}</bdi>
                  </p>
                )}
              </section>
            </div>
          </>
        ) : null}
      </main>
    </>
  );
}
