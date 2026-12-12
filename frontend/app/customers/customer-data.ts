export type CustomerTier = "strategic" | "regular";
export type CustomerStatus = "active" | "inactive";
export type CustomerPreferredChannel = "call" | "whatsapp" | "email";

export type Customer = {
  id: string;
  name: string;
  phone: string | null;
  email: string | null;
  credit_limit: string | null;
  payment_terms: string;
  tier: CustomerTier;
  sales_rep: string | null;
  assigned_collector: string | null;
  assigned_collector_name?: string | null;
  preferred_channel: CustomerPreferredChannel | null;
  contact_person: string | null;
  status: CustomerStatus;
  created_at: string;
  outstanding_balance?: string | null;
  collectible_overdue?: string | null;
  disputed_outstanding?: string | null;
  disputed_invoice_count?: number | null;
  risk_score?: number | null;
  risk_level?: "LOW" | "MEDIUM" | "HIGH" | "CRITICAL" | null;
};

export type RiskFactor = {
  factor: string;
  points: number;
  detail: string;
  max_points?: number | null;
};

export type CustomerRisk = {
  score: number;
  level: "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
  factors: RiskFactor[];
  calculated_at: string;
  is_live?: boolean;
};

export type CustomerNote = {
  id: string;
  note_type: "collector" | "sales_rep" | "call_outcome";
  text: string;
  author_id: string;
  author_name?: string | null;
  source: "ui" | "import";
  created_at: string;
  deleted_at: string | null;
};

export type CustomerInvoice = {
  id: string;
  invoice_number: string;
  amount: string;
  paid_amount: string;
  balance: string | null;
  credit_balance?: string;
  due_date: string;
  status: "open" | "paid" | "disputed";
  days_overdue: number | null;
  dispute_reason?: string | null;
};

export type CustomerInvoiceList = {
  report_date: string;
  total_outstanding: string;
  overdue_amount: string;
  disputed_outstanding?: string;
  disputed_invoice_count?: number;
  total_credit_balance?: string;
  invoices: CustomerInvoice[];
};

export type CustomerPayment = {
  id: string;
  invoice_id: string;
  invoice_number: string;
  amount: string;
  payment_date: string;
  method: string;
};

export type PromiseRecord = {
  id: string;
  invoice_id: string;
  promised_amount: string;
  promise_date: string;
  status: "pending" | "kept" | "broken";
  source: "ui" | "import" | null;
  recorded_by: string;
  recorded_by_name?: string | null;
  created_at: string;
  resolved_at: string | null;
  deleted_at: string | null;
};

export type LoadState<T> =
  | { status: "loading" }
  | { status: "loaded"; data: T }
  | { status: "error"; code: number | null };

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

function isCustomerTier(value: unknown): value is CustomerTier {
  return value === "strategic" || value === "regular";
}

function isCustomerStatus(value: unknown): value is CustomerStatus {
  return value === "active" || value === "inactive";
}

function isCustomerPreferredChannel(
  value: unknown,
): value is CustomerPreferredChannel {
  return value === "call" || value === "whatsapp" || value === "email";
}

function isNullableCustomerPreferredChannel(
  value: unknown,
): value is CustomerPreferredChannel | null {
  return value === null || isCustomerPreferredChannel(value);
}

function isDateTime(value: unknown): value is string {
  return typeof value === "string" && !Number.isNaN(Date.parse(value));
}

function isIsoDate(value: unknown): value is string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    return false;
  }
  const parsed = new Date(`${value}T00:00:00.000Z`);
  return (
    !Number.isNaN(parsed.getTime()) &&
    parsed.toISOString().slice(0, 10) === value
  );
}

function isDecimal(value: unknown): value is string {
  return typeof value === "string" && /^\d+(?:\.\d+)?$/.test(value);
}

function parseDecimal(value: unknown): string | null | undefined {
  if (value === null) {
    return null;
  }
  if (isDecimal(value)) {
    return value;
  }
  if (typeof value === "number" && Number.isFinite(value) && value >= 0) {
    const text = String(value);
    return isDecimal(text) ? text : undefined;
  }
  return undefined;
}

function isInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value);
}

function isNonNegativeInteger(value: unknown): value is number {
  return isInteger(value) && value >= 0;
}

function isRiskLevel(
  value: unknown,
): value is CustomerRisk["level"] {
  return (
    value === "LOW" ||
    value === "MEDIUM" ||
    value === "HIGH" ||
    value === "CRITICAL"
  );
}

function isNoteType(value: unknown): value is CustomerNote["note_type"] {
  return (
    value === "collector" ||
    value === "sales_rep" ||
    value === "call_outcome"
  );
}

function isPromiseSource(value: unknown): value is PromiseRecord["source"] {
  return value === null || value === "ui" || value === "import";
}

function isInvoiceStatus(
  value: unknown,
): value is CustomerInvoice["status"] {
  return value === "open" || value === "paid" || value === "disputed";
}

export function parseCustomer(value: unknown): Customer | null {
  const creditLimit = isRecord(value)
    ? parseDecimal(value.credit_limit)
    : undefined;
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.id) ||
    !isNonEmptyString(value.name) ||
    !isNullableString(value.phone) ||
    !isNullableString(value.email) ||
    creditLimit === undefined ||
    !isNonEmptyString(value.payment_terms) ||
    !isCustomerTier(value.tier) ||
    !isNullableString(value.sales_rep) ||
    !isNullableString(value.assigned_collector) ||
    (value.assigned_collector_name !== undefined &&
      !isNullableString(value.assigned_collector_name)) ||
    !isNullableCustomerPreferredChannel(value.preferred_channel) ||
    !isNullableString(value.contact_person) ||
    !isCustomerStatus(value.status) ||
    !isDateTime(value.created_at)
  ) {
    return null;
  }

  const outstandingBalance =
    value.outstanding_balance !== undefined
      ? parseDecimal(value.outstanding_balance)
      : undefined;
  const collectibleOverdue =
    value.collectible_overdue !== undefined
      ? parseDecimal(value.collectible_overdue)
      : undefined;
  const disputedOutstanding =
    value.disputed_outstanding !== undefined
      ? parseDecimal(value.disputed_outstanding)
      : undefined;

  return {
    id: value.id,
    name: value.name,
    phone: value.phone,
    email: value.email,
    credit_limit: creditLimit,
    payment_terms: value.payment_terms,
    tier: value.tier,
    sales_rep: value.sales_rep,
    assigned_collector: value.assigned_collector,
    ...(value.assigned_collector_name !== undefined
      ? { assigned_collector_name: value.assigned_collector_name }
      : {}),
    preferred_channel: value.preferred_channel,
    contact_person: value.contact_person,
    status: value.status,
    created_at: value.created_at,
    ...(outstandingBalance !== undefined
      ? { outstanding_balance: outstandingBalance }
      : {}),
    ...(collectibleOverdue !== undefined
      ? { collectible_overdue: collectibleOverdue }
      : {}),
    ...(disputedOutstanding !== undefined
      ? { disputed_outstanding: disputedOutstanding }
      : {}),
    ...(typeof value.disputed_invoice_count === "number" &&
    Number.isInteger(value.disputed_invoice_count)
      ? { disputed_invoice_count: value.disputed_invoice_count }
      : {}),
    ...(typeof value.risk_score === "number" && Number.isInteger(value.risk_score)
      ? { risk_score: value.risk_score }
      : {}),
    ...(isRiskLevel(value.risk_level) ? { risk_level: value.risk_level } : {}),
  };
}

export function parseCustomerList(value: unknown): Customer[] | null {
  if (!Array.isArray(value)) {
    return null;
  }

  const customers = value.map(parseCustomer);
  return customers.every((customer) => customer !== null)
    ? customers
    : null;
}

export function parseCustomerRisk(value: unknown): CustomerRisk | null {
  if (
    !isRecord(value) ||
    !isNonNegativeInteger(value.score) ||
    !isRiskLevel(value.level) ||
    !isDateTime(value.calculated_at) ||
    !Array.isArray(value.factors) ||
    (value.is_live !== undefined && typeof value.is_live !== "boolean")
  ) {
    return null;
  }

  const factors = value.factors.map((factor): RiskFactor | null => {
    if (
      !isRecord(factor) ||
      !isNonEmptyString(factor.factor) ||
      !isNonNegativeInteger(factor.points) ||
      !isNonEmptyString(factor.detail) ||
      (factor.max_points !== undefined &&
        factor.max_points !== null &&
        !isNonNegativeInteger(factor.max_points))
    ) {
      return null;
    }

    return {
      factor: factor.factor,
      points: factor.points,
      detail: factor.detail,
      ...(factor.max_points !== undefined
        ? { max_points: factor.max_points }
        : {}),
    };
  });

  if (!factors.every((factor): factor is RiskFactor => factor !== null)) {
    return null;
  }

  return {
    score: value.score,
    level: value.level,
    factors,
    calculated_at: value.calculated_at,
    ...(value.is_live !== undefined ? { is_live: value.is_live } : {}),
  };
}

export function parseCustomerNote(value: unknown): CustomerNote | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.id) ||
    !isNoteType(value.note_type) ||
    typeof value.text !== "string" ||
    !isNonEmptyString(value.author_id) ||
    (value.author_name !== undefined && !isNullableString(value.author_name)) ||
    (value.source !== "ui" && value.source !== "import") ||
    !isDateTime(value.created_at) ||
    !(value.deleted_at === null || isDateTime(value.deleted_at))
  ) {
    return null;
  }

  return {
    id: value.id,
    note_type: value.note_type,
    text: value.text,
    author_id: value.author_id,
    ...(value.author_name !== undefined
      ? { author_name: value.author_name }
      : {}),
    source: value.source,
    created_at: value.created_at,
    deleted_at: value.deleted_at,
  };
}

export function parseCustomerNotes(value: unknown): CustomerNote[] | null {
  if (!Array.isArray(value)) {
    return null;
  }

  const notes = value.map(parseCustomerNote);
  return notes.every((note) => note !== null) ? notes : null;
}

export function parseCustomerInvoice(value: unknown): CustomerInvoice | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.id) ||
    !isNonEmptyString(value.invoice_number) ||
    !isDecimal(value.amount) ||
    !isDecimal(value.paid_amount) ||
    !(value.balance === null || isDecimal(value.balance)) ||
    (value.credit_balance !== undefined && !isDecimal(value.credit_balance)) ||
    !isIsoDate(value.due_date) ||
    !isInvoiceStatus(value.status) ||
    !(
      value.days_overdue === null ||
      isNonNegativeInteger(value.days_overdue)
    ) ||
    (value.dispute_reason !== undefined &&
      !isNullableString(value.dispute_reason))
  ) {
    return null;
  }

  return {
    id: value.id,
    invoice_number: value.invoice_number,
    amount: value.amount,
    paid_amount: value.paid_amount,
    balance: value.balance,
    ...(value.credit_balance !== undefined
      ? { credit_balance: value.credit_balance }
      : {}),
    due_date: value.due_date,
    status: value.status,
    days_overdue: value.days_overdue,
    ...(value.dispute_reason !== undefined
      ? { dispute_reason: value.dispute_reason }
      : {}),
  };
}

export function parseCustomerInvoiceList(
  value: unknown,
): CustomerInvoiceList | null {
  if (
    !isRecord(value) ||
    !isIsoDate(value.report_date) ||
    !isDecimal(value.total_outstanding) ||
    !isDecimal(value.overdue_amount) ||
    (value.disputed_outstanding !== undefined &&
      !isDecimal(value.disputed_outstanding)) ||
    (value.disputed_invoice_count !== undefined &&
      !isNonNegativeInteger(value.disputed_invoice_count)) ||
    (value.total_credit_balance !== undefined &&
      !isDecimal(value.total_credit_balance)) ||
    !Array.isArray(value.invoices)
  ) {
    return null;
  }

  const invoices = value.invoices.map(parseCustomerInvoice);

  if (!invoices.every((invoice): invoice is CustomerInvoice => invoice !== null)) {
    return null;
  }

  return {
    report_date: value.report_date,
    total_outstanding: value.total_outstanding,
    overdue_amount: value.overdue_amount,
    ...(value.disputed_outstanding !== undefined
      ? { disputed_outstanding: value.disputed_outstanding }
      : {}),
    ...(value.disputed_invoice_count !== undefined
      ? { disputed_invoice_count: value.disputed_invoice_count }
      : {}),
    ...(value.total_credit_balance !== undefined
      ? { total_credit_balance: value.total_credit_balance }
      : {}),
    invoices,
  };
}

export function parseCustomerPayments(value: unknown): CustomerPayment[] | null {
  if (!Array.isArray(value)) {
    return null;
  }

  const payments = value.map((payment): CustomerPayment | null => {
    if (
      !isRecord(payment) ||
      !isNonEmptyString(payment.id) ||
      !isNonEmptyString(payment.invoice_id) ||
      !isNonEmptyString(payment.invoice_number) ||
      !isDecimal(payment.amount) ||
      !isIsoDate(payment.payment_date) ||
      typeof payment.method !== "string"
    ) {
      return null;
    }

    return {
      id: payment.id,
      invoice_id: payment.invoice_id,
      invoice_number: payment.invoice_number,
      amount: payment.amount,
      payment_date: payment.payment_date,
      method: payment.method,
    };
  });

  return payments.every((payment): payment is CustomerPayment => payment !== null)
    ? payments
    : null;
}

export function parsePromiseRecord(value: unknown): PromiseRecord | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.id) ||
    !isNonEmptyString(value.invoice_id) ||
    !isDecimal(value.promised_amount) ||
    !isIsoDate(value.promise_date) ||
    (value.status !== "pending" &&
      value.status !== "kept" &&
      value.status !== "broken") ||
    !isPromiseSource(value.source) ||
    !isNonEmptyString(value.recorded_by) ||
    (value.recorded_by_name !== undefined &&
      !isNullableString(value.recorded_by_name)) ||
    !isDateTime(value.created_at) ||
    !(value.resolved_at === null || isDateTime(value.resolved_at)) ||
    !(value.deleted_at === null || isDateTime(value.deleted_at))
  ) {
    return null;
  }

  return {
    id: value.id,
    invoice_id: value.invoice_id,
    promised_amount: value.promised_amount,
    promise_date: value.promise_date,
    status: value.status,
    source: value.source,
    recorded_by: value.recorded_by,
    ...(value.recorded_by_name !== undefined
      ? { recorded_by_name: value.recorded_by_name }
      : {}),
    created_at: value.created_at,
    resolved_at: value.resolved_at,
    deleted_at: value.deleted_at,
  };
}

export function parsePromiseRecords(value: unknown): PromiseRecord[] | null {
  if (!Array.isArray(value)) {
    return null;
  }

  const promises = value.map(parsePromiseRecord);
  return promises.every((promise) => promise !== null) ? promises : null;
}
