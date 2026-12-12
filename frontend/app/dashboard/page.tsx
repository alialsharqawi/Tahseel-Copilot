"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
} from "react";
import Link from "next/link";

import { Shell } from "../components/shell";
import { useAuth } from "../components/auth-provider";
import { StatusBadge, riskLevelToTone, tierToTone } from "../components/ui/badge";
import { ChevronInlineIcon, PrintIcon } from "../components/ui/icons";
import { InfoTip } from "../components/ui/info-tip";
import {
  formatAccountCount,
  formatDaysValue,
  formatInvoiceCount,
} from "../components/ui/plurals";
import { useLocale } from "../i18n/locale-provider";
import type { TranslationKey } from "../i18n/dictionaries";
import { formatNumber } from "../i18n/formatters";
import {
  formatMoneyCompact,
  formatPercentage,
  formatWholeDecimal,
} from "./formatters";
import {
  AgingBarChart,
  ExpectedCashRangeBar,
  RiskDistributionChart,
} from "./charts";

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

type DashboardForecastWindow = {
  availability?: Availability;
  window_start?: string | null;
  window_end?: string | null;
  low: DecimalString | null;
  expected: DecimalString | null;
  high: DecimalString | null;
  confidence: string | null;
  excluded_disputed_amount?: DecimalString | null;
  unforecasted_amount?: DecimalString | null;
};

type DashboardRiskBucket = {
  count: number;
  exposure: DecimalString;
};

type DashboardRiskDistribution = {
  low: DashboardRiskBucket;
  medium: DashboardRiskBucket;
  high: DashboardRiskBucket;
  critical: DashboardRiskBucket;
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
    disputed_overdue?: DecimalString;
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
    next_7_days: DashboardForecastWindow;
    next_30_days: DashboardForecastWindow;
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
  risk_distribution?: DashboardRiskDistribution | null;
};

type HealthReportAgingBucket = {
  key: string;
  lower_day: number | null;
  upper_day: number | null;
  total: DecimalString;
  disputed_subtotal: DecimalString;
  account_count: number;
  invoice_count: number;
};

type HealthReportTopAccount = {
  customer_id: string;
  customer_name: string;
  tier: string;
  risk_score: number;
  risk_level: string;
  overdue_exposure: DecimalString;
  max_days_overdue: number;
  priority: number;
  suggested_action: string;
};

type HealthReportForecastWindow = {
  availability: Availability;
  low: DecimalString | null;
  expected: DecimalString | null;
  high: DecimalString | null;
  confidence: string | null;
};

type HealthReportResponse = {
  report_date: string;
  data_state: "available" | "empty";
  total_outstanding: DecimalString;
  overdue_outstanding: DecimalString;
  disputed_subtotal: DecimalString;
  aging: {
    availability: "available" | "empty";
    buckets: HealthReportAgingBucket[];
    disputed_subtotal: DecimalString;
  };
  risk_distribution: Record<string, number>;
  top_accounts: {
    availability: "available" | "empty";
    items: HealthReportTopAccount[];
  };
  expected_cash: {
    next_7_days: HealthReportForecastWindow;
    next_30_days: HealthReportForecastWindow;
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

function isOptionalNullableDecimalString(
  value: unknown,
): value is DecimalString | null | undefined {
  return value === undefined || isNullableDecimalString(value);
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

function isRiskBucket(value: unknown): value is DashboardRiskBucket {
  return (
    isRecord(value) &&
    typeof value.count === "number" &&
    Number.isInteger(value.count) &&
    value.count >= 0 &&
    isDecimalString(value.exposure)
  );
}

function isRiskDistribution(
  value: unknown,
): value is DashboardRiskDistribution {
  return (
    isRecord(value) &&
    isRiskBucket(value.low) &&
    isRiskBucket(value.medium) &&
    isRiskBucket(value.high) &&
    isRiskBucket(value.critical)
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
    (value.kpis.disputed_overdue !== undefined &&
      !isDecimalString(value.kpis.disputed_overdue)) ||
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
    !Array.isArray(value.top_accounts.items) ||
    (value.risk_distribution !== undefined &&
      value.risk_distribution !== null &&
      !isRiskDistribution(value.risk_distribution))
  ) {
    return false;
  }

  const isForecastWindow = (window: unknown): boolean =>
    isRecord(window) &&
    (window.availability === undefined || isAvailability(window.availability)) &&
    isNullableDecimalString(window.low) &&
    isNullableDecimalString(window.expected) &&
    isNullableDecimalString(window.high) &&
    (window.confidence === null || typeof window.confidence === "string") &&
    isOptionalNullableDecimalString(window.excluded_disputed_amount) &&
    isOptionalNullableDecimalString(window.unforecasted_amount);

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

function isHealthReportResponse(value: unknown): value is HealthReportResponse {
  if (
    !isRecord(value) ||
    typeof value.report_date !== "string" ||
    (value.data_state !== "available" && value.data_state !== "empty") ||
    !isDecimalString(value.total_outstanding) ||
    !isDecimalString(value.overdue_outstanding) ||
    !isDecimalString(value.disputed_subtotal) ||
    !isRecord(value.aging) ||
    !Array.isArray(value.aging.buckets) ||
    !isRecord(value.risk_distribution) ||
    !isRecord(value.top_accounts) ||
    !Array.isArray(value.top_accounts.items) ||
    !isRecord(value.expected_cash) ||
    !isRecord(value.expected_cash.next_7_days) ||
    !isRecord(value.expected_cash.next_30_days)
  ) {
    return false;
  }

  const isWindow = (window: unknown): boolean =>
    isRecord(window) &&
    isAvailability(window.availability) &&
    isNullableDecimalString(window.low) &&
    isNullableDecimalString(window.expected) &&
    isNullableDecimalString(window.high);

  return (
    isWindow(value.expected_cash.next_7_days) &&
    isWindow(value.expected_cash.next_30_days) &&
    value.aging.buckets.every(
      (bucket) =>
        isRecord(bucket) &&
        typeof bucket.key === "string" &&
        isDecimalString(bucket.total) &&
        isDecimalString(bucket.disputed_subtotal) &&
        typeof bucket.account_count === "number" &&
        typeof bucket.invoice_count === "number",
    ) &&
    value.top_accounts.items.every(
      (account) =>
        isRecord(account) &&
        typeof account.customer_id === "string" &&
        typeof account.customer_name === "string" &&
        isDecimalString(account.overdue_exposure) &&
        typeof account.priority === "number",
    )
  );
}

function formatUtcDate(value: Date): string {
  const year = String(value.getUTCFullYear()).padStart(4, "0");
  const month = String(value.getUTCMonth() + 1).padStart(2, "0");
  const day = String(value.getUTCDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function presetDateRange(daysBack: number | "ytd"): DateRange {
  const today = new Date();
  const reportDate = formatUtcDate(today);
  if (daysBack === "ytd") {
    const startOfYear = new Date(Date.UTC(today.getUTCFullYear(), 0, 1));
    return {
      reportDate,
      periodStart: formatUtcDate(startOfYear),
      periodEnd: reportDate,
    };
  }
  const periodStart = new Date(today);
  periodStart.setUTCDate(periodStart.getUTCDate() - (daysBack - 1));
  return {
    reportDate,
    periodStart: formatUtcDate(periodStart),
    periodEnd: reportDate,
  };
}

function defaultDateRange(): DateRange {
  return presetDateRange(30);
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

function MoneyAmount({
  value,
  currency,
}: {
  value: DecimalString;
  currency: string;
}) {
  const exactAmount = `${currency} ${value}`;
  const isArabicCurrency = /[\u0600-\u06FF]/.test(currency);

  return (
    <bdi
      className="dashboard-money"
      dir={isArabicCurrency ? "rtl" : "ltr"}
      tabIndex={0}
      aria-label={exactAmount}
      data-exact={exactAmount}
      title={exactAmount}
    >
      <span aria-hidden="true">
        {formatMoneyCompact(value, currency)}
      </span>
    </bdi>
  );
}

const confidenceLabelKeys: Record<string, TranslationKey> = {
  high: "dashboard.expectedCash.confidence.high",
  medium: "dashboard.expectedCash.confidence.medium",
  low: "dashboard.expectedCash.confidence.low",
};

function formatConfidenceLabel(
  confidence: string | null,
  t: (key: TranslationKey) => string,
): { label: string; level: string | null } {
  if (confidence === null) {
    return { label: t("dashboard.notAvailable"), level: null };
  }
  const normalized = confidence.trim().toLowerCase();
  const key = confidenceLabelKeys[normalized];
  if (key) {
    return { label: t(key), level: normalized };
  }
  return { label: confidence, level: null };
}

function formatBucketLabel(
  bucket: { key: string; lower_day: number | null; upper_day: number | null },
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

const actionLabelKeys: Record<string, TranslationKey> = {
  CALL: "queue.action.CALL",
  WHATSAPP: "queue.action.WHATSAPP",
  EMAIL: "queue.action.EMAIL",
  WAIT: "queue.action.WAIT",
  ESCALATE_TO_MANAGER: "queue.action.ESCALATE_TO_MANAGER",
  TALK_TO_SALES_REP: "queue.action.TALK_TO_SALES_REP",
};

const tierLabelKeys: Record<string, TranslationKey> = {
  strategic: "customers.tier.strategic",
  regular: "customers.tier.regular",
};

const riskLevelLabelKeys: Record<string, TranslationKey> = {
  CRITICAL: "customers.riskLevel.critical",
  HIGH: "customers.riskLevel.high",
  MEDIUM: "customers.riskLevel.medium",
  LOW: "customers.riskLevel.low",
};

function formatActionLabel(
  action: string,
  t: (key: TranslationKey) => string,
): string {
  const key = actionLabelKeys[action.trim().toUpperCase()];
  return key ? t(key) : action;
}

function formatTierLabel(
  tier: string,
  t: (key: TranslationKey) => string,
): string {
  const key = tierLabelKeys[tier.trim().toLowerCase()];
  return key ? t(key) : tier;
}

function formatRiskLabel(
  level: string,
  t: (key: TranslationKey) => string,
): string {
  const key = riskLevelLabelKeys[level.trim().toUpperCase()];
  return key ? t(key) : level;
}

const riskBucketMeta: Array<{
  key: keyof DashboardRiskDistribution;
  upperKey: string;
  labelKey: TranslationKey;
}> = [
  {
    key: "critical",
    upperKey: "CRITICAL",
    labelKey: "customers.riskLevel.critical",
  },
  { key: "high", upperKey: "HIGH", labelKey: "customers.riskLevel.high" },
  { key: "medium", upperKey: "MEDIUM", labelKey: "customers.riskLevel.medium" },
  { key: "low", upperKey: "LOW", labelKey: "customers.riskLevel.low" },
];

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
  const [healthReportOpen, setHealthReportOpen] = useState(false);
  const [showAllHealthAccounts, setShowAllHealthAccounts] = useState(false);
  const [healthReportState, setHealthReportState] = useState<
    "idle" | "loading" | "loaded" | "error"
  >("idle");
  const [healthReport, setHealthReport] = useState<HealthReportResponse | null>(
    null,
  );
  const refreshedOn401Ref = useRef<string | null>(null);

  const canViewDashboard =
    user?.role === "owner" || user?.role === "finance_manager";

  useEffect(() => {
    if (authStatus !== "authenticated" || !canViewDashboard) {
      return;
    }

    const controller = new AbortController();
    const dates = appliedDates;
    const requestKey = `${dates.reportDate}|${dates.periodStart}|${dates.periodEnd}|${retryCount}`;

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
          setDashboard(null);
          if (refreshedOn401Ref.current !== requestKey) {
            refreshedOn401Ref.current = requestKey;
            setLoadState("loading");
            await refreshSession();
          }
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

        refreshedOn401Ref.current = null;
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

    refreshedOn401Ref.current = null;
    setDateError(false);
    setDashboard(null);
    setHealthReport(null);
    setHealthReportState("idle");
    setHealthReportOpen(false);
    setShowAllHealthAccounts(false);
    setLoadState("loading");
    setAppliedDates({ ...draftDates });
  }

  function applyQuickPreset(daysBack: number | "ytd") {
    const nextRange = presetDateRange(daysBack);
    refreshedOn401Ref.current = null;
    setDateError(false);
    setDraftDates(nextRange);
    setDashboard(null);
    setHealthReport(null);
    setHealthReportState("idle");
    setHealthReportOpen(false);
    setShowAllHealthAccounts(false);
    setLoadState("loading");
    setAppliedDates(nextRange);
  }

  const retryDashboard = useCallback(() => {
    refreshedOn401Ref.current = null;
    setDashboard(null);
    setLoadState("loading");
    setRetryCount((current) => current + 1);
  }, []);

  const toggleHealthReport = useCallback(async () => {
    if (healthReportOpen) {
      setHealthReportOpen(false);
      return;
    }
    setHealthReportOpen(true);
    if (healthReport && healthReport.report_date === appliedDates.reportDate) {
      return;
    }

    setHealthReportState("loading");
    try {
      const response = await fetch(
        `/bff/receivables/health-report?report_date=${encodeURIComponent(
          appliedDates.reportDate,
        )}`,
        {
          method: "GET",
          cache: "no-store",
          credentials: "same-origin",
        },
      );
      if (response.status === 401) {
        await refreshSession({ preserveOnUnauthorized: true });
        setHealthReportState("error");
        return;
      }
      if (!response.ok) {
        setHealthReportState("error");
        return;
      }
      const data: unknown = await response.json();
      if (!isHealthReportResponse(data)) {
        setHealthReportState("error");
        return;
      }
      setHealthReport(data);
      setHealthReportState("loaded");
    } catch {
      setHealthReportState("error");
    }
  }, [appliedDates.reportDate, healthReport, healthReportOpen, refreshSession]);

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
        <Shell
          role={user?.role ?? "collector"}
          title="dashboard.title"
          subtitle="pageSubtitle.dashboard"
        >
          {!canViewDashboard && (
            <section className="dashboard-message">
              <p role="alert">{t("dashboard.noPermission")}</p>
            </section>
          )}

          {canViewDashboard && (
            <>
              <section className="dashboard-filter-bar no-print">
                <div className="dashboard-preset-row">
                  <div className="dashboard-presets">
                    {(
                      [
                        { value: 30, key: "dashboard.filters.preset30d" },
                        { value: 60, key: "dashboard.filters.preset60d" },
                        { value: 90, key: "dashboard.filters.preset90d" },
                        { value: "ytd", key: "dashboard.filters.presetYtd" },
                      ] as const
                    ).map((preset) => {
                      const candidate = presetDateRange(preset.value);
                      const isActive =
                        appliedDates.reportDate === candidate.reportDate &&
                        appliedDates.periodStart === candidate.periodStart &&
                        appliedDates.periodEnd === candidate.periodEnd;
                      return (
                        <button
                          key={String(preset.value)}
                          type="button"
                          className={`ds-preset-pill${isActive ? " is-active" : ""}`}
                          aria-pressed={isActive}
                          onClick={() => applyQuickPreset(preset.value)}
                        >
                          {t(preset.key)}
                        </button>
                      );
                    })}
                  </div>
                  <InfoTip
                    label={t("dashboard.filters.infoLabel")}
                    content={t("dashboard.filters.infoText")}
                  />
                  <Link
                    href="/queue"
                    className="le-btn-primary le-btn-sm dashboard-queue-cta"
                  >
                    <span>{t("dashboard.openQueueAction")}</span>
                    <ChevronInlineIcon size={13} rtl={locale === "ar"} />
                  </Link>
                </div>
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
              </section>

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
                    <article className="dashboard-card kpi kpi-total">
                      <div className="dashboard-card-head">
                        <h2>{t("dashboard.metric.totalReceivables")}</h2>
                      </div>
                      <p className="dashboard-value">
                        <MoneyAmount
                          value={dashboard.kpis.total_receivables}
                          currency={t("dashboard.currency")}
                        />
                      </p>
                      <p className="dashboard-subtitle">
                        {t("dashboard.metric.subtitleTotalReceivables")}
                      </p>
                      <p className="dashboard-subtotal-note">
                        {t("dashboard.metric.disputedOutstanding")}:{" "}
                        <MoneyAmount
                          value={dashboard.kpis.disputed_outstanding}
                          currency={t("dashboard.currency")}
                        />
                      </p>
                      <Link
                        href="/disputed-invoices"
                        className="dashboard-kpi-link no-print"
                      >
                        <span>{t("dashboard.metric.drilldownDisputed")}</span>
                        <ChevronInlineIcon size={13} rtl={locale === "ar"} />
                      </Link>
                    </article>

                    <article className="dashboard-card kpi kpi-overdue">
                      <div className="dashboard-card-head">
                        <h2>{t("dashboard.metric.overdueReceivables")}</h2>
                        <InfoTip
                          label={t("dashboard.metric.overdueInfoLabel")}
                          content={t("dashboard.metric.overdueInfoText")}
                        />
                      </div>
                      <p className="dashboard-value">
                        <MoneyAmount
                          value={dashboard.kpis.overdue_receivables}
                          currency={t("dashboard.currency")}
                        />
                      </p>
                      <p className="dashboard-subtitle">
                        {t("dashboard.metric.subtitleOverdue").replace(
                          "{ratio}",
                          formatPercentage(dashboard.kpis.overdue_ratio) ??
                            t("dashboard.na"),
                        )}
                      </p>
                      {dashboard.kpis.disputed_overdue !== undefined && (
                        <p className="dashboard-subtotal-note">
                          {t("dashboard.metric.disputedOverdue")}:{" "}
                          <MoneyAmount
                            value={dashboard.kpis.disputed_overdue}
                            currency={t("dashboard.currency")}
                          />
                        </p>
                      )}
                      <Link
                        href="/queue"
                        className="dashboard-kpi-link no-print"
                      >
                        <span>{t("dashboard.metric.drilldownQueue")}</span>
                        <ChevronInlineIcon size={13} rtl={locale === "ar"} />
                      </Link>
                    </article>

                    <article className="dashboard-card kpi kpi-risk">
                      <div className="dashboard-card-head">
                        <h2>{t("dashboard.metric.highRiskExposure")}</h2>
                        <InfoTip
                          label={t("dashboard.metric.highRiskInfoLabel")}
                          content={t("dashboard.metric.highRiskInfoText")}
                        />
                      </div>
                      <p className="dashboard-value">
                        {dashboard.kpis.high_risk_exposure.availability === "available" &&
                        dashboard.kpis.high_risk_exposure.value !== null ? (
                          <MoneyAmount
                            value={dashboard.kpis.high_risk_exposure.value}
                            currency={t("dashboard.currency")}
                          />
                        ) : (
                          t("dashboard.notAvailable")
                        )}
                      </p>
                      <p className="dashboard-subtitle">
                        {t("dashboard.metric.subtitleHighRisk")}
                      </p>
                      {dashboard.risk_distribution && (
                        <p className="dashboard-subtotal-note">
                          {formatAccountCount(
                            dashboard.risk_distribution.high.count +
                              dashboard.risk_distribution.critical.count,
                            locale,
                          )}
                        </p>
                      )}
                      <Link
                        href="/customers"
                        className="dashboard-kpi-link no-print"
                      >
                        <span>{t("dashboard.metric.drilldownCustomers")}</span>
                        <ChevronInlineIcon size={13} rtl={locale === "ar"} />
                      </Link>
                    </article>

                    <article className="dashboard-card kpi kpi-adbt">
                      <div className="dashboard-card-head">
                        <h2>{t("dashboard.metric.adbt")}</h2>
                        <InfoTip
                          label={t("dashboard.metric.adbtInfoLabel")}
                          content={t("dashboard.metric.adbtInfoText")}
                        />
                      </div>
                      <p className="dashboard-value">
                        {dashboard.kpis.adbt_days === null ? (
                          t("dashboard.notAvailable")
                        ) : (
                          <bdi dir={locale === "ar" ? "rtl" : "ltr"}>
                            {formatDaysValue(
                              formatWholeDecimal(dashboard.kpis.adbt_days),
                              locale,
                            )}
                          </bdi>
                        )}
                      </p>
                      <p className="dashboard-subtitle">
                        {dashboard.kpis.dso.value === null
                          ? t("dashboard.na")
                          : t("dashboard.metric.dsoSecondary").replace(
                              "{dso}",
                              formatWholeDecimal(dashboard.kpis.dso.value),
                            )}
                      </p>
                      {dashboard.kpis.dso.opening_ar_assumed && (
                        <p className="dashboard-subtotal-note">
                          {t("dashboard.dso.assumed")}
                        </p>
                      )}
                    </article>
                  </section>

                  <div className="dashboard-panels dashboard-section">
                    <div className="dashboard-panel-stack">
                      <section className="dashboard-card">
                        <div className="dashboard-card-head">
                          <h2>{t("dashboard.expectedCash.title")}</h2>
                          <InfoTip
                            label={t("dashboard.expectedCash.infoLabel")}
                            content={t("dashboard.expectedCash.infoText")}
                          />
                        </div>
                        <div className="dashboard-forecast">
                          {[7, 30].map((days) => (
                            <article key={days}>
                              <div className="dashboard-forecast-head">
                                <h3>
                                  {days === 7
                                    ? t("dashboard.expectedCash.sevenDays")
                                    : t("dashboard.expectedCash.thirtyDays")}
                                </h3>
                                {(() => {
                                  const fw =
                                    days === 7
                                      ? dashboard.expected_cash.next_7_days
                                      : dashboard.expected_cash.next_30_days;
                                  if (fw.window_start && fw.window_end) {
                                    return (
                                      <span className="dashboard-forecast-dates">
                                        <bdi dir="ltr">
                                          {fw.window_start} – {fw.window_end}
                                        </bdi>
                                      </span>
                                    );
                                  }
                                  return null;
                                })()}
                              </div>
                              {(() => {
                                const forecastWindow =
                                  days === 7
                                    ? dashboard.expected_cash.next_7_days
                                    : dashboard.expected_cash.next_30_days;
                                const expected = forecastWindow.expected;
                                const windowAvailable =
                                  forecastWindow.availability !== undefined
                                    ? forecastWindow.availability === "available"
                                    : dashboard.expected_cash.availability ===
                                      "available";
                                const available =
                                  windowAvailable && expected !== null;
                                const confidenceInfo = available
                                  ? formatConfidenceLabel(
                                      forecastWindow.confidence,
                                      t,
                                    )
                                  : {
                                      label: t("dashboard.notAvailable"),
                                      level: null,
                                    };
                                const currency = t("dashboard.currency");
                                const hasRange =
                                  available &&
                                  expected !== null &&
                                  forecastWindow.low !== null &&
                                  forecastWindow.high !== null;

                                return (
                                  <>
                                    <p className="dashboard-forecast-value">
                                      {available && expected !== null ? (
                                        <MoneyAmount
                                          value={expected}
                                          currency={currency}
                                        />
                                      ) : (
                                        t("dashboard.notAvailable")
                                      )}
                                    </p>
                                    {hasRange &&
                                      forecastWindow.low !== null &&
                                      forecastWindow.high !== null &&
                                      expected !== null && (
                                        <ExpectedCashRangeBar
                                          low={forecastWindow.low}
                                          expected={expected}
                                          high={forecastWindow.high}
                                          lowLabel={t(
                                            "dashboard.expectedCash.lowLabel",
                                          )}
                                          expectedLabel={t(
                                            "dashboard.expectedCash.expectedLabel",
                                          )}
                                          highLabel={t(
                                            "dashboard.expectedCash.highLabel",
                                          )}
                                          ariaLabel={t(
                                            "dashboard.expectedCash.rangeBarLabel",
                                          )
                                            .replace(
                                              "{low}",
                                              formatMoneyCompact(
                                                forecastWindow.low,
                                                currency,
                                              ),
                                            )
                                            .replace(
                                              "{high}",
                                              formatMoneyCompact(
                                                forecastWindow.high,
                                                currency,
                                              ),
                                            )
                                            .replace(
                                              "{expected}",
                                              formatMoneyCompact(
                                                expected,
                                                currency,
                                              ),
                                            )}
                                          rtl={locale === "ar"}
                                        />
                                      )}
                                    <p>
                                      {t("dashboard.expectedCash.range")}:{" "}
                                      {hasRange &&
                                      forecastWindow.low !== null &&
                                      forecastWindow.high !== null ? (
                                        <>
                                          <MoneyAmount
                                            value={forecastWindow.low}
                                            currency={currency}
                                          />{" "}
                                          –{" "}
                                          <MoneyAmount
                                            value={forecastWindow.high}
                                            currency={currency}
                                          />
                                        </>
                                      ) : (
                                        t("dashboard.notAvailable")
                                      )}
                                    </p>
                                    <p className="dashboard-confidence-row">
                                      {t("dashboard.expectedCash.confidence")}:{" "}
                                      {confidenceInfo.level ? (
                                        <span
                                          className="confidence-pill"
                                          data-confidence={confidenceInfo.level}
                                        >
                                          {confidenceInfo.label}
                                        </span>
                                      ) : (
                                        confidenceInfo.label
                                      )}
                                    </p>
                                    {forecastWindow.excluded_disputed_amount && (
                                      <p className="dashboard-subtotal-note">
                                        {t(
                                          "dashboard.expectedCash.excludedDisputed",
                                        )}
                                        :{" "}
                                        <MoneyAmount
                                          value={
                                            forecastWindow.excluded_disputed_amount
                                          }
                                          currency={t("dashboard.currency")}
                                        />
                                      </p>
                                    )}
                                    {forecastWindow.unforecasted_amount && (
                                      <p className="dashboard-subtotal-note">
                                        {t("dashboard.expectedCash.unforecasted")}:{" "}
                                        <MoneyAmount
                                          value={forecastWindow.unforecasted_amount}
                                          currency={t("dashboard.currency")}
                                        />
                                      </p>
                                    )}
                                  </>
                                );
                              })()}
                            </article>
                          ))}
                        </div>
                      </section>

                      {dashboard.risk_distribution && (() => {
                        const riskDistribution = dashboard.risk_distribution;
                        return (
                          <section className="dashboard-card">
                            <h2>{t("dashboard.riskDistribution.title")}</h2>
                            <RiskDistributionChart
                              tiers={riskBucketMeta.map(({ key, labelKey }) => {
                                const bucket = riskDistribution[key];
                                return {
                                  key,
                                  label: t(labelKey),
                                  count: bucket.count,
                                  accountsLabel: formatAccountCount(
                                    bucket.count,
                                    locale,
                                  ),
                                  exposure: bucket.exposure,
                                  href: "/customers",
                                };
                              })}
                              currency={t("dashboard.currency")}
                              ariaLabel={t("dashboard.riskDistribution.chartLabel")}
                              rtl={locale === "ar"}
                            />
                          </section>
                        );
                      })()}
                    </div>

                    <section className="dashboard-card">
                      <h2>{t("dashboard.aging.title")}</h2>
                      <AgingBarChart
                        buckets={dashboard.aging.buckets.map((bucket) => ({
                          key: bucket.key,
                          label: formatBucketLabel(bucket, t),
                          total: bucket.total,
                          disputed: bucket.disputed,
                        }))}
                        currency={t("dashboard.currency")}
                        ariaLabel={t("dashboard.aging.chartLabel")}
                        totalLegend={t("dashboard.aging.legendTotal")}
                        disputedLegend={t("dashboard.aging.legendDisputed")}
                        totalPrefix={t("dashboard.aging.totalShort")}
                        disputedPrefix={t("dashboard.aging.disputedShort")}
                        rtl={locale === "ar"}
                      />
                      <div
                        className="dashboard-table-scroll"
                        role="region"
                        aria-label={t("dashboard.aging.title")}
                        tabIndex={0}
                      >
                        <table className="dashboard-table">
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
                                    currency={t("dashboard.currency")}
                                  />
                                </td>
                                <td>
                                  <MoneyAmount
                                    value={bucket.disputed}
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
                  </div>

                  <section className="dashboard-card dashboard-section">
                    <div className="dashboard-section-head">
                      <div>
                        <h2>{t("dashboard.topAccounts.title")}</h2>
                        <p className="dashboard-subtitle">
                          {t("dashboard.topAccounts.subtitle")}
                        </p>
                      </div>
                    </div>
                    {dashboard.top_accounts.items.length === 0 ? (
                      <p>{t("dashboard.topAccounts.empty")}</p>
                    ) : (
                      <div
                        className="dashboard-table-scroll"
                        role="region"
                        aria-label={t("dashboard.topAccounts.title")}
                        tabIndex={0}
                      >
                        <table className="dashboard-table">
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
                                  <th scope="row">
                                    <Link
                                      href={`/customers/${encodeURIComponent(
                                        account.customer_id,
                                      )}`}
                                    >
                                      {account.customer_name}
                                    </Link>
                                  </th>
                                  <td>
                                    <MoneyAmount
                                      value={account.overdue_amount}
                                      currency={t("dashboard.currency")}
                                    />
                                  </td>
                                  <td>
                                    <MoneyAmount
                                      value={account.disputed_overdue_amount}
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

                  <section className="dashboard-card dashboard-section">
                    <div className="dashboard-health-header no-print">
                      <div>
                        <p className="dashboard-subtitle">
                          {t("dashboard.healthReport.subtitle")}
                        </p>
                      </div>
                      <div className="workspace-actions">
                        {healthReportOpen && healthReportState === "loaded" && (
                          <button
                            type="button"
                            className="workspace-btn-secondary ds-btn-icon"
                            onClick={() => window.print()}
                          >
                            <PrintIcon size={15} />
                            <span>{t("dashboard.healthReport.print")}</span>
                          </button>
                        )}
                        <button
                          type="button"
                          className="workspace-btn-secondary"
                          aria-expanded={healthReportOpen}
                          onClick={() => void toggleHealthReport()}
                        >
                          {healthReportOpen
                            ? t("dashboard.healthReport.hide")
                            : t("dashboard.healthReport.toggle")}
                        </button>
                      </div>
                    </div>

                    {healthReportOpen && (
                      <div className="dashboard-health-report health-report-panel">
                        <h2>{t("dashboard.healthReport.title")}</h2>
                        {healthReportState === "loading" && (
                          <p role="status" aria-live="polite">
                            {t("dashboard.healthReport.loading")}
                          </p>
                        )}
                        {healthReportState === "error" && (
                          <p className="dashboard-error" role="alert">
                            {t("dashboard.healthReport.error")}
                          </p>
                        )}
                        {healthReportState === "loaded" && healthReport && (
                          <>
                            <p className="dashboard-subtotal-note">
                              {t("dashboard.healthReport.asOf")}:{" "}
                              <bdi dir="ltr">{healthReport.report_date}</bdi>
                            </p>

                            <div>
                              <h3>{t("dashboard.riskDistribution.title")}</h3>
                              <div className="dashboard-risk-grid">
                                {riskBucketMeta.map(({ key, upperKey, labelKey }) => (
                                  <div
                                    key={upperKey}
                                    className={`dashboard-risk-card dashboard-risk-card-${key}`}
                                  >
                                    <strong>{t(labelKey)}</strong>
                                    <span className="dashboard-risk-count">
                                      {formatAccountCount(
                                        healthReport.risk_distribution[
                                          upperKey
                                        ] ?? 0,
                                        locale,
                                      )}
                                    </span>
                                  </div>
                                ))}
                              </div>
                            </div>

                            <div>
                              <h3>{t("dashboard.healthReport.agingSummary")}</h3>
                              <div
                                className="dashboard-table-scroll"
                                role="region"
                                aria-label={t(
                                  "dashboard.healthReport.agingSummary",
                                )}
                                tabIndex={0}
                              >
                                <table className="dashboard-table">
                                  <thead>
                                    <tr>
                                      <th scope="col">
                                        {t("dashboard.aging.bucket")}
                                      </th>
                                      <th scope="col">
                                        {t("dashboard.aging.total")}
                                      </th>
                                      <th scope="col">
                                        {t("dashboard.aging.disputed")}
                                      </th>
                                      <th scope="col">
                                        {t(
                                          "dashboard.healthReport.accountsInvoicesHeader",
                                        )}
                                      </th>
                                    </tr>
                                  </thead>
                                  <tbody>
                                    {healthReport.aging.buckets.map((bucket) => (
                                      <tr key={bucket.key}>
                                        <th scope="row">
                                          {formatBucketLabel(bucket, t)}
                                        </th>
                                        <td>
                                          <MoneyAmount
                                            value={bucket.total}
                                            currency={t("dashboard.currency")}
                                          />
                                        </td>
                                        <td>
                                          <MoneyAmount
                                            value={bucket.disputed_subtotal}
                                            currency={t("dashboard.currency")}
                                          />
                                        </td>
                                        <td>
                                          {`${formatAccountCount(
                                            bucket.account_count,
                                            locale,
                                          )} · ${formatInvoiceCount(
                                            bucket.invoice_count,
                                            locale,
                                          )}`}
                                        </td>
                                      </tr>
                                    ))}
                                  </tbody>
                                </table>
                              </div>
                            </div>

                            <div>
                              <h3>{t("dashboard.healthReport.forecast")}</h3>
                              <div className="dashboard-health-forecast-grid">
                                {(
                                  [
                                    {
                                      days: 7,
                                      label: t("dashboard.expectedCash.sevenDays"),
                                      window: healthReport.expected_cash.next_7_days,
                                    },
                                    {
                                      days: 30,
                                      label: t("dashboard.expectedCash.thirtyDays"),
                                      window: healthReport.expected_cash.next_30_days,
                                    },
                                  ] as const
                                ).map(({ days, label, window: fw }) => {
                                  const conf = formatConfidenceLabel(
                                    fw.confidence,
                                    t,
                                  );
                                  return (
                                    <div
                                      key={days}
                                      className="dashboard-health-forecast-card"
                                    >
                                      <strong>{label}</strong>
                                      <p className="dashboard-forecast-value">
                                        {fw.availability === "available" &&
                                        fw.expected !== null ? (
                                          <MoneyAmount
                                            value={fw.expected}
                                            currency={t("dashboard.currency")}
                                          />
                                        ) : (
                                          t("dashboard.healthReport.unavailable")
                                        )}
                                      </p>
                                      {fw.availability === "available" &&
                                        fw.low !== null &&
                                        fw.high !== null && (
                                          <p className="dashboard-subtotal-note">
                                            {t("dashboard.expectedCash.range")}:{" "}
                                            <MoneyAmount
                                              value={fw.low}
                                              currency={t("dashboard.currency")}
                                            />{" "}
                                            –{" "}
                                            <MoneyAmount
                                              value={fw.high}
                                              currency={t("dashboard.currency")}
                                            />
                                          </p>
                                        )}
                                      {fw.availability === "available" &&
                                        conf.level && (
                                          <p className="dashboard-confidence-row">
                                            <span
                                              className="confidence-pill"
                                              data-confidence={conf.level}
                                            >
                                              {conf.label}
                                            </span>
                                          </p>
                                        )}
                                    </div>
                                  );
                                })}
                              </div>
                            </div>

                            {healthReport.top_accounts.items.length > 0 && (
                              <div>
                                <div className="dashboard-section-head">
                                  <h3>
                                    {t("dashboard.healthReport.topPriority")}
                                  </h3>
                                  {healthReport.top_accounts.items.length > 10 && (
                                    <button
                                      type="button"
                                      className="btn-ghost ds-inline-toggle no-print"
                                      onClick={() =>
                                        setShowAllHealthAccounts(
                                          (current) => !current,
                                        )
                                      }
                                    >
                                      {showAllHealthAccounts
                                        ? t("dashboard.healthReport.showTop10")
                                        : t(
                                            "dashboard.healthReport.showAll",
                                          ).replace(
                                            "{count}",
                                            formatNumber(
                                              healthReport.top_accounts.items
                                                .length,
                                              locale,
                                            ),
                                          )}
                                    </button>
                                  )}
                                </div>
                                <div
                                  className="dashboard-table-scroll"
                                  role="region"
                                  aria-label={t(
                                    "dashboard.healthReport.topPriority",
                                  )}
                                  tabIndex={0}
                                >
                                  <table className="dashboard-table">
                                    <thead>
                                      <tr>
                                        <th scope="col">
                                          {t("dashboard.topAccounts.customer")}
                                        </th>
                                        <th scope="col">
                                          {t("dashboard.healthReport.tier")}
                                        </th>
                                        <th scope="col">
                                          {t("dashboard.healthReport.risk")}
                                        </th>
                                        <th scope="col">
                                          {t("dashboard.healthReport.maxDays")}
                                        </th>
                                        <th scope="col">
                                          {t("dashboard.healthReport.priority")}
                                        </th>
                                        <th scope="col">
                                          <span className="dashboard-th-with-tip">
                                            <span>
                                              {t(
                                                "dashboard.healthReport.collectibleOverdue",
                                              )}
                                            </span>
                                            <InfoTip
                                              label={t(
                                                "dashboard.healthReport.collectibleOverdueInfoLabel",
                                              )}
                                              content={t(
                                                "dashboard.healthReport.collectibleOverdueInfoText",
                                              )}
                                            />
                                          </span>
                                        </th>
                                        <th scope="col">
                                          {t(
                                            "dashboard.healthReport.suggestedAction",
                                          )}
                                        </th>
                                      </tr>
                                    </thead>
                                    <tbody>
                                      {(showAllHealthAccounts
                                        ? healthReport.top_accounts.items
                                        : healthReport.top_accounts.items.slice(
                                            0,
                                            10,
                                          )
                                      ).map((account) => (
                                        <tr key={account.customer_id}>
                                          <th scope="row">
                                            <Link
                                              href={`/customers/${encodeURIComponent(
                                                account.customer_id,
                                              )}`}
                                            >
                                              {account.customer_name}
                                            </Link>
                                          </th>
                                          <td>
                                            <StatusBadge
                                              tone={tierToTone(account.tier)}
                                            >
                                              {formatTierLabel(account.tier, t)}
                                            </StatusBadge>
                                          </td>
                                          <td>
                                            <StatusBadge
                                              tone={riskLevelToTone(
                                                account.risk_level,
                                              )}
                                            >
                                              {`${formatRiskLabel(
                                                account.risk_level,
                                                t,
                                              )} (${formatNumber(
                                                account.risk_score,
                                                locale,
                                              )})`}
                                            </StatusBadge>
                                          </td>
                                          <td>
                                            <bdi
                                              dir={
                                                locale === "ar" ? "rtl" : "ltr"
                                              }
                                            >
                                              {formatDaysValue(
                                                String(account.max_days_overdue),
                                                locale,
                                              )}
                                            </bdi>
                                          </td>
                                          <td>
                                            <bdi dir="ltr">
                                              {formatNumber(
                                                account.priority,
                                                locale,
                                              )}
                                            </bdi>
                                          </td>
                                          <td>
                                            <MoneyAmount
                                              value={account.overdue_exposure}
                                              currency={t("dashboard.currency")}
                                            />
                                          </td>
                                          <td>
                                            <StatusBadge tone="info">
                                              {formatActionLabel(
                                                account.suggested_action,
                                                t,
                                              )}
                                            </StatusBadge>
                                          </td>
                                        </tr>
                                      ))}
                                    </tbody>
                                  </table>
                                </div>
                              </div>
                            )}
                          </>
                        )}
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
