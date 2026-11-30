from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator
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


class RiskScoreResponse(BaseModel):
    """Persisted, explainable risk score for one tenant-scoped customer."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    customer_id: UUID
    score: int
    level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    factors: list[RiskFactorResponse]
    calculated_at: datetime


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
    preferred_channel: str | None
    contact_person: str | None
    status: str
    created_at: datetime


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
    adbt_days: DecimalString | None
    dso: DashboardDsoResponse
    high_risk_exposure: DashboardMetricResponse


class DashboardForecastWindowResponse(BaseModel):
    availability: Literal["available", "unavailable"]
    low: DecimalString | None
    expected: DecimalString | None
    high: DecimalString | None
    confidence: str | None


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


class ExecutiveDashboardResponse(BaseModel):
    report_date: date
    period_start: date
    period_end: date
    data_state: Literal["available", "empty"]
    kpis: DashboardKpisResponse
    expected_cash: DashboardExpectedCashResponse
    aging: DashboardAgingResponse
    top_accounts: DashboardTopAccountsResponse
