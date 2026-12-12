import { NextRequest, NextResponse } from "next/server";

import {
  bffErrorResponse,
  isPlainObject,
  proxyJsonBackendRequest,
  requireCsrf,
} from "../../lib/bff-proxy";

export const runtime = "nodejs";

const ALLOWED_TOP_LEVEL_FIELDS = new Set([
  "risk_weights",
  "risk_caps",
  "min_history_invoices",
  "insufficient_history_ratio",
  "urgency",
  "escalation_trigger_days",
  "promise_grace_days",
  "timezone",
  "grace_period_days",
  "reminder_cap",
  "tone_defaults_by_tier",
]);

const RISK_FIELDS = new Set([
  "days_overdue",
  "historical_payment_delay",
  "broken_promises",
  "recent_payment_behavior",
]);

const URGENCY_FIELDS = new Set([
  "broken_promise_multiplier",
  "broken_promise_window_days",
  "escalation_crossing_multiplier",
  "escalation_crossing_window_days",
  "upcoming_promise_multiplier",
  "upcoming_promise_window_days",
  "no_contact_multiplier",
  "follow_up_interval_days",
  "default_multiplier",
]);

const URGENCY_DAY_FIELDS = new Set([
  "broken_promise_window_days",
  "escalation_crossing_window_days",
  "upcoming_promise_window_days",
  "follow_up_interval_days",
]);

const VALID_TONES = new Set(["formal", "friendly", "firm"]);

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function isNonNegativeInt(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

function isPositiveInt(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value > 0;
}

function validateNumberRecord(
  value: unknown,
  allowedKeys: Set<string>,
  predicate: (item: unknown) => boolean,
): Record<string, number> | null {
  if (!isPlainObject(value)) {
    return null;
  }
  const keys = Object.keys(value);
  if (keys.length !== allowedKeys.size) {
    return null;
  }
  const result: Record<string, number> = {};
  for (const key of keys) {
    if (!allowedKeys.has(key) || !predicate(value[key])) {
      return null;
    }
    result[key] = value[key] as number;
  }
  return result;
}

export async function GET(request: NextRequest): Promise<NextResponse> {
  return proxyJsonBackendRequest(request, {
    path: "/api/v1/settings",
    method: "GET",
    serviceLabel: "Settings service",
  });
}

export async function PUT(request: NextRequest): Promise<NextResponse> {
  const csrfFailure = requireCsrf(request);
  if (csrfFailure) {
    return csrfFailure;
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return bffErrorResponse("Invalid JSON body", 400);
  }

  if (!isPlainObject(body)) {
    return bffErrorResponse("Invalid settings payload", 400);
  }

  for (const key of Object.keys(body)) {
    if (!ALLOWED_TOP_LEVEL_FIELDS.has(key)) {
      return bffErrorResponse("Unsupported settings field", 400);
    }
  }

  const sanitized: Record<string, unknown> = {};

  if ("risk_weights" in body) {
    const weights = validateNumberRecord(
      body.risk_weights,
      RISK_FIELDS,
      (val) => isNonNegativeInt(val) && val <= 100,
    );
    if (!weights) {
      return bffErrorResponse("Invalid risk_weights", 400);
    }
    sanitized.risk_weights = weights;
  }

  if ("risk_caps" in body) {
    const caps = validateNumberRecord(
      body.risk_caps,
      RISK_FIELDS,
      isPositiveInt,
    );
    if (!caps) {
      return bffErrorResponse("Invalid risk_caps", 400);
    }
    sanitized.risk_caps = caps;
  }

  if ("min_history_invoices" in body) {
    if (!isPositiveInt(body.min_history_invoices)) {
      return bffErrorResponse("Invalid min_history_invoices", 400);
    }
    sanitized.min_history_invoices = body.min_history_invoices;
  }

  if ("insufficient_history_ratio" in body) {
    if (
      !isFiniteNumber(body.insufficient_history_ratio) ||
      body.insufficient_history_ratio < 0 ||
      body.insufficient_history_ratio > 1
    ) {
      return bffErrorResponse("Invalid insufficient_history_ratio", 400);
    }
    sanitized.insufficient_history_ratio = body.insufficient_history_ratio;
  }

  if ("urgency" in body) {
    if (!isPlainObject(body.urgency)) {
      return bffErrorResponse("Invalid urgency settings", 400);
    }
    const urgencyKeys = Object.keys(body.urgency);
    if (urgencyKeys.length !== URGENCY_FIELDS.size) {
      return bffErrorResponse("Invalid urgency settings", 400);
    }
    const urgency: Record<string, number> = {};
    for (const key of urgencyKeys) {
      if (!URGENCY_FIELDS.has(key)) {
        return bffErrorResponse("Invalid urgency settings", 400);
      }
      const val = body.urgency[key];
      const valid = URGENCY_DAY_FIELDS.has(key)
        ? isPositiveInt(val)
        : isFiniteNumber(val) && val > 0;
      if (!valid) {
        return bffErrorResponse("Invalid urgency settings", 400);
      }
      urgency[key] = val as number;
    }
    sanitized.urgency = urgency;
  }

  if ("escalation_trigger_days" in body) {
    if (
      !Array.isArray(body.escalation_trigger_days) ||
      body.escalation_trigger_days.length === 0 ||
      !body.escalation_trigger_days.every(isPositiveInt)
    ) {
      return bffErrorResponse("Invalid escalation_trigger_days", 400);
    }
    sanitized.escalation_trigger_days = body.escalation_trigger_days;
  }

  if ("promise_grace_days" in body) {
    if (!isNonNegativeInt(body.promise_grace_days)) {
      return bffErrorResponse("Invalid promise_grace_days", 400);
    }
    sanitized.promise_grace_days = body.promise_grace_days;
  }

  if ("timezone" in body) {
    if (typeof body.timezone !== "string") {
      return bffErrorResponse("Invalid timezone", 400);
    }
    const trimmedTz = body.timezone.trim();
    if (!trimmedTz || trimmedTz.length > 64 || /\s/.test(trimmedTz)) {
      return bffErrorResponse("Invalid timezone", 400);
    }
    sanitized.timezone = trimmedTz;
  }

  if ("grace_period_days" in body) {
    if (body.grace_period_days === null) {
      sanitized.grace_period_days = null;
    } else if (isPlainObject(body.grace_period_days)) {
      const grace: Record<string, number> = {};
      for (const [tier, days] of Object.entries(body.grace_period_days)) {
        if (!tier.trim() || !isNonNegativeInt(days)) {
          return bffErrorResponse("Invalid grace_period_days", 400);
        }
        grace[tier] = days;
      }
      sanitized.grace_period_days = grace;
    } else {
      return bffErrorResponse("Invalid grace_period_days", 400);
    }
  }

  if ("reminder_cap" in body) {
    if (body.reminder_cap === null) {
      sanitized.reminder_cap = null;
    } else if (
      isPlainObject(body.reminder_cap) &&
      Object.keys(body.reminder_cap).length === 2 &&
      isPositiveInt(body.reminder_cap.count) &&
      isPositiveInt(body.reminder_cap.period_days)
    ) {
      sanitized.reminder_cap = {
        count: body.reminder_cap.count,
        period_days: body.reminder_cap.period_days,
      };
    } else {
      return bffErrorResponse("Invalid reminder_cap", 400);
    }
  }

  if ("tone_defaults_by_tier" in body) {
    if (body.tone_defaults_by_tier === null) {
      sanitized.tone_defaults_by_tier = null;
    } else if (
      isPlainObject(body.tone_defaults_by_tier) &&
      Object.keys(body.tone_defaults_by_tier).length === 2 &&
      typeof body.tone_defaults_by_tier.strategic === "string" &&
      VALID_TONES.has(body.tone_defaults_by_tier.strategic) &&
      typeof body.tone_defaults_by_tier.regular === "string" &&
      VALID_TONES.has(body.tone_defaults_by_tier.regular)
    ) {
      sanitized.tone_defaults_by_tier = {
        strategic: body.tone_defaults_by_tier.strategic,
        regular: body.tone_defaults_by_tier.regular,
      };
    } else {
      return bffErrorResponse("Invalid tone_defaults_by_tier", 400);
    }
  }

  return proxyJsonBackendRequest(request, {
    path: "/api/v1/settings",
    method: "PUT",
    serviceLabel: "Settings service",
    body: JSON.stringify(sanitized),
    csrfValidated: true,
  });
}
