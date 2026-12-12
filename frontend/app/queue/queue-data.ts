export type QueueRiskLevel = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
export type QueueTier = "strategic" | "regular";
export type QueueUrgencyReason =
  | "broken_promise_recent"
  | "escalation_trigger_crossed"
  | "promise_due_soon"
  | "follow_up_overdue"
  | "default";

export const queueSuggestedActions = [
  "CALL",
  "WHATSAPP",
  "EMAIL",
  "WAIT",
  "ESCALATE_TO_MANAGER",
  "TALK_TO_SALES_REP",
] as const;
export type QueueSuggestedAction = (typeof queueSuggestedActions)[number];

export const queueRiskLevels = [
  "LOW",
  "MEDIUM",
  "HIGH",
  "CRITICAL",
] as const satisfies readonly QueueRiskLevel[];

export const queueUrgencyReasons = [
  "broken_promise_recent",
  "escalation_trigger_crossed",
  "promise_due_soon",
  "follow_up_overdue",
  "default",
] as const satisfies readonly QueueUrgencyReason[];

export type QueueItem = {
  customer_id: string;
  customer_name: string;
  tier: QueueTier;
  risk_score: number;
  risk_level: QueueRiskLevel;
  overdue_exposure: string;
  max_days_overdue: number;
  urgency_multiplier: string;
  urgency_reasons: QueueUrgencyReason[];
  priority: number;
  suggested_action: QueueSuggestedAction;
  requires_manager_review: boolean;
  credit_balance?: string;
};

export type CollectionQueue = {
  report_date: string;
  items: QueueItem[];
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isBoundedInteger(
  value: unknown,
  minimum: number,
  maximum: number,
): value is number {
  return (
    typeof value === "number" &&
    Number.isInteger(value) &&
    value >= minimum &&
    value <= maximum
  );
}

function isDecimalString(value: unknown): value is string {
  return typeof value === "string" && /^\d+(?:\.\d+)?$/.test(value);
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

function isRiskLevel(value: unknown): value is QueueRiskLevel {
  return (queueRiskLevels as readonly unknown[]).includes(value);
}

function isSuggestedAction(value: unknown): value is QueueSuggestedAction {
  return (queueSuggestedActions as readonly unknown[]).includes(value);
}

function isUrgencyReason(value: unknown): value is QueueUrgencyReason {
  return (queueUrgencyReasons as readonly unknown[]).includes(value);
}

function hasExactKeys(
  value: Record<string, unknown>,
  keys: readonly string[],
): boolean {
  return (
    Object.keys(value).length === keys.length &&
    keys.every((key) => Object.hasOwn(value, key))
  );
}

const queueItemKeys = [
  "customer_id",
  "customer_name",
  "tier",
  "risk_score",
  "risk_level",
  "overdue_exposure",
  "max_days_overdue",
  "urgency_multiplier",
  "urgency_reasons",
  "priority",
  "suggested_action",
  "requires_manager_review",
] as const;

const queueItemOptionalKeys = ["credit_balance"] as const;

function hasAllowedKeys(
  value: Record<string, unknown>,
  requiredKeys: readonly string[],
  optionalKeys: readonly string[],
): boolean {
  const allowed = new Set([...requiredKeys, ...optionalKeys]);
  const keys = Object.keys(value);
  return (
    requiredKeys.every((key) => Object.hasOwn(value, key)) &&
    keys.every((key) => allowed.has(key))
  );
}

function parseQueueItem(value: unknown): QueueItem | null {
  if (
    !isRecord(value) ||
    !hasAllowedKeys(value, queueItemKeys, queueItemOptionalKeys) ||
    typeof value.customer_id !== "string" ||
    value.customer_id.length === 0 ||
    typeof value.customer_name !== "string" ||
    value.customer_name.length === 0 ||
    (value.tier !== "strategic" && value.tier !== "regular") ||
    !isBoundedInteger(value.risk_score, 0, 100) ||
    !isRiskLevel(value.risk_level) ||
    !isDecimalString(value.overdue_exposure) ||
    !isBoundedInteger(value.max_days_overdue, 1, Number.MAX_SAFE_INTEGER) ||
    !isDecimalString(value.urgency_multiplier) ||
    !/[1-9]/.test(value.urgency_multiplier.replace(/\D/g, "")) ||
    !Array.isArray(value.urgency_reasons) ||
    !value.urgency_reasons.every(isUrgencyReason) ||
    !isBoundedInteger(value.priority, 0, 100) ||
    !isSuggestedAction(value.suggested_action) ||
    typeof value.requires_manager_review !== "boolean" ||
    (value.credit_balance !== undefined &&
      !isDecimalString(value.credit_balance))
  ) {
    return null;
  }

  return {
    customer_id: value.customer_id,
    customer_name: value.customer_name,
    tier: value.tier,
    risk_score: value.risk_score,
    risk_level: value.risk_level,
    overdue_exposure: value.overdue_exposure,
    max_days_overdue: value.max_days_overdue,
    urgency_multiplier: value.urgency_multiplier,
    urgency_reasons: value.urgency_reasons,
    priority: value.priority,
    suggested_action: value.suggested_action,
    requires_manager_review: value.requires_manager_review,
    ...(value.credit_balance !== undefined
      ? { credit_balance: value.credit_balance }
      : {}),
  };
}

/** Validate the queue response; any unexpected shape is rejected as a whole. */
export function parseCollectionQueue(value: unknown): CollectionQueue | null {
  if (
    !isRecord(value) ||
    !hasExactKeys(value, ["report_date", "items"]) ||
    !isIsoDate(value.report_date) ||
    !Array.isArray(value.items)
  ) {
    return null;
  }

  const items = value.items.map(parseQueueItem);
  if (items.some((item) => item === null)) {
    return null;
  }

  return {
    report_date: value.report_date,
    items: items as QueueItem[],
  };
}
