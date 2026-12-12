import type { Locale, TranslationKey } from "../i18n/dictionaries";
import { formatCurrency, formatNumber } from "../i18n/formatters";
import { isRecord } from "../lib/bff-client";

export type ConditionField =
  | "days_overdue"
  | "overdue_amount"
  | "total_outstanding"
  | "disputed_outstanding"
  | "customer_tier";

export type NumericOp = "gte" | "gt" | "eq" | "ne" | "lte" | "lt";
export type StringOp = "eq" | "ne";
export type ConditionOp = NumericOp | StringOp;

export type ConditionRow = {
  id: string;
  field: ConditionField;
  op: ConditionOp;
  value: string;
};

export type OutcomeState = {
  requiresManagerReview: boolean;
  contactSalesFirst: boolean;
  gracePeriodDays: string;
  recommendedAction: string;
  extraKeys: Record<string, unknown>;
};

export const NUMERIC_CONDITION_FIELDS = new Set<ConditionField>([
  "days_overdue",
  "overdue_amount",
  "total_outstanding",
  "disputed_outstanding",
]);

export const NUMERIC_OPS: readonly NumericOp[] = [
  "gte",
  "gt",
  "eq",
  "ne",
  "lte",
  "lt",
];

export const STRING_OPS: readonly StringOp[] = ["eq", "ne"];

const OP_SYMBOLS: Record<string, string> = {
  gte: "≥",
  gt: ">",
  eq: "=",
  ne: "≠",
  lte: "≤",
  lt: "<",
  in: "∈",
};

const KNOWN_OUTCOME_KEYS = new Set([
  "requires_manager_review",
  "contact_assigned_sales_rep_first",
  "grace_period_days",
  "recommended_action",
  "action",
]);

let rowCounter = 0;

export function nextConditionRowId(): string {
  rowCounter += 1;
  return `cond-row-${rowCounter}`;
}

export function defaultConditionRows(): ConditionRow[] {
  return [
    {
      id: nextConditionRowId(),
      field: "days_overdue",
      op: "gte",
      value: "60",
    },
  ];
}

export function defaultOutcomeState(): OutcomeState {
  return {
    requiresManagerReview: true,
    contactSalesFirst: false,
    gracePeriodDays: "",
    recommendedAction: "",
    extraKeys: {},
  };
}

export function isNumericConditionField(field: ConditionField): boolean {
  return NUMERIC_CONDITION_FIELDS.has(field);
}

export function conditionRowsToJson(
  rows: readonly ConditionRow[],
): Record<string, unknown> {
  const result: Record<string, Record<string, unknown>> = {};
  for (const row of rows) {
    const ops = result[row.field] ?? {};
    if (row.field === "customer_tier") {
      const normalized =
        row.value === "strategic" || row.value === "regular"
          ? row.value
          : "strategic";
      ops[row.op === "ne" ? "ne" : "eq"] = normalized;
    } else {
      const numeric = Number(row.value.trim());
      ops[row.op] = Number.isFinite(numeric) ? numeric : 0;
    }
    result[row.field] = ops;
  }
  return result;
}

export function jsonToConditionRows(condition: Record<string, unknown>): {
  rows: ConditionRow[];
  unsupported: boolean;
} {
  const rows: ConditionRow[] = [];
  let unsupported = false;

  for (const [field, rawOps] of Object.entries(condition)) {
    if (
      field !== "days_overdue" &&
      field !== "overdue_amount" &&
      field !== "total_outstanding" &&
      field !== "disputed_outstanding" &&
      field !== "customer_tier"
    ) {
      unsupported = true;
      continue;
    }
    if (!isRecord(rawOps)) {
      unsupported = true;
      continue;
    }
    for (const [op, val] of Object.entries(rawOps)) {
      if (field === "customer_tier") {
        if (
          (op !== "eq" && op !== "ne") ||
          (val !== "strategic" && val !== "regular")
        ) {
          unsupported = true;
          continue;
        }
        rows.push({
          id: nextConditionRowId(),
          field,
          op,
          value: val,
        });
      } else {
        if (
          op !== "gte" &&
          op !== "gt" &&
          op !== "eq" &&
          op !== "ne" &&
          op !== "lte" &&
          op !== "lt"
        ) {
          unsupported = true;
          continue;
        }
        if (
          typeof val !== "number" &&
          typeof val !== "string"
        ) {
          unsupported = true;
          continue;
        }
        rows.push({
          id: nextConditionRowId(),
          field,
          op,
          value: String(val),
        });
      }
    }
  }

  return {
    rows: rows.length > 0 ? rows : defaultConditionRows(),
    unsupported,
  };
}

export function outcomeStateToJson(
  state: OutcomeState,
): Record<string, unknown> {
  const out: Record<string, unknown> = { ...state.extraKeys };
  if (state.requiresManagerReview) {
    out.requires_manager_review = true;
  }
  if (state.contactSalesFirst) {
    out.contact_assigned_sales_rep_first = true;
  }
  const graceTrimmed = state.gracePeriodDays.trim();
  if (graceTrimmed) {
    const parsed = Number.parseInt(graceTrimmed, 10);
    if (Number.isFinite(parsed) && parsed >= 0) {
      out.grace_period_days = parsed;
    }
  }
  if (state.recommendedAction) {
    out.recommended_action = state.recommendedAction;
  }
  return out;
}

export function jsonToOutcomeState(
  outcome: Record<string, unknown>,
): OutcomeState {
  const extraKeys: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(outcome)) {
    if (!KNOWN_OUTCOME_KEYS.has(key)) {
      extraKeys[key] = value;
    }
  }
  const rawAction =
    typeof outcome.recommended_action === "string"
      ? outcome.recommended_action
      : typeof outcome.action === "string"
        ? outcome.action
        : "";
  const graceRaw = outcome.grace_period_days;
  return {
    requiresManagerReview: outcome.requires_manager_review === true,
    contactSalesFirst: outcome.contact_assigned_sales_rep_first === true,
    gracePeriodDays:
      typeof graceRaw === "number" || typeof graceRaw === "string"
        ? String(graceRaw)
        : "",
    recommendedAction: rawAction,
    extraKeys,
  };
}

export function describeConditionChips(
  condition: Record<string, unknown>,
  locale: Locale,
  t: (key: TranslationKey) => string,
): string[] {
  const chips: string[] = [];
  for (const [field, rawOps] of Object.entries(condition)) {
    if (!isRecord(rawOps)) {
      chips.push(`${field}: ${JSON.stringify(rawOps)}`);
      continue;
    }
    for (const [op, val] of Object.entries(rawOps)) {
      const symbol = OP_SYMBOLS[op] ?? op;
      if (field === "days_overdue" && typeof val === "number") {
        chips.push(
          t("policies.chip.daysOverdue")
            .replace("{op}", symbol)
            .replace("{val}", formatNumber(val, locale)),
        );
      } else if (
        (field === "overdue_amount" ||
          field === "total_outstanding" ||
          field === "disputed_outstanding") &&
        (typeof val === "number" || typeof val === "string")
      ) {
        const numeric = Number(val);
        const formatted = Number.isFinite(numeric)
          ? formatCurrency(numeric, locale)
          : String(val);
        const keyMap: Record<string, TranslationKey> = {
          overdue_amount: "policies.chip.overdueAmount",
          total_outstanding: "policies.chip.totalOutstanding",
          disputed_outstanding: "policies.chip.disputedOutstanding",
        };
        chips.push(
          t(keyMap[field])
            .replace("{op}", symbol)
            .replace("{val}", formatted),
        );
      } else if (field === "customer_tier") {
        const formatTier = (tier: unknown) =>
          tier === "strategic"
            ? t("policies.builder.tierStrategic")
            : tier === "regular"
              ? t("policies.builder.tierRegular")
              : String(tier);
        const valText = Array.isArray(val)
          ? val.map(formatTier).join(", ")
          : formatTier(val);
        chips.push(
          t("policies.chip.customerTier")
            .replace("{op}", symbol)
            .replace("{val}", valText),
        );
      } else if (field === "customer_id") {
        const valText = Array.isArray(val) ? val.join(", ") : String(val);
        chips.push(
          t("policies.chip.customerId")
            .replace("{op}", symbol)
            .replace("{val}", valText),
        );
      } else {
        chips.push(`${field} ${symbol} ${JSON.stringify(val)}`);
      }
    }
  }
  return chips;
}

export function describeOutcomeChips(
  outcome: Record<string, unknown>,
  locale: Locale,
  t: (key: TranslationKey) => string,
): string[] {
  const chips: string[] = [];
  for (const [key, value] of Object.entries(outcome)) {
    if (key === "requires_manager_review" && value === true) {
      chips.push(t("policies.chip.managerReview"));
    } else if (key === "contact_assigned_sales_rep_first" && value === true) {
      chips.push(t("policies.chip.contactSales"));
    } else if (
      key === "grace_period_days" &&
      (typeof value === "number" || typeof value === "string")
    ) {
      const numeric = Number(value);
      const formatted = Number.isFinite(numeric)
        ? formatNumber(numeric, locale)
        : String(value);
      chips.push(t("policies.chip.graceDays").replace("{days}", formatted));
    } else if (
      (key === "recommended_action" || key === "action") &&
      typeof value === "string"
    ) {
      const actionMap: Record<string, TranslationKey> = {
        ESCALATE_TO_MANAGER: "policies.builder.actionEscalate",
        TALK_TO_SALES_REP: "policies.builder.actionSales",
        WAIT: "policies.builder.actionWait",
      };
      const label = actionMap[value] ? t(actionMap[value]) : value;
      chips.push(t("policies.chip.action").replace("{action}", label));
    } else {
      chips.push(`${key}: ${JSON.stringify(value)}`);
    }
  }
  return chips;
}
