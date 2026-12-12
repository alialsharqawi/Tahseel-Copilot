from __future__ import annotations

import math
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_validator,
    model_validator,
)

RuleType = Literal["escalation", "grace_period", "limit", "review_required"]
Tone = Literal["formal", "friendly", "firm"]

_NUMERIC_CONDITION_FIELDS = frozenset(
    {
        "days_overdue",
        "overdue_amount",
        "total_outstanding",
        "disputed_outstanding",
    }
)
_NUMERIC_CONDITION_OPERATORS = frozenset({"eq", "ne", "gt", "gte", "lt", "lte"})
_STRING_CONDITION_FIELDS = frozenset({"customer_tier", "customer_id"})
_STRING_CONDITION_OPERATORS = frozenset({"eq", "ne", "in"})
_ALLOWED_CUSTOMER_TIERS = frozenset({"strategic", "regular"})


def _validate_numeric_condition_value(
    field: str, operator: str, value: JsonValue
) -> None:
    if isinstance(value, bool):
        raise ValueError(
            f"Condition '{field}.{operator}' must be a numeric value, not boolean."
        )
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"Condition '{field}.{operator}' must be finite.")
    if not isinstance(value, (int, float, str)):
        raise ValueError(f"Condition '{field}.{operator}' must be a numeric value.")
    try:
        parsed = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(
            f"Condition '{field}.{operator}' must be a valid decimal number."
        ) from exc
    if not parsed.is_finite():
        raise ValueError(f"Condition '{field}.{operator}' must be finite.")


def _validate_string_condition_value(
    field: str, operator: str, value: JsonValue
) -> None:
    if operator == "in":
        if not isinstance(value, list) or not value:
            raise ValueError(
                f"Condition '{field}.in' must be a non-empty list of strings."
            )
        for item in value:
            if not isinstance(item, str) or not item.strip():
                raise ValueError(
                    f"Condition '{field}.in' values must be non-empty strings."
                )
            if field == "customer_tier" and item not in _ALLOWED_CUSTOMER_TIERS:
                raise ValueError(
                    f"Condition 'customer_tier.in' contains unsupported tier '{item}'."
                )
        return

    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Condition '{field}.{operator}' must be a non-empty string.")
    if field == "customer_tier" and value not in _ALLOWED_CUSTOMER_TIERS:
        raise ValueError(
            f"Condition 'customer_tier.{operator}' contains unsupported tier '{value}'."
        )


def _validate_rule_condition(condition: dict[str, JsonValue]) -> dict[str, JsonValue]:
    if not condition:
        raise ValueError("Rule condition must contain at least one criterion.")
    allowed_fields = _NUMERIC_CONDITION_FIELDS | _STRING_CONDITION_FIELDS
    for field, raw_ops in condition.items():
        if field not in allowed_fields:
            raise ValueError(f"Unsupported condition field '{field}'.")
        if not isinstance(raw_ops, dict) or not raw_ops:
            raise ValueError(
                f"Condition '{field}' must be a non-empty operator object."
            )
        if field in _NUMERIC_CONDITION_FIELDS:
            for operator, value in raw_ops.items():
                if operator not in _NUMERIC_CONDITION_OPERATORS:
                    raise ValueError(
                        f"Unsupported operator '{operator}' for numeric field '{field}'."
                    )
                _validate_numeric_condition_value(field, operator, value)
        else:
            for operator, value in raw_ops.items():
                if operator not in _STRING_CONDITION_OPERATORS:
                    raise ValueError(
                        f"Unsupported operator '{operator}' for field '{field}'."
                    )
                _validate_string_condition_value(field, operator, value)
    return condition


def _validate_rule_outcome(outcome: dict[str, JsonValue]) -> dict[str, JsonValue]:
    if not outcome:
        raise ValueError("Rule outcome must contain at least one key.")
    return outcome


class StrictSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class RiskWeights(StrictSchema):
    days_overdue: int = Field(default=30, ge=0, le=100)
    historical_payment_delay: int = Field(default=25, ge=0, le=100)
    broken_promises: int = Field(default=25, ge=0, le=100)
    recent_payment_behavior: int = Field(default=20, ge=0, le=100)

    @model_validator(mode="after")
    def weights_total_one_hundred(self) -> RiskWeights:
        if sum(self.model_dump().values()) != 100:
            raise ValueError("Risk weights must total 100.")
        return self


class RiskCaps(StrictSchema):
    days_overdue: int = Field(default=60, gt=0)
    historical_payment_delay: int = Field(default=45, gt=0)
    broken_promises: int = Field(default=3, gt=0)
    recent_payment_behavior: int = Field(default=30, gt=0)


class UrgencySettings(StrictSchema):
    broken_promise_multiplier: float = Field(default=2.0, gt=0, allow_inf_nan=False)
    broken_promise_window_days: int = Field(default=7, gt=0)
    escalation_crossing_multiplier: float = Field(
        default=2.0, gt=0, allow_inf_nan=False
    )
    escalation_crossing_window_days: int = Field(default=7, gt=0)
    upcoming_promise_multiplier: float = Field(default=1.5, gt=0, allow_inf_nan=False)
    upcoming_promise_window_days: int = Field(default=3, gt=0)
    no_contact_multiplier: float = Field(default=1.5, gt=0, allow_inf_nan=False)
    follow_up_interval_days: int = Field(default=7, gt=0)
    default_multiplier: float = Field(default=1.0, gt=0, allow_inf_nan=False)


class ReminderCap(StrictSchema):
    count: int = Field(gt=0)
    period_days: int = Field(gt=0)


class TenantSettingsSchema(StrictSchema):
    """Validated tenant settings with defaults explicitly stated in PRD §§11–12."""

    risk_weights: RiskWeights = Field(default_factory=RiskWeights)
    risk_caps: RiskCaps = Field(default_factory=RiskCaps)
    min_history_invoices: int = Field(default=3, gt=0)
    insufficient_history_ratio: float = Field(
        default=0.4, ge=0, le=1, allow_inf_nan=False
    )
    urgency: UrgencySettings = Field(default_factory=UrgencySettings)
    escalation_trigger_days: tuple[int, ...] = (30, 60, 90)

    # promise_grace_days defaults to 2 per PRD §19 (promises_to_pay); PRD §§11–12
    # do not specify a default for it, so the field-level definition in §19 governs.
    promise_grace_days: int = Field(default=2, ge=0)
    timezone: str = Field(default="UTC")
    grace_period_days: dict[str, int] | None = None
    reminder_cap: ReminderCap | None = None
    tone_defaults_by_tier: dict[Literal["strategic", "regular"], Tone] | None = None

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Timezone must be a valid IANA timezone name.")
        try:
            ZoneInfo(cleaned)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("Timezone must be a valid IANA timezone name.") from exc
        return cleaned

    @field_validator("escalation_trigger_days")
    @classmethod
    def validate_escalation_triggers(cls, values: tuple[int, ...]) -> tuple[int, ...]:
        if not values or any(day <= 0 for day in values):
            raise ValueError("Escalation triggers must contain positive day values.")
        if tuple(sorted(set(values))) != values:
            raise ValueError("Escalation triggers must be strictly increasing.")
        return values

    @field_validator("grace_period_days")
    @classmethod
    def validate_grace_periods(
        cls, values: dict[str, int] | None
    ) -> dict[str, int] | None:
        if values is not None and any(days < 0 for days in values.values()):
            raise ValueError("Grace periods must not be negative.")
        return values

    @field_validator("tone_defaults_by_tier")
    @classmethod
    def validate_tone_defaults(
        cls, values: dict[Literal["strategic", "regular"], Tone] | None
    ) -> dict[Literal["strategic", "regular"], Tone] | None:
        if values is not None and set(values) != {"strategic", "regular"}:
            raise ValueError("Tone defaults must define both customer tiers.")
        return values


class PolicyRuleCreate(StrictSchema):
    name: str = Field(min_length=1)
    rule_type: RuleType
    condition: dict[str, JsonValue]
    outcome: dict[str, JsonValue]
    source_document_id: UUID
    source_section: str = Field(min_length=1)

    @field_validator("name", "source_section")
    @classmethod
    def strip_non_empty_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Value must not be empty.")
        return normalized

    @field_validator("condition")
    @classmethod
    def validate_condition(cls, value: dict[str, JsonValue]) -> dict[str, JsonValue]:
        return _validate_rule_condition(value)

    @field_validator("outcome")
    @classmethod
    def validate_outcome(cls, value: dict[str, JsonValue]) -> dict[str, JsonValue]:
        return _validate_rule_outcome(value)


class PolicyRuleUpdate(StrictSchema):
    name: str | None = Field(default=None, min_length=1)
    rule_type: RuleType | None = None
    condition: dict[str, JsonValue] | None = None
    outcome: dict[str, JsonValue] | None = None
    source_document_id: UUID | None = None
    source_section: str | None = Field(default=None, min_length=1)
    active: bool | None = None

    @field_validator("name", "source_section")
    @classmethod
    def strip_non_empty_text(cls, value: str | None) -> str | None:
        if value is None:
            return value
        normalized = value.strip()
        if not normalized:
            raise ValueError("Value must not be empty.")
        return normalized

    @field_validator("condition")
    @classmethod
    def validate_condition(
        cls, value: dict[str, JsonValue] | None
    ) -> dict[str, JsonValue] | None:
        if value is None:
            return value
        return _validate_rule_condition(value)

    @field_validator("outcome")
    @classmethod
    def validate_outcome(
        cls, value: dict[str, JsonValue] | None
    ) -> dict[str, JsonValue] | None:
        if value is None:
            return value
        return _validate_rule_outcome(value)

    @model_validator(mode="after")
    def source_reference_is_updated_together(self) -> PolicyRuleUpdate:
        source_fields = {"source_document_id", "source_section"}
        supplied_source_fields = source_fields.intersection(self.model_fields_set)
        if supplied_source_fields and supplied_source_fields != source_fields:
            raise ValueError(
                "source_document_id and source_section must be updated together."
            )
        return self

    @model_validator(mode="after")
    def confirmation_controls_activation(self) -> PolicyRuleUpdate:
        if self.active is True:
            raise ValueError("Policy rules can only be activated by confirmation.")
        return self


class PolicyRuleResponse(StrictSchema):
    id: UUID
    tenant_id: UUID
    name: str
    rule_type: RuleType
    condition: dict[str, JsonValue]
    outcome: dict[str, JsonValue]
    source_document_id: UUID
    source_section: str
    confirmed_by: UUID | None
    confirmed_by_name: str | None = None
    confirmed_at: datetime | None
    active: bool


class TenantSettingsResponse(StrictSchema):
    tenant_id: UUID
    settings: TenantSettingsSchema
    updated_by: UUID | None
    updated_by_name: str | None = None
    updated_at: datetime
