export type RecommendationStatus =
  | "pending"
  | "approved"
  | "edited"
  | "rejected";

export type RecommendationAction =
  | "CALL"
  | "WHATSAPP"
  | "EMAIL"
  | "WAIT"
  | "ESCALATE_TO_MANAGER"
  | "TALK_TO_SALES_REP";

export type RecommendationDraft = {
  id: string;
  tone: "formal" | "friendly" | "firm";
  original_text: string;
  edited_text: string | null;
  edit_reason: string | null;
  created_at: string;
};

export type Recommendation = {
  id: string;
  customer_id: string;
  agent_run_id: string;
  action: RecommendationAction;
  reasons: unknown[];
  citations: unknown[];
  requires_manager_review: boolean;
  status: RecommendationStatus;
  decided_by: string | null;
  decided_at: string | null;
  decision_reason: string | null;
  created_at: string;
  drafts: RecommendationDraft[];
};

export type PolicyCitation = {
  document: string;
  section: string | null;
  page: number | null;
};

export type GeneratedDraft = {
  customer_id: string;
  invoice_id: string;
  invoice_number: string;
  tone: "formal" | "friendly" | "firm";
  tone_source: "requested" | "tier_default";
  draft: string;
  balance: string;
  due_date: string;
  days_overdue: number | null;
  report_date: string;
  policy_citations: PolicyCitation[];
  policy_review_required: boolean;
  agent_run_id: string;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

function isDateTime(value: unknown): value is string {
  return typeof value === "string" && !Number.isNaN(Date.parse(value));
}

function isDate(value: unknown): value is string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    return false;
  }
  const parsed = new Date(`${value}T00:00:00.000Z`);
  return (
    !Number.isNaN(parsed.getTime()) &&
    parsed.toISOString().slice(0, 10) === value
  );
}

function isRecommendationStatus(
  value: unknown,
): value is RecommendationStatus {
  return (
    value === "pending" ||
    value === "approved" ||
    value === "edited" ||
    value === "rejected"
  );
}

function isRecommendationAction(
  value: unknown,
): value is RecommendationAction {
  return (
    value === "CALL" ||
    value === "WHATSAPP" ||
    value === "EMAIL" ||
    value === "WAIT" ||
    value === "ESCALATE_TO_MANAGER" ||
    value === "TALK_TO_SALES_REP"
  );
}

function isTone(value: unknown): value is RecommendationDraft["tone"] {
  return value === "formal" || value === "friendly" || value === "firm";
}

function parseRecommendationDraft(
  value: unknown,
): RecommendationDraft | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.id) ||
    !isTone(value.tone) ||
    typeof value.original_text !== "string" ||
    !isNullableString(value.edited_text) ||
    !isNullableString(value.edit_reason) ||
    !isDateTime(value.created_at)
  ) {
    return null;
  }

  return {
    id: value.id,
    tone: value.tone,
    original_text: value.original_text,
    edited_text: value.edited_text,
    edit_reason: value.edit_reason,
    created_at: value.created_at,
  };
}

function parseRecommendation(value: unknown): Recommendation | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.id) ||
    !isNonEmptyString(value.customer_id) ||
    !isNonEmptyString(value.agent_run_id) ||
    !isRecommendationAction(value.action) ||
    !Array.isArray(value.reasons) ||
    !Array.isArray(value.citations) ||
    typeof value.requires_manager_review !== "boolean" ||
    !isRecommendationStatus(value.status) ||
    !isNullableString(value.decided_by) ||
    !(value.decided_at === null || isDateTime(value.decided_at)) ||
    !isNullableString(value.decision_reason) ||
    !isDateTime(value.created_at) ||
    !Array.isArray(value.drafts)
  ) {
    return null;
  }

  const drafts = value.drafts.map(parseRecommendationDraft);
  if (!drafts.every((draft): draft is RecommendationDraft => draft !== null)) {
    return null;
  }

  return {
    id: value.id,
    customer_id: value.customer_id,
    agent_run_id: value.agent_run_id,
    action: value.action,
    reasons: value.reasons,
    citations: value.citations,
    requires_manager_review: value.requires_manager_review,
    status: value.status,
    decided_by: value.decided_by,
    decided_at: value.decided_at,
    decision_reason: value.decision_reason,
    created_at: value.created_at,
    drafts,
  };
}

export function parseRecommendations(value: unknown): Recommendation[] | null {
  if (!Array.isArray(value)) {
    return null;
  }
  const recommendations = value.map(parseRecommendation);
  return recommendations.every(
    (recommendation): recommendation is Recommendation =>
      recommendation !== null,
  )
    ? recommendations
    : null;
}

function parsePolicyCitation(value: unknown): PolicyCitation | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.document) ||
    !isNullableString(value.section) ||
    !(
      value.page === null ||
      (typeof value.page === "number" && Number.isInteger(value.page))
    )
  ) {
    return null;
  }

  return {
    document: value.document,
    section: value.section,
    page: typeof value.page === "number" ? value.page : null,
  };
}

export function parseGeneratedDraft(value: unknown): GeneratedDraft | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.customer_id) ||
    !isNonEmptyString(value.invoice_id) ||
    !isNonEmptyString(value.invoice_number) ||
    !isTone(value.tone) ||
    (value.tone_source !== "requested" &&
      value.tone_source !== "tier_default") ||
    !isNonEmptyString(value.draft) ||
    typeof value.balance !== "string" ||
    !/^\d+(?:\.\d+)?$/.test(value.balance) ||
    !isDate(value.due_date) ||
    !(
      value.days_overdue === null ||
      (typeof value.days_overdue === "number" &&
        Number.isInteger(value.days_overdue))
    ) ||
    !isDate(value.report_date) ||
    !Array.isArray(value.policy_citations) ||
    typeof value.policy_review_required !== "boolean" ||
    !isNonEmptyString(value.agent_run_id)
  ) {
    return null;
  }

  const policyCitations = value.policy_citations.map(parsePolicyCitation);
  if (
    !policyCitations.every(
      (citation): citation is PolicyCitation => citation !== null,
    )
  ) {
    return null;
  }

  return {
    customer_id: value.customer_id,
    invoice_id: value.invoice_id,
    invoice_number: value.invoice_number,
    tone: value.tone,
    tone_source: value.tone_source,
    draft: value.draft,
    balance: value.balance,
    due_date: value.due_date,
    days_overdue: value.days_overdue,
    report_date: value.report_date,
    policy_citations: policyCitations,
    policy_review_required: value.policy_review_required,
    agent_run_id: value.agent_run_id,
  };
}
