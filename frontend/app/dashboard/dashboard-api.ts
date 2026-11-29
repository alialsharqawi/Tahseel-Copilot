export type DashboardMetric = {
  availability: "available" | "unavailable";
  value: string | null;
  reason: string | null;
};

export type DashboardForecastWindow = {
  low: string | null;
  expected: string | null;
  high: string | null;
  confidence: string | null;
};

export type ExecutiveDashboardResponse = {
  report_date: string;
  period_start: string;
  period_end: string;
  data_state: "available" | "empty";
  kpis: {
    availability: "available";
    total_receivables: string;
    overdue_receivables: string;
    overdue_ratio: string | null;
    disputed_outstanding: string;
    adbt_days: string | null;
    dso: {
      value: string | null;
      opening_ar_assumed: boolean;
      null_reason: string | null;
    };
    high_risk_exposure: DashboardMetric;
  };
  expected_cash: {
    availability: "available" | "unavailable";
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
      total: string;
      disputed: string;
    }>;
  };
  top_accounts: {
    availability: "available";
    ordering: "overdue_amount_descending";
    items: Array<{
      customer_id: string;
      customer_name: string;
      overdue_amount: string;
      disputed_overdue_amount: string;
    }>;
  };
};

export class DashboardApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "DashboardApiError";
  }
}

export class DashboardAuthError extends Error {
  constructor() {
    super("An authenticated session is required to view the executive dashboard.");
    this.name = "DashboardAuthError";
  }
}

const accessTokenStorageKey = "tahseel-access-token";

export function getAccessToken(): string | null {
  const token = window.sessionStorage.getItem(accessTokenStorageKey)?.trim();
  return token || null;
}

function clearAccessToken(): void {
  window.sessionStorage.removeItem(accessTokenStorageKey);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isDecimal(value: unknown): value is string {
  return typeof value === "string" && /^-?\d+(?:\.\d+)?$/.test(value);
}

function isNullableDecimal(value: unknown): value is string | null {
  return value === null || isDecimal(value);
}

function isForecastWindow(value: unknown): value is DashboardForecastWindow {
  return (
    isRecord(value) &&
    isNullableDecimal(value.low) &&
    isNullableDecimal(value.expected) &&
    isNullableDecimal(value.high) &&
    (typeof value.confidence === "string" || value.confidence === null)
  );
}

function isMetric(value: unknown): value is DashboardMetric {
  return (
    isRecord(value) &&
    (value.availability === "available" || value.availability === "unavailable") &&
    isNullableDecimal(value.value) &&
    (typeof value.reason === "string" || value.reason === null)
  );
}

export function isExecutiveDashboardResponse(
  value: unknown,
): value is ExecutiveDashboardResponse {
  if (
    !isRecord(value) ||
    typeof value.report_date !== "string" ||
    typeof value.period_start !== "string" ||
    typeof value.period_end !== "string" ||
    (value.data_state !== "available" && value.data_state !== "empty") ||
    !isRecord(value.kpis) ||
    value.kpis.availability !== "available" ||
    !isDecimal(value.kpis.total_receivables) ||
    !isDecimal(value.kpis.overdue_receivables) ||
    !isNullableDecimal(value.kpis.overdue_ratio) ||
    !isDecimal(value.kpis.disputed_outstanding) ||
    !isNullableDecimal(value.kpis.adbt_days) ||
    !isRecord(value.kpis.dso) ||
    !isNullableDecimal(value.kpis.dso.value) ||
    typeof value.kpis.dso.opening_ar_assumed !== "boolean" ||
    !(typeof value.kpis.dso.null_reason === "string" || value.kpis.dso.null_reason === null) ||
    !isMetric(value.kpis.high_risk_exposure) ||
    !isRecord(value.expected_cash) ||
    (value.expected_cash.availability !== "available" &&
      value.expected_cash.availability !== "unavailable") ||
    !(typeof value.expected_cash.reason === "string" || value.expected_cash.reason === null) ||
    !isForecastWindow(value.expected_cash.next_7_days) ||
    !isForecastWindow(value.expected_cash.next_30_days) ||
    !isRecord(value.aging) ||
    value.aging.availability !== "available" ||
    !Array.isArray(value.aging.buckets) ||
    !value.aging.buckets.every(
      (bucket) =>
        isRecord(bucket) &&
        typeof bucket.key === "string" &&
        (typeof bucket.lower_day === "number" || bucket.lower_day === null) &&
        (typeof bucket.upper_day === "number" || bucket.upper_day === null) &&
        isDecimal(bucket.total) &&
        isDecimal(bucket.disputed),
    ) ||
    !isRecord(value.top_accounts) ||
    value.top_accounts.availability !== "available" ||
    value.top_accounts.ordering !== "overdue_amount_descending" ||
    !Array.isArray(value.top_accounts.items) ||
    !value.top_accounts.items.every(
      (account) =>
        isRecord(account) &&
        typeof account.customer_id === "string" &&
        typeof account.customer_name === "string" &&
        isDecimal(account.overdue_amount) &&
        isDecimal(account.disputed_overdue_amount),
    )
  ) {
    return false;
  }

  return true;
}

function getApiBaseUrl(): string {
  return process.env.NODE_ENV === "production" ? "/api/api/v1" : "/api/v1";
}

function formatLocalDate(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export async function fetchExecutiveDashboard(
  token: string | null,
  signal?: AbortSignal,
  now: Date = new Date(),
): Promise<ExecutiveDashboardResponse> {
  if (!token) {
    throw new DashboardAuthError();
  }

  const reportDate = formatLocalDate(now);
  const periodStart = `${reportDate.slice(0, 7)}-01`;
  const query = new URLSearchParams({
    report_date: reportDate,
    period_start: periodStart,
    period_end: reportDate,
  });
  const response = await fetch(
    `${getApiBaseUrl()}/dashboard/executive?${query.toString()}`,
    {
      method: "GET",
      headers: {
        Accept: "application/json",
        Authorization: `Bearer ${token}`,
      },
      credentials: "omit",
      cache: "no-store",
      signal,
    },
  );

  if (!response.ok) {
    if (response.status === 401) {
      clearAccessToken();
    }
    throw new DashboardApiError("The dashboard request failed.", response.status);
  }

  const payload: unknown = await response.json();
  if (!isExecutiveDashboardResponse(payload)) {
    throw new DashboardApiError("The dashboard response was invalid.", response.status);
  }

  return payload;
}
