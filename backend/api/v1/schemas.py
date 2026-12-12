from __future__ import annotations

import re
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.functional_serializers import PlainSerializer

from auth.permissions import Role
from auth.security import validate_password_strength

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

DecimalString = Annotated[
    Decimal,
    PlainSerializer(
        lambda value: format(value, "f"), return_type=str, when_used="json"
    ),
]


def _normalize_email(value: str) -> str:
    normalized = value.strip().lower()
    if not _EMAIL_PATTERN.match(normalized):
        raise ValueError("Invalid email address format.")
    return normalized


def _normalize_name(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError("Name must not be empty.")
    return normalized


class LoginRequest(BaseModel):
    """Credentials payload for POST /api/v1/auth/login."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "email": "owner@example.test",
                "password": "<password>",
                "tenant_id": "11111111-1111-4111-8111-111111111111",
            }
        }
    )

    email: str
    password: str = Field(min_length=1)
    tenant_id: UUID | None = None

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        return _normalize_email(value)


class UserResponse(BaseModel):
    """Public user representation; never includes password_hash."""

    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "example": {
                "id": "22222222-2222-4222-8222-222222222222",
                "tenant_id": "11111111-1111-4111-8111-111111111111",
                "name": "Example Owner",
                "email": "owner@example.test",
                "role": "OWNER",
                "created_at": "2026-11-26T12:00:00Z",
            }
        },
    )

    id: UUID
    tenant_id: UUID
    name: str
    email: str
    role: Role
    created_at: datetime


class TokenResponse(BaseModel):
    """Bearer token response returned on successful login."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "access_token": "<signed-access-token>",
                "token_type": "bearer",
                "expires_in": 3600,
                "user": {
                    "id": "22222222-2222-4222-8222-222222222222",
                    "tenant_id": "11111111-1111-4111-8111-111111111111",
                    "name": "Example Owner",
                    "email": "owner@example.test",
                    "role": "OWNER",
                    "created_at": "2026-11-26T12:00:00Z",
                },
            }
        }
    )

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserResponse


class UserCreateRequest(BaseModel):
    """Owner-only payload to create a user inside the current tenant."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "name": "Example Collector",
                "email": "collector@example.test",
                "password": "<password>",
                "role": "COLLECTOR",
            }
        }
    )

    name: str
    email: str
    password: str
    role: Role

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        return _normalize_name(value)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        return _normalize_email(value)

    @field_validator("password")
    @classmethod
    def _validate_password(cls, value: str) -> str:
        validate_password_strength(value)
        return value


class UserUpdateRequest(BaseModel):
    """Owner-only payload to update user attributes or role inside the current tenant."""

    model_config = ConfigDict(
        json_schema_extra={"example": {"role": "FINANCE_MANAGER"}}
    )

    name: str | None = None
    email: str | None = None
    role: Role | None = None
    password: str | None = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_name(value)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_email(value)

    @field_validator("password")
    @classmethod
    def _validate_password(cls, value: str | None) -> str | None:
        if value is None:
            return None
        validate_password_strength(value)
        return value


class ErrorResponse(BaseModel):
    """Error body returned by authentication and user-management endpoints."""

    detail: str


class RiskFactorResponse(BaseModel):
    factor: str
    points: int
    detail: str
    max_points: int | None = None


class RiskScoreResponse(BaseModel):
    """Persisted or live explainable risk score for one tenant-scoped customer."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID | None = None
    tenant_id: UUID
    customer_id: UUID
    score: int
    level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    factors: list[RiskFactorResponse]
    calculated_at: datetime
    is_live: bool = False


class CustomerSummaryResponse(BaseModel):
    """Tenant- and role-scoped customer record."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    name: str
    phone: str | None
    email: str | None
    credit_limit: Decimal | None
    payment_terms: str
    tier: str
    sales_rep: str | None
    assigned_collector: UUID | None
    assigned_collector_name: str | None = None
    preferred_channel: str | None
    contact_person: str | None
    status: str
    created_at: datetime
    outstanding_balance: DecimalString | None = None
    collectible_overdue: DecimalString | None = None
    disputed_outstanding: DecimalString | None = None
    disputed_invoice_count: int | None = None
    risk_score: int | None = None
    risk_level: str | None = None


class CustomerUpdateRequest(BaseModel):
    """Owner or Finance Manager payload to edit customer attributes."""

    model_config = ConfigDict(extra="forbid")

    tier: Literal["strategic", "regular"] | None = None
    assigned_collector: UUID | None = None
    preferred_channel: Literal["call", "whatsapp", "email"] | None = None
    phone: str | None = Field(default=None, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    contact_person: str | None = Field(default=None, max_length=200)
    sales_rep: str | None = Field(default=None, max_length=200)
    payment_terms: str | None = Field(default=None, max_length=100)
    credit_limit: Decimal | None = None
    status: Literal["active", "inactive"] | None = None

    @field_validator("phone", "contact_person", "sales_rep")
    @classmethod
    def _normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None

    @field_validator("email")
    @classmethod
    def _validate_optional_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            return None
        return _normalize_email(stripped)

    @field_validator("payment_terms")
    @classmethod
    def _validate_payment_terms(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("payment_terms must not be empty.")
        return normalized

    @field_validator("credit_limit")
    @classmethod
    def _validate_credit_limit(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        if not value.is_finite():
            raise ValueError("credit_limit must be a finite number.")
        sign, _digits, exponent = value.as_tuple()
        if sign:
            raise ValueError("credit_limit must not be negative.")
        if max(-exponent, 0) > 2:
            raise ValueError("credit_limit supports at most two decimal places.")
        integer_digits = max(value.adjusted() + 1, 0) if value else 0
        if integer_digits > 12:
            raise ValueError("credit_limit exceeds the supported NUMERIC(14,2) limit.")
        return value.quantize(Decimal("0.01"))

    @model_validator(mode="after")
    def _reject_null_non_nullable_fields(self) -> CustomerUpdateRequest:
        for field_name in ("tier", "payment_terms", "status"):
            if (
                field_name in self.model_fields_set
                and getattr(self, field_name) is None
            ):
                raise ValueError(f"{field_name} cannot be null.")
        return self


class CustomerInvoiceResponse(BaseModel):
    """Invoice row and as-of receivables values for a customer profile."""

    id: UUID
    invoice_number: str
    amount: DecimalString
    paid_amount: DecimalString
    balance: DecimalString | None
    credit_balance: DecimalString = Decimal("0")
    due_date: date
    status: Literal["open", "paid", "disputed"]
    days_overdue: int | None
    dispute_reason: str | None = None


class CustomerInvoiceListResponse(BaseModel):
    """Customer invoice rows plus T-013 totals as of the reported date."""

    report_date: date
    total_outstanding: DecimalString
    overdue_amount: DecimalString
    disputed_outstanding: DecimalString = Decimal("0")
    disputed_invoice_count: int = 0
    total_credit_balance: DecimalString = Decimal("0")
    invoices: list[CustomerInvoiceResponse]


class InvoiceDisputeRequest(BaseModel):
    """Toggle dispute status on a customer invoice (AC-012 / FR-28)."""

    model_config = ConfigDict(extra="forbid")

    disputed: bool
    reason: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _validate_reason(self) -> InvoiceDisputeRequest:
        if self.reason is not None:
            stripped = self.reason.strip()
            self.reason = stripped or None
        if self.disputed and not self.reason:
            raise ValueError(
                "A non-empty dispute reason is required when marking an invoice disputed."
            )
        return self


class DisputedInvoiceItemResponse(BaseModel):
    """One disputed invoice with as-of balance and batch-resolved display names."""

    id: UUID
    customer_id: UUID
    customer_name: str
    invoice_number: str
    invoice_date: date
    due_date: date
    amount: DecimalString
    paid_amount: DecimalString
    balance: DecimalString
    days_overdue: int | None
    status: Literal["disputed"]
    dispute_reason: str | None = None
    disputed_by: UUID | None = None
    disputed_by_name: str | None = None
    disputed_at: datetime | None = None
    assigned_collector: UUID | None = None
    assigned_collector_name: str | None = None


class DisputedInvoiceListResponse(BaseModel):
    """Tenant- and role-scoped list of disputed invoices as of report_date."""

    report_date: date
    count: int
    total_disputed_outstanding: DecimalString
    items: list[DisputedInvoiceItemResponse]


class DraftGenerationRequest(BaseModel):
    """Request a draft for one tenant-scoped invoice, optionally selecting a tone."""

    model_config = ConfigDict(extra="forbid")

    invoice_id: UUID
    tone: Literal["formal", "friendly", "firm"] | None = None
    override_reminder_cap: bool = False


class PolicyCitationResponse(BaseModel):
    document: str
    section: str | None
    page: int | None


class DraftGenerationResponse(BaseModel):
    """Arabic message draft and the trusted financial context used to create it."""

    customer_id: UUID
    invoice_id: UUID
    invoice_number: str
    tone: Literal["formal", "friendly", "firm"]
    tone_source: Literal["requested", "tier_default"]
    draft: str
    balance: DecimalString
    due_date: date
    days_overdue: int | None
    report_date: date
    policy_citations: list[PolicyCitationResponse]
    policy_review_required: bool
    agent_run_id: UUID
    reminder_cap_reached: bool = False
    reminder_cap_overridden: bool = False


class CustomerPaymentResponse(BaseModel):
    """Payment history row linked to its tenant-scoped invoice."""

    id: UUID
    invoice_id: UUID
    invoice_number: str
    amount: DecimalString
    payment_date: date
    method: str


class PolicyDocumentType(str, Enum):
    CREDIT_POLICY = "credit_policy"
    COLLECTION_POLICY = "collection_policy"
    PAYMENT_TERMS = "payment_terms"
    TEMPLATE = "template"
    CONTRACT = "contract"
    OTHER = "other"


class PolicyDocumentResponse(BaseModel):
    id: UUID
    tenant_id: UUID
    name: str
    type: PolicyDocumentType
    effective_date: date | None
    chunk_count: int
    sections: list[str] = Field(default_factory=list)
    created_at: datetime | None = None


class PolicyDocumentChunkResponse(BaseModel):
    id: UUID
    section: str | None = None
    page: int | None = None
    text: str


class PolicyDocumentChunksResponse(BaseModel):
    document_id: UUID
    document_name: str
    document_type: PolicyDocumentType
    effective_date: date | None = None
    chunks: list[PolicyDocumentChunkResponse]


class DashboardMetricResponse(BaseModel):
    availability: Literal["available", "unavailable"]
    value: DecimalString | None
    reason: str | None


class DashboardDsoResponse(BaseModel):
    value: DecimalString | None
    opening_ar_assumed: bool
    null_reason: Literal["zero_credit_sales"] | None


class DashboardKpisResponse(BaseModel):
    availability: Literal["available"]
    total_receivables: DecimalString
    overdue_receivables: DecimalString
    overdue_ratio: DecimalString | None
    disputed_outstanding: DecimalString
    disputed_overdue: DecimalString = Decimal("0")
    adbt_days: DecimalString | None
    dso: DashboardDsoResponse
    high_risk_exposure: DashboardMetricResponse


class DashboardForecastWindowResponse(BaseModel):
    availability: Literal["available", "unavailable"]
    window_start: date | None = None
    window_end: date | None = None
    low: DecimalString | None
    expected: DecimalString | None
    high: DecimalString | None
    confidence: str | None
    excluded_disputed_amount: DecimalString | None = None
    unforecasted_amount: DecimalString | None = None


class DashboardExpectedCashResponse(BaseModel):
    availability: Literal["available", "unavailable"]
    reason: str | None
    next_7_days: DashboardForecastWindowResponse
    next_30_days: DashboardForecastWindowResponse


class ForecastResponse(BaseModel):
    as_of: date
    window_days: Literal[7, 30]
    window_start: date
    window_end: date
    availability: Literal["available", "unavailable"]
    low: DecimalString | None
    expected: DecimalString | None
    high: DecimalString | None
    confidence: Literal["high", "medium", "low"] | None
    excluded_disputed_amount: DecimalString
    unavailable_reason: Literal["insufficient_history"] | None


class DashboardAgingBucketResponse(BaseModel):
    key: str
    lower_day: int | None
    upper_day: int | None
    total: DecimalString
    disputed: DecimalString


class DashboardAgingResponse(BaseModel):
    availability: Literal["available"]
    buckets: list[DashboardAgingBucketResponse]


class DashboardTopAccountResponse(BaseModel):
    customer_id: UUID
    customer_name: str
    overdue_amount: DecimalString
    disputed_overdue_amount: DecimalString


class DashboardTopAccountsResponse(BaseModel):
    availability: Literal["available"]
    ordering: Literal["overdue_amount_descending"]
    items: list[DashboardTopAccountResponse]


class DashboardRiskBucketResponse(BaseModel):
    count: int = Field(ge=0)
    exposure: DecimalString


class DashboardRiskDistributionResponse(BaseModel):
    low: DashboardRiskBucketResponse
    medium: DashboardRiskBucketResponse
    high: DashboardRiskBucketResponse
    critical: DashboardRiskBucketResponse


class ExecutiveDashboardResponse(BaseModel):
    report_date: date
    period_start: date
    period_end: date
    data_state: Literal["available", "empty"]
    kpis: DashboardKpisResponse
    expected_cash: DashboardExpectedCashResponse
    aging: DashboardAgingResponse
    top_accounts: DashboardTopAccountsResponse
    risk_distribution: DashboardRiskDistributionResponse | None = None


class HealthReportAgingBucketResponse(BaseModel):
    key: str
    lower_day: int | None
    upper_day: int | None
    total: DecimalString
    disputed_subtotal: DecimalString
    account_count: int = Field(ge=0)
    invoice_count: int = Field(ge=0)


class HealthReportAgingBucketDefinitionResponse(BaseModel):
    key: str
    lower_day: int | None
    upper_day: int | None


class HealthReportAgingResponse(BaseModel):
    availability: Literal["available", "empty"]
    bucket_definitions: list[HealthReportAgingBucketDefinitionResponse]
    buckets: list[HealthReportAgingBucketResponse]
    disputed_subtotal: DecimalString


class HealthReportTopAccountResponse(BaseModel):
    customer_id: UUID
    customer_name: str
    tier: Literal["strategic", "regular"]
    risk_score: int = Field(ge=0, le=100)
    risk_level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    overdue_exposure: DecimalString
    max_days_overdue: int = Field(ge=1)
    urgency_multiplier: DecimalString
    priority: int = Field(ge=0, le=100)
    suggested_action: Literal[
        "CALL",
        "WHATSAPP",
        "EMAIL",
        "WAIT",
        "ESCALATE_TO_MANAGER",
        "TALK_TO_SALES_REP",
    ]


class HealthReportTopAccountsResponse(BaseModel):
    availability: Literal["available", "empty"]
    ordering: Literal["priority_descending"]
    items: list[HealthReportTopAccountResponse]


class HealthReportForecastWindowResponse(BaseModel):
    availability: Literal["available", "unavailable"]
    low: DecimalString | None
    expected: DecimalString | None
    high: DecimalString | None
    confidence: Literal["high", "medium", "low"] | None
    unavailable_reason: Literal["insufficient_history"] | None


class HealthReportExpectedCashResponse(BaseModel):
    next_7_days: HealthReportForecastWindowResponse
    next_30_days: HealthReportForecastWindowResponse


class HealthReportResponse(BaseModel):
    report_date: date
    data_state: Literal["available", "empty"]
    total_outstanding: DecimalString
    overdue_outstanding: DecimalString
    disputed_subtotal: DecimalString
    aging: HealthReportAgingResponse
    risk_distribution: dict[str, int]
    top_accounts: HealthReportTopAccountsResponse
    expected_cash: HealthReportExpectedCashResponse


class MemoryStrictSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class CollectionQueueItemResponse(MemoryStrictSchema):
    customer_id: UUID
    customer_name: str
    tier: Literal["strategic", "regular"]
    risk_score: int = Field(ge=0, le=100)
    risk_level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    overdue_exposure: DecimalString
    max_days_overdue: int = Field(ge=1)
    urgency_multiplier: DecimalString
    urgency_reasons: list[
        Literal[
            "broken_promise_recent",
            "escalation_trigger_crossed",
            "promise_due_soon",
            "follow_up_overdue",
            "default",
        ]
    ]
    priority: int = Field(ge=0, le=100)
    suggested_action: Literal[
        "CALL",
        "WHATSAPP",
        "EMAIL",
        "WAIT",
        "ESCALATE_TO_MANAGER",
        "TALK_TO_SALES_REP",
    ]
    requires_manager_review: bool
    credit_balance: DecimalString = Decimal("0")


class CollectionQueueResponse(MemoryStrictSchema):
    report_date: date
    items: list[CollectionQueueItemResponse]


class CustomerNoteCreateRequest(MemoryStrictSchema):
    text: str = Field(min_length=1, max_length=5000)

    @field_validator("text")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Text must not be empty.")
        return normalized


class CallResultCreateRequest(MemoryStrictSchema):
    text: str = Field(min_length=1, max_length=5000)

    @field_validator("text")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Text must not be empty.")
        return normalized


class CustomerNoteResponse(MemoryStrictSchema):
    id: UUID
    tenant_id: UUID
    customer_id: UUID
    note_type: Literal["collector", "sales_rep", "call_outcome"]
    text: str
    author_id: UUID
    author_name: str | None = None
    source: Literal["ui", "import"]
    created_at: datetime
    deleted_at: datetime | None = None


class MemoryRecallRequest(MemoryStrictSchema):
    query: str = Field(min_length=1, max_length=2000)

    @field_validator("query")
    @classmethod
    def normalize_query(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Query must not be empty.")
        return normalized


class MemoryCitation(MemoryStrictSchema):
    type: Literal["customer_note"]
    note_id: UUID


class RetrievedMemoryResponse(MemoryStrictSchema):
    id: UUID
    customer_id: UUID
    text: str
    note_type: str
    author_id: UUID
    source: str
    created_at: datetime
    relevance: float
    is_recent: bool
    citation: MemoryCitation


class MemoryRecallResponse(MemoryStrictSchema):
    query: str
    customer_id: UUID
    memories: list[RetrievedMemoryResponse]
    no_relevant_memory_found: bool


class CustomerAgentQuestionRequest(MemoryStrictSchema):
    query: str = Field(min_length=1, max_length=2000)
    language: Literal["English", "Arabic"] = "English"

    @field_validator("query")
    @classmethod
    def normalize_agent_query(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Query must not be empty.")
        return normalized


class CustomerAgentToolQuestionRequest(MemoryStrictSchema):
    query: str = Field(min_length=1, max_length=2000)
    language: Literal["English", "Arabic"] = "English"
    report_date: date

    @field_validator("query")
    @classmethod
    def normalize_agent_query(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Query must not be empty.")
        return normalized


class CustomerAgentAnswerResponse(MemoryStrictSchema):
    answer: str
    status: str
    agent_run_id: UUID
    memories_used: list[RetrievedMemoryResponse]


class CustomerAgentToolAnswerResponse(MemoryStrictSchema):
    answer: str
    status: str
    agent_run_id: UUID


class CopilotAskRequest(MemoryStrictSchema):
    query: str = Field(min_length=1, max_length=2000)
    language: Literal["English", "Arabic"] = "English"
    report_date: date | None = None
    conversation_id: UUID | None = None

    @field_validator("query")
    @classmethod
    def normalize_copilot_query(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Query must not be empty.")
        return normalized


class CopilotAskResponse(MemoryStrictSchema):
    answer: str
    status: str
    agent_run_id: UUID
    conversation_id: UUID
    tools_used: list[str]
    policy_citations: list[PolicyCitationResponse]
    memories_used: list[dict[str, Any]]
    requires_human_review: bool
    no_relevant_policy_found: bool


class ConversationMessageResponse(MemoryStrictSchema):
    id: UUID
    role: Literal["user", "assistant", "tool"]
    content: str
    is_summary: bool
    created_at: datetime


class ConversationSummaryResponse(MemoryStrictSchema):
    id: UUID
    customer_id: UUID | None
    created_at: datetime
    message_count: int
    last_message_preview: str | None = None


class ConversationDetailResponse(MemoryStrictSchema):
    id: UUID
    customer_id: UUID | None
    created_at: datetime
    messages: list[ConversationMessageResponse]


class PromiseCreateRequest(MemoryStrictSchema):
    invoice_id: UUID
    promised_amount: Decimal = Field(gt=Decimal("0"))
    promise_date: date

    @field_validator("promised_amount")
    @classmethod
    def normalize_promised_amount(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError("Promised amount must be a finite number.")
        sign, _digits, exponent = value.as_tuple()
        if sign:
            raise ValueError("Promised amount must be positive.")
        decimal_places = max(-exponent, 0)
        if decimal_places > 2:
            raise ValueError("Promised amount supports at most two decimal places.")
        integer_digits = max(value.adjusted() + 1, 0) if value else 0
        if integer_digits > 12:
            raise ValueError(
                "Promised amount exceeds the supported NUMERIC(14,2) limit."
            )
        normalized = value.quantize(Decimal("0.01"))
        if normalized.as_tuple().exponent != -2:
            return normalized
        return normalized

    @field_validator("promise_date")
    @classmethod
    def validate_promise_date_bounds(cls, value: date) -> date:
        if value.year < 1900 or value.year >= 9999:
            raise ValueError("Promise date is out of supported range.")
        return value


class PromiseResponse(MemoryStrictSchema):
    id: UUID
    tenant_id: UUID
    customer_id: UUID
    invoice_id: UUID
    promised_amount: DecimalString
    promise_date: date
    status: Literal["pending", "kept", "broken"]
    source: Literal["ui", "import"] | None
    recorded_by: UUID
    recorded_by_name: str | None = None
    created_at: datetime
    resolved_at: datetime | None
    deleted_at: datetime | None = None


class RecommendationDraftResponse(MemoryStrictSchema):
    id: UUID
    tone: Literal["formal", "friendly", "firm"]
    original_text: str
    edited_text: str | None = None
    edit_reason: str | None = None
    created_at: datetime


class RecommendationResponse(MemoryStrictSchema):
    id: UUID
    tenant_id: UUID
    customer_id: UUID
    agent_run_id: UUID
    action: Literal[
        "CALL",
        "WHATSAPP",
        "EMAIL",
        "WAIT",
        "ESCALATE_TO_MANAGER",
        "TALK_TO_SALES_REP",
    ]
    reasons: list[Any]
    citations: list[Any]
    requires_manager_review: bool
    status: Literal["pending", "approved", "edited", "rejected"]
    decided_by: UUID | None = None
    decided_at: datetime | None = None
    decision_reason: str | None = None
    created_at: datetime
    drafts: list[RecommendationDraftResponse] = []
    policy_passages: list[dict[str, Any]] = []
    memories_used: list[dict[str, Any]] = []
    no_relevant_policy_found: bool | None = None
    conflicting_policies: bool | None = None
    has_disputed_invoices: bool | None = None
    reminder_cap_reached: bool | None = None


class RecommendationGenerateRequest(MemoryStrictSchema):
    report_date: date | None = None
    include_draft: bool = False
    tone: Literal["formal", "friendly", "firm"] | None = None
    invoice_id: UUID | None = None


class RecommendationApproveRequest(MemoryStrictSchema):
    edited_text: str | None = Field(default=None, max_length=5000)
    reason: str | None = Field(default=None, max_length=5000)

    @model_validator(mode="after")
    def edited_text_requires_reason(self) -> RecommendationApproveRequest:
        if self.edited_text is not None and not self.reason:
            raise ValueError(
                "Approval reason must not be empty when edited text is supplied."
            )
        return self

    @field_validator("edited_text")
    @classmethod
    def normalize_edited_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("Edited text must not be empty.")
        return normalized

    @field_validator("reason")
    @classmethod
    def normalize_approval_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("Approval reason must not be empty.")
        return normalized


class RecommendationRejectRequest(MemoryStrictSchema):
    reason: str = Field(min_length=1, max_length=5000)

    @field_validator("reason")
    @classmethod
    def normalize_rejection_reason(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Rejection reason must not be empty.")
        return normalized


TaskPriority = Literal["HIGH", "MEDIUM", "LOW"]
TaskAction = Literal[
    "CALL",
    "WHATSAPP",
    "EMAIL",
    "WAIT",
    "ESCALATE_TO_MANAGER",
    "TALK_TO_SALES_REP",
]
TaskStatus = Literal["pending", "done", "cancelled"]


class TaskCreateRequest(MemoryStrictSchema):
    """Create a task from an approved recommendation.

    Customer, action, priority, and status are derived server-side. Sending
    those fields is rejected as an unknown field.
    """

    recommendation_id: UUID
    due_at: datetime
    assigned_to: UUID | None = None
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("due_at")
    @classmethod
    def normalize_create_due_at(cls, value: datetime) -> datetime:
        return _normalize_task_due_at(value)

    @field_validator("notes")
    @classmethod
    def normalize_create_notes(cls, value: str | None) -> str | None:
        return _normalize_task_notes(value)


class TaskUpdateRequest(MemoryStrictSchema):
    assigned_to: UUID | None = None
    priority: TaskPriority | None = None
    due_at: datetime | None = None
    status: Literal["done", "cancelled"] | None = None
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("due_at")
    @classmethod
    def normalize_update_due_at(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return _normalize_task_due_at(value)

    @field_validator("notes")
    @classmethod
    def normalize_update_notes(cls, value: str | None) -> str | None:
        return _normalize_task_notes(value)

    @model_validator(mode="after")
    def require_updatable_field(self) -> TaskUpdateRequest:
        if not self.model_fields_set:
            raise ValueError("At least one field must be updated.")
        for field in ("assigned_to", "priority", "due_at", "status"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"Task {field} cannot be null.")
        return self


class CollectionTaskResponse(MemoryStrictSchema):
    id: UUID
    tenant_id: UUID
    customer_id: UUID
    customer_name: str | None = None
    recommendation_id: UUID
    assigned_to: UUID
    assigned_to_name: str | None = None
    priority: TaskPriority
    action: TaskAction
    due_at: datetime
    status: TaskStatus
    notes: str | None = None
    created_by: UUID
    created_at: datetime


class AuditLogResponse(MemoryStrictSchema):
    id: UUID
    tenant_id: UUID
    user_id: UUID
    user_name: str | None = None
    action: str
    entity_type: str
    entity_id: str
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    created_at: datetime


def _normalize_task_due_at(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Task due date must include a timezone offset.")
    return value.astimezone(timezone.utc)


def _normalize_task_notes(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    return normalized or None
