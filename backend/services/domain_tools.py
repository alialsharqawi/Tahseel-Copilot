"""Tenant-scoped read-only financial tools for the agent orchestrator."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from auth.dependencies import get_accessible_customer, list_accessible_customers
from auth.permissions import Permission
from configuration.schemas import TenantSettingsSchema
from core.forecast import PromiseInput, calculate_forecast
from core.receivables import (
    InvoiceInput,
    PaymentInput,
    calculate_receivables,
)
from db.models import (
    Customer,
    CustomerNote,
    Invoice,
    Payment,
    PromiseToPay,
    TenantSettings,
)
from services.customer_memory import derive_promise_status
from services.financial_loader import (
    derive_invoice_promises_as_of,
    to_calendar_date,
)
from services.priority import calculate_collection_queue
from services.risk import calculate_customer_risk
from services.tool_registry import Tool, ToolContext, ToolRegistry

_DEFAULT_DERIVE_PROMISE_STATUS = derive_promise_status

MAX_TOOL_INPUT_ROWS = 20_000
MAX_TOOL_OUTPUT_ROWS = 100


class ToolDataLimitExceeded(ValueError):
    """The exact result exceeds the bounded input capacity of a domain tool."""


class _BoundedToolAccess:
    """Apply a per-record input ceiling to existing engine data-access calls."""

    def __init__(self, access: Any) -> None:
        self._access = access

    def __getattr__(self, name: str) -> Any:
        return getattr(self._access, name)

    def list(self, model: type[Any], *conditions: Any, **kwargs: Any) -> list[Any]:
        requested_limit = kwargs.pop("limit", None)
        effective_limit = (
            MAX_TOOL_INPUT_ROWS + 1
            if requested_limit is None or requested_limit > MAX_TOOL_INPUT_ROWS
            else requested_limit
        )
        records = self._access.list(
            model,
            *conditions,
            limit=effective_limit,
            **kwargs,
        )
        if effective_limit > MAX_TOOL_INPUT_ROWS and len(records) > MAX_TOOL_INPUT_ROWS:
            raise ToolDataLimitExceeded(
                f"Tool input exceeds the supported limit of {MAX_TOOL_INPUT_ROWS} rows."
            )
        return records


def _decimal(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


def _datetime(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _resolved_date(value: date | str) -> date:
    if isinstance(value, date):
        return value
    return date.fromisoformat(value)


def _bounded_records(
    access: Any,
    model: type[Any],
    *conditions: Any,
    order_by: Any | None = None,
    limit: int = MAX_TOOL_INPUT_ROWS,
) -> list[Any]:
    records = access.list(model, *conditions, order_by=order_by, limit=limit + 1)
    if len(records) > limit:
        raise ToolDataLimitExceeded(
            f"Tool input exceeds the supported limit of {limit} rows."
        )
    return records


def _get_tool_customer(
    context: ToolContext,
    customer_id: UUID,
    allowed_customer_id: UUID | None,
) -> Customer:
    if allowed_customer_id is not None and customer_id != allowed_customer_id:
        raise ValueError("Customer does not match the request scope.")
    return get_accessible_customer(context.access, context.user, customer_id)


class CustomerToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: UUID
    report_date: date


class WindowToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    window_days: int = Field(ge=1, le=3650)
    as_of: date


class ForecastToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    window_days: Literal[7, 30]
    as_of: date


class HistoryToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: UUID
    report_date: date


def _input_schema(model: type[BaseModel]) -> dict[str, Any]:
    return model.model_json_schema()


def _load_customer_inputs(
    access: Any,
    customer_id: UUID,
    report_date: date,
) -> tuple[list[InvoiceInput], list[PaymentInput]]:
    invoices = _bounded_records(
        access,
        Invoice,
        Invoice.customer_id == customer_id,
        order_by=Invoice.invoice_date.desc(),
    )
    invoice_by_id = {invoice.id: invoice for invoice in invoices}
    invoice_inputs = [
        InvoiceInput(
            customer_id=str(invoice.customer_id),
            invoice_number=invoice.invoice_number,
            invoice_date=invoice.invoice_date,
            due_date=invoice.due_date,
            amount=invoice.amount,
            status=invoice.status,
        )
        for invoice in invoices
        if invoice.invoice_date <= report_date
    ]

    payment_inputs: list[PaymentInput] = []
    for payment in _bounded_records(
        access,
        Payment,
        Payment.customer_id == customer_id,
        order_by=Payment.payment_date.desc(),
    ):
        if payment.payment_date > report_date:
            continue
        invoice = invoice_by_id.get(payment.invoice_id)
        if invoice is not None and invoice.invoice_date > report_date:
            payment_inputs.append(
                PaymentInput(
                    customer_id=str(payment.customer_id),
                    invoice_number=invoice.invoice_number,
                    payment_date=payment.payment_date,
                    amount=payment.amount,
                )
            )
            continue
        if invoice is None or invoice.customer_id != payment.customer_id:
            raise ValueError("Payment does not match an invoice for the customer.")
        payment_inputs.append(
            PaymentInput(
                customer_id=str(payment.customer_id),
                invoice_number=invoice.invoice_number,
                payment_date=payment.payment_date,
                amount=payment.amount,
            )
        )
    return invoice_inputs, payment_inputs


def _load_portfolio_inputs(
    access: Any,
    report_date: date,
) -> tuple[list[InvoiceInput], list[PaymentInput], list[PromiseInput]]:
    invoices = _bounded_records(access, Invoice, order_by=Invoice.invoice_date)
    invoice_by_id = {invoice.id: invoice for invoice in invoices}
    invoice_inputs = [
        InvoiceInput(
            customer_id=str(invoice.customer_id),
            invoice_number=invoice.invoice_number,
            invoice_date=invoice.invoice_date,
            due_date=invoice.due_date,
            amount=invoice.amount,
            status=invoice.status,
        )
        for invoice in invoices
        if invoice.invoice_date <= report_date
    ]

    payment_inputs: list[PaymentInput] = []
    payments_by_invoice: dict[UUID, list[Payment]] = {}
    for payment in _bounded_records(access, Payment):
        if payment.payment_date > report_date:
            continue
        invoice = invoice_by_id.get(payment.invoice_id)
        if invoice is not None and invoice.invoice_date > report_date:
            # D45: future invoices are ineligible and must not be relationship-
            # validated. The receivables engine validates the amount, then
            # ignores this payment because it has no eligible invoice.
            payment_inputs.append(
                PaymentInput(
                    customer_id=str(payment.customer_id),
                    invoice_number=invoice.invoice_number,
                    payment_date=payment.payment_date,
                    amount=payment.amount,
                )
            )
            continue
        if invoice is None or payment.customer_id != invoice.customer_id:
            raise ValueError("Payment does not match a valid tenant invoice.")
        payments_by_invoice.setdefault(invoice.id, []).append(payment)
        payment_inputs.append(
            PaymentInput(
                customer_id=str(payment.customer_id),
                invoice_number=invoice.invoice_number,
                payment_date=payment.payment_date,
                amount=payment.amount,
            )
        )

    grace_days = 2
    tz_name = "UTC"
    if hasattr(access, "get") and hasattr(access, "tenant_id"):
        tenant_settings = access.get(TenantSettings, access.tenant_id)
        if tenant_settings is not None:
            validated_settings = TenantSettingsSchema.model_validate(
                tenant_settings.settings
            )
            grace_days = validated_settings.promise_grace_days
            tz_name = validated_settings.timezone

    eligible_promises_with_inv: list[tuple[Any, Any]] = []
    promises_by_invoice: dict[UUID, list[Any]] = {}
    for promise in _bounded_records(access, PromiseToPay):
        created_at = getattr(promise, "created_at", None)
        created_date = (
            to_calendar_date(created_at, tz_name) if created_at is not None else None
        )
        if created_date is not None and created_date > report_date:
            continue
        invoice = invoice_by_id.get(promise.invoice_id)
        if invoice is not None and invoice.invoice_date > report_date:
            # Promises linked to an ineligible future invoice are omitted
            # before relationship validation under the report-date cutoff.
            continue
        if invoice is None or promise.customer_id != invoice.customer_id:
            raise ValueError("Promise does not match a valid tenant invoice.")
        eligible_promises_with_inv.append((promise, invoice))
        promises_by_invoice.setdefault(invoice.id, []).append(promise)

    derived_by_promise_obj: dict[int, tuple[str, date | None]] = {}
    for inv_id, inv_promises in promises_by_invoice.items():
        invoice = invoice_by_id[inv_id]
        derived_by_promise_obj.update(
            derive_invoice_promises_as_of(
                promises=inv_promises,
                payments=payments_by_invoice.get(inv_id, ()),
                grace_days=grace_days,
                reference_date=report_date,
                invoice_date=invoice.invoice_date,
                tz_name=tz_name,
            )
        )

    promise_inputs: list[PromiseInput] = []
    for promise, invoice in eligible_promises_with_inv:
        derived_status, resolved_date = derived_by_promise_obj[id(promise)]
        promise_inputs.append(
            PromiseInput(
                customer_id=str(promise.customer_id),
                invoice_number=invoice.invoice_number,
                promised_amount=promise.promised_amount,
                promise_date=promise.promise_date,
                status=derived_status,
                resolved_at=resolved_date,
            )
        )
    return invoice_inputs, payment_inputs, promise_inputs


def _calculate_opening_ar_from_inputs(
    invoice_inputs: Sequence[InvoiceInput],
    payment_inputs: Sequence[PaymentInput],
    period_start: date,
) -> Decimal:
    """Calculate exact opening AR as of period_start - 1 day from loaded inputs."""
    if period_start <= date.min:
        return Decimal("0")
    opening_date = period_start - timedelta(days=1)
    paid_by_key: dict[tuple[str, str], Decimal] = {}
    for payment in payment_inputs:
        if payment.payment_date <= opening_date:
            key = (payment.customer_id, payment.invoice_number)
            paid_by_key[key] = paid_by_key.get(key, Decimal("0")) + payment.amount
    opening_ar = Decimal("0")
    for invoice in invoice_inputs:
        if invoice.invoice_date > opening_date:
            continue
        key = (invoice.customer_id, invoice.invoice_number)
        paid = paid_by_key.get(key, Decimal("0"))
        opening_ar += max(invoice.amount - paid, Decimal("0"))
    return opening_ar


RECEIVABLES_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": [
        "customer_id",
        "report_date",
        "total_outstanding",
        "overdue_amount",
        "overdue_ratio",
        "disputed_outstanding",
        "adbt",
        "aging",
        "invoices",
        "invoice_details_truncated",
    ],
    "properties": {
        "customer_id": {"type": "string", "format": "uuid"},
        "report_date": {"type": "string", "format": "date"},
        "total_outstanding": {"type": "string", "unit": "EGP"},
        "overdue_amount": {"type": "string", "unit": "EGP"},
        "overdue_ratio": {"type": ["string", "null"]},
        "disputed_outstanding": {"type": "string", "unit": "EGP"},
        "adbt": {"type": ["string", "null"], "unit": "days"},
        "aging": {
            "type": "object",
            "required": ["bucket_definitions", "buckets"],
            "properties": {
                "bucket_definitions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["lower_day", "upper_day"],
                        "properties": {
                            "lower_day": {"type": "integer", "unit": "days"},
                            "upper_day": {"type": ["integer", "null"], "unit": "days"},
                        },
                        "additionalProperties": False,
                    },
                },
                "buckets": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": [
                            "key",
                            "lower_day",
                            "upper_day",
                            "total",
                            "disputed",
                        ],
                        "properties": {
                            "key": {"type": "string"},
                            "lower_day": {"type": ["integer", "null"], "unit": "days"},
                            "upper_day": {"type": ["integer", "null"], "unit": "days"},
                            "total": {"type": "string", "unit": "EGP"},
                            "disputed": {"type": "string", "unit": "EGP"},
                        },
                        "additionalProperties": False,
                    },
                },
            },
            "additionalProperties": False,
        },
        "invoices": {
            "type": "array",
            "items": {
                "type": "object",
                "required": [
                    "customer_id",
                    "invoice_number",
                    "balance",
                    "credit_balance",
                    "disputed",
                    "days_overdue",
                    "final_settlement_date",
                ],
                "properties": {
                    "customer_id": {"type": "string", "format": "uuid"},
                    "invoice_number": {"type": "string", "format": "identifier"},
                    "balance": {"type": "string", "unit": "EGP"},
                    "credit_balance": {"type": "string", "unit": "EGP"},
                    "disputed": {"type": "boolean"},
                    "days_overdue": {"type": ["integer", "null"], "unit": "days"},
                    "final_settlement_date": {
                        "type": ["string", "null"],
                        "format": "date",
                    },
                },
                "additionalProperties": False,
            },
        },
        "invoice_details_truncated": {"type": "boolean"},
    },
    "additionalProperties": False,
}


def register_domain_tools(
    registry: ToolRegistry,
    *,
    allowed_customer_id: UUID | None = None,
) -> None:
    """Register all six production financial/history tools."""

    async def get_receivables(
        arguments: dict[str, Any],
        context: ToolContext,
    ) -> dict[str, Any]:
        customer_id = UUID(arguments["customer_id"])
        _get_tool_customer(context, customer_id, allowed_customer_id)
        report_date = _resolved_date(arguments["report_date"])
        invoice_inputs, payment_inputs = _load_customer_inputs(
            context.access, customer_id, report_date
        )
        period_start = min(
            (invoice.invoice_date for invoice in invoice_inputs),
            default=report_date,
        )
        result = calculate_receivables(
            invoices=invoice_inputs,
            payments=payment_inputs,
            report_date=report_date,
            period_start=period_start,
            period_end=report_date,
            opening_ar=None,
        )
        bucket_rows = [
            {
                "key": "Current",
                "lower_day": None,
                "upper_day": None,
                "total": _decimal(result.aging.buckets["Current"]),
                "disputed": _decimal(result.aging.disputed_subtotal["Current"]),
            }
        ]
        labels = tuple(result.aging.buckets)[1:]
        for (lower, upper), label in zip(
            result.aging.bucket_definitions,
            labels,
            strict=True,
        ):
            bucket_rows.append(
                {
                    "key": label,
                    "lower_day": lower,
                    "upper_day": upper,
                    "total": _decimal(result.aging.buckets[label]),
                    "disputed": _decimal(result.aging.disputed_subtotal[label]),
                }
            )
        return {
            "customer_id": str(customer_id),
            "report_date": report_date.isoformat(),
            "total_outstanding": _decimal(result.total_outstanding),
            "overdue_amount": _decimal(result.overdue_amount),
            "overdue_ratio": _decimal(result.overdue_ratio),
            "disputed_outstanding": _decimal(result.disputed_outstanding),
            "adbt": _decimal(result.adbt),
            "aging": {
                "bucket_definitions": [
                    {"lower_day": lower, "upper_day": upper}
                    for lower, upper in result.aging.bucket_definitions
                ],
                "buckets": bucket_rows,
            },
            "invoices": [
                {
                    "customer_id": str(invoice.customer_id),
                    "invoice_number": invoice.invoice_number,
                    "balance": _decimal(invoice.balance),
                    "credit_balance": _decimal(invoice.credit_balance),
                    "disputed": invoice.disputed,
                    "days_overdue": invoice.days_overdue,
                    "final_settlement_date": (
                        invoice.final_settlement_date.isoformat()
                        if invoice.final_settlement_date is not None
                        else None
                    ),
                }
                for invoice in result.invoice_results[:MAX_TOOL_OUTPUT_ROWS]
            ],
            "invoice_details_truncated": (
                len(result.invoice_results) > MAX_TOOL_OUTPUT_ROWS
            ),
        }

    registry.register(
        Tool(
            name="get_receivables",
            description="Get tenant-scoped customer receivables and D43 aging values.",
            input_schema=_input_schema(CustomerToolInput),
            output_schema=RECEIVABLES_OUTPUT_SCHEMA,
            handler=get_receivables,
        )
    )

    async def calculate_risk(
        arguments: dict[str, Any],
        context: ToolContext,
    ) -> dict[str, Any]:
        customer_id = UUID(arguments["customer_id"])
        _get_tool_customer(context, customer_id, allowed_customer_id)
        report_date = _resolved_date(arguments["report_date"])
        result = calculate_customer_risk(
            _BoundedToolAccess(context.access), customer_id, report_date
        )
        return {
            "customer_id": str(customer_id),
            "report_date": report_date.isoformat(),
            "score": result.score,
            "level": result.level,
            "factors": [
                {
                    "factor": factor.factor,
                    "points": factor.points,
                    "detail": factor.detail,
                }
                for factor in result.factors
            ],
        }

    registry.register(
        Tool(
            name="calculate_risk",
            description="Calculate the existing explainable tenant-scoped customer risk score.",
            input_schema=_input_schema(CustomerToolInput),
            output_schema={
                "type": "object",
                "required": ["customer_id", "report_date", "score", "level", "factors"],
                "properties": {
                    "customer_id": {"type": "string", "format": "uuid"},
                    "report_date": {"type": "string", "format": "date"},
                    "score": {"type": "integer", "minimum": 0, "maximum": 100},
                    "level": {"type": "string"},
                    "factors": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["factor", "points", "detail"],
                            "properties": {
                                "factor": {"type": "string"},
                                "points": {"type": "integer"},
                                "detail": {"type": "string"},
                            },
                            "additionalProperties": False,
                        },
                    },
                },
                "additionalProperties": False,
            },
            handler=calculate_risk,
        )
    )

    async def calculate_priority(
        arguments: dict[str, Any],
        context: ToolContext,
    ) -> dict[str, Any]:
        customer_id = UUID(arguments["customer_id"])
        _get_tool_customer(context, customer_id, allowed_customer_id)
        report_date = _resolved_date(arguments["report_date"])
        bounded_access = _BoundedToolAccess(context.access)
        customers = list_accessible_customers(bounded_access, context.user)
        items = calculate_collection_queue(bounded_access, customers, report_date)
        item = next(
            (candidate for candidate in items if candidate.customer_id == customer_id),
            None,
        )
        if item is None:
            return {
                "customer_id": str(customer_id),
                "report_date": report_date.isoformat(),
                "available": False,
                "item": None,
            }
        return {
            "customer_id": str(customer_id),
            "report_date": report_date.isoformat(),
            "available": True,
            "item": {
                "customer_name": item.customer_name,
                "tier": item.tier,
                "risk_score": item.risk_score,
                "risk_level": item.risk_level,
                "overdue_exposure": _decimal(item.overdue_exposure),
                "max_days_overdue": item.max_days_overdue,
                "urgency_multiplier": _decimal(item.urgency_multiplier),
                "urgency_reasons": list(item.urgency_reasons),
                "priority": item.priority,
                "raw_priority": _decimal(item.raw_priority),
                "suggested_action": item.suggested_action,
                "requires_manager_review": item.requires_manager_review,
            },
        }

    registry.register(
        Tool(
            name="calculate_priority",
            description="Get the existing tenant-scoped priority and suggested action for a customer.",
            input_schema=_input_schema(CustomerToolInput),
            output_schema={
                "type": "object",
                "required": ["customer_id", "report_date", "available", "item"],
                "properties": {
                    "customer_id": {"type": "string", "format": "uuid"},
                    "report_date": {"type": "string", "format": "date"},
                    "available": {"type": "boolean"},
                    "item": {
                        "type": ["object", "null"],
                        "required": [
                            "customer_name",
                            "tier",
                            "risk_score",
                            "risk_level",
                            "overdue_exposure",
                            "max_days_overdue",
                            "urgency_multiplier",
                            "urgency_reasons",
                            "priority",
                            "raw_priority",
                            "suggested_action",
                            "requires_manager_review",
                        ],
                        "properties": {
                            "customer_name": {"type": "string"},
                            "tier": {"type": "string"},
                            "risk_score": {"type": "integer"},
                            "risk_level": {"type": "string"},
                            "overdue_exposure": {"type": "string", "unit": "EGP"},
                            "max_days_overdue": {"type": "integer", "unit": "days"},
                            "urgency_multiplier": {"type": "string"},
                            "urgency_reasons": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                            "priority": {"type": "integer"},
                            "raw_priority": {"type": "string"},
                            "suggested_action": {"type": "string"},
                            "requires_manager_review": {"type": "boolean"},
                        },
                        "additionalProperties": False,
                    },
                },
                "additionalProperties": False,
            },
            handler=calculate_priority,
        )
    )

    async def get_customer_history(
        arguments: dict[str, Any],
        context: ToolContext,
    ) -> dict[str, Any]:
        customer_id = UUID(arguments["customer_id"])
        customer = _get_tool_customer(context, customer_id, allowed_customer_id)
        report_date = _resolved_date(arguments["report_date"])

        invoices = _bounded_records(
            context.access,
            Invoice,
            Invoice.customer_id == customer_id,
            Invoice.invoice_date <= report_date,
            order_by=Invoice.invoice_date.desc(),
        )
        invoice_by_id = {invoice.id: invoice for invoice in invoices}
        payments = _bounded_records(
            context.access,
            Payment,
            Payment.customer_id == customer_id,
            Payment.payment_date <= report_date,
            order_by=Payment.payment_date.desc(),
        )
        notes = context.access.list(
            CustomerNote,
            CustomerNote.customer_id == customer_id,
            CustomerNote.created_at
            < datetime.combine(
                report_date + timedelta(days=1), time.min, tzinfo=timezone.utc
            ),
            order_by=CustomerNote.created_at.desc(),
            limit=MAX_TOOL_OUTPUT_ROWS + 1,
        )
        promises = context.access.list(
            PromiseToPay,
            PromiseToPay.customer_id == customer_id,
            PromiseToPay.created_at
            < datetime.combine(
                report_date + timedelta(days=1), time.min, tzinfo=timezone.utc
            ),
            order_by=PromiseToPay.promise_date.desc(),
            limit=MAX_TOOL_OUTPUT_ROWS + 1,
        )
        notes_truncated = len(notes) > MAX_TOOL_OUTPUT_ROWS
        promises_truncated = len(promises) > MAX_TOOL_OUTPUT_ROWS
        notes = notes[:MAX_TOOL_OUTPUT_ROWS]
        promises = promises[:MAX_TOOL_OUTPUT_ROWS]

        grace_days = 2
        tz_name = "UTC"
        tenant_settings = context.access.get(TenantSettings, context.access.tenant_id)
        if tenant_settings is not None:
            settings = TenantSettingsSchema.model_validate(tenant_settings.settings)
            grace_days = settings.promise_grace_days
            tz_name = settings.timezone

        invoice_inputs, payment_inputs = _load_customer_inputs(
            context.access, customer_id, report_date
        )
        period_start = min(
            (invoice.invoice_date for invoice in invoice_inputs),
            default=report_date,
        )
        receivables = calculate_receivables(
            invoices=invoice_inputs,
            payments=payment_inputs,
            report_date=report_date,
            period_start=period_start,
            period_end=report_date,
            opening_ar=None,
        )
        result_by_number = {
            item.invoice_number: item for item in receivables.invoice_results
        }

        eligible_history_promises: list[tuple[Any, Any]] = []
        history_promises_by_invoice: dict[UUID, list[Any]] = {}
        history_invoices_by_id: dict[UUID, Any] = {}
        for promise in promises:
            created_at = getattr(promise, "created_at", None)
            created_date = (
                to_calendar_date(created_at, tz_name)
                if created_at is not None
                else None
            )
            if created_date is not None and created_date > report_date:
                continue
            invoice = invoice_by_id.get(promise.invoice_id)
            if invoice is None:
                invoice = context.access.get(Invoice, promise.invoice_id)
            if invoice is not None and invoice.invoice_date > report_date:
                continue
            if invoice is None or invoice.customer_id != promise.customer_id:
                raise ValueError("Promise does not match an invoice for the customer.")
            eligible_history_promises.append((promise, invoice))
            history_promises_by_invoice.setdefault(invoice.id, []).append(promise)
            history_invoices_by_id[invoice.id] = invoice

        promise_rows: list[dict[str, Any]] = []
        if derive_promise_status is _DEFAULT_DERIVE_PROMISE_STATUS:
            history_derived: dict[int, tuple[str, date | None]] = {}
            for inv_id, inv_promises in history_promises_by_invoice.items():
                invoice = history_invoices_by_id[inv_id]
                invoice_payments = [
                    payment
                    for payment in payments
                    if payment.invoice_id == inv_id
                    and payment.payment_date <= report_date
                ]
                history_derived.update(
                    derive_invoice_promises_as_of(
                        promises=inv_promises,
                        payments=invoice_payments,
                        grace_days=grace_days,
                        reference_date=report_date,
                        invoice_date=invoice.invoice_date,
                        tz_name=tz_name,
                    )
                )
            for promise, invoice in eligible_history_promises:
                status, resolved_date = history_derived[id(promise)]
                resolved_at = (
                    datetime.combine(
                        resolved_date, datetime.min.time(), tzinfo=timezone.utc
                    )
                    if resolved_date is not None
                    else None
                )
                promise_rows.append(
                    {
                        "id": str(promise.id),
                        "invoice_id": str(promise.invoice_id),
                        "invoice_number": invoice.invoice_number,
                        "promised_amount": _decimal(promise.promised_amount),
                        "promise_date": promise.promise_date.isoformat(),
                        "status": status,
                        "source": promise.source,
                        "recorded_by": str(promise.recorded_by),
                        "resolved_at": _datetime(resolved_at),
                    }
                )
        else:
            for promise, invoice in eligible_history_promises:
                created_at = getattr(promise, "created_at", None)
                created_date = (
                    to_calendar_date(created_at, tz_name)
                    if created_at is not None
                    else None
                )
                invoice_payments = [
                    payment
                    for payment in payments
                    if payment.invoice_id == invoice.id
                    and payment.payment_date <= report_date
                ]
                status, resolved_at = derive_promise_status(
                    promised_amount=promise.promised_amount,
                    promise_date=promise.promise_date,
                    payments=invoice_payments,
                    grace_days=grace_days,
                    reference_date=report_date,
                    promise_created_date=created_date,
                    invoice_date=invoice.invoice_date,
                )
                promise_rows.append(
                    {
                        "id": str(promise.id),
                        "invoice_id": str(promise.invoice_id),
                        "invoice_number": invoice.invoice_number,
                        "promised_amount": _decimal(promise.promised_amount),
                        "promise_date": promise.promise_date.isoformat(),
                        "status": status,
                        "source": promise.source,
                        "recorded_by": str(promise.recorded_by),
                        "resolved_at": _datetime(resolved_at),
                    }
                )

        eligible_payments = [
            payment for payment in payments if payment.invoice_id in invoice_by_id
        ]
        return {
            "customer_id": str(customer_id),
            "report_date": report_date.isoformat(),
            "customer_tier": customer.tier,
            "sales_rep": customer.sales_rep,
            "sales_rep_note": next(
                (note.text for note in notes if note.note_type == "sales_rep"),
                None,
            ),
            "dispute_status": {
                "has_disputed_invoices": any(
                    invoice.status == "disputed" for invoice in invoices
                ),
                "invoice_numbers": [
                    invoice.invoice_number
                    for invoice in invoices
                    if invoice.status == "disputed"
                ][:MAX_TOOL_OUTPUT_ROWS],
            },
            "invoices": [
                {
                    "id": str(invoice.id),
                    "invoice_number": invoice.invoice_number,
                    "invoice_date": invoice.invoice_date.isoformat(),
                    "due_date": invoice.due_date.isoformat(),
                    "amount": _decimal(invoice.amount),
                    "status": invoice.status,
                    "balance": _decimal(
                        result_by_number[invoice.invoice_number].balance
                    ),
                    "days_overdue": result_by_number[
                        invoice.invoice_number
                    ].days_overdue,
                }
                for invoice in invoices[:MAX_TOOL_OUTPUT_ROWS]
            ],
            "overdue_history": [
                {
                    "invoice_number": invoice.invoice_number,
                    "due_date": invoice.due_date.isoformat(),
                    "days_overdue": result_by_number[
                        invoice.invoice_number
                    ].days_overdue,
                    "balance": _decimal(
                        result_by_number[invoice.invoice_number].balance
                    ),
                    "report_date": report_date.isoformat(),
                }
                for invoice in invoices
                if result_by_number[invoice.invoice_number].days_overdue is not None
            ][:MAX_TOOL_OUTPUT_ROWS],
            "payments": [
                {
                    "id": str(payment.id),
                    "invoice_id": str(payment.invoice_id),
                    "amount": _decimal(payment.amount),
                    "payment_date": payment.payment_date.isoformat(),
                    "method": payment.method,
                }
                for payment in eligible_payments[:MAX_TOOL_OUTPUT_ROWS]
            ],
            "promises": promise_rows,
            "broken_promises": [
                promise for promise in promise_rows if promise["status"] == "broken"
            ],
            "notes": [
                {
                    "id": str(note.id),
                    "note_type": note.note_type,
                    "text": note.text,
                    "author_id": str(note.author_id),
                    "source": note.source,
                    "created_at": note.created_at.isoformat(),
                }
                for note in notes
            ],
            "truncated": {
                "invoices": len(invoices) > MAX_TOOL_OUTPUT_ROWS,
                "payments": len(eligible_payments) > MAX_TOOL_OUTPUT_ROWS,
                "promises": promises_truncated,
                "notes": notes_truncated,
                "overdue_history": len(
                    [
                        item
                        for item in receivables.invoice_results
                        if item.days_overdue is not None
                    ]
                )
                > MAX_TOOL_OUTPUT_ROWS,
                "disputed_invoice_numbers": len(
                    [invoice for invoice in invoices if invoice.status == "disputed"]
                )
                > MAX_TOOL_OUTPUT_ROWS,
            },
        }

    registry.register(
        Tool(
            name="get_customer_history",
            description="Get read-only tenant-scoped invoices, payments, promises, and human-authored customer notes.",
            input_schema=_input_schema(HistoryToolInput),
            output_schema={
                "type": "object",
                "required": [
                    "customer_id",
                    "report_date",
                    "invoices",
                    "overdue_history",
                    "payments",
                    "promises",
                    "broken_promises",
                    "notes",
                    "customer_tier",
                    "sales_rep",
                    "sales_rep_note",
                    "dispute_status",
                    "truncated",
                ],
                "properties": {
                    "customer_id": {"type": "string", "format": "uuid"},
                    "report_date": {"type": "string", "format": "date"},
                    "invoices": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": [
                                "id",
                                "invoice_number",
                                "invoice_date",
                                "due_date",
                                "amount",
                                "status",
                                "balance",
                                "days_overdue",
                            ],
                            "properties": {
                                "id": {"type": "string", "format": "uuid"},
                                "invoice_number": {
                                    "type": "string",
                                    "format": "identifier",
                                },
                                "invoice_date": {"type": "string", "format": "date"},
                                "due_date": {"type": "string", "format": "date"},
                                "amount": {"type": "string", "unit": "EGP"},
                                "status": {"type": "string"},
                                "balance": {"type": "string", "unit": "EGP"},
                                "days_overdue": {
                                    "type": ["integer", "null"],
                                    "unit": "days",
                                },
                            },
                            "additionalProperties": False,
                        },
                    },
                    "overdue_history": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": [
                                "invoice_number",
                                "due_date",
                                "days_overdue",
                                "balance",
                                "report_date",
                            ],
                            "properties": {
                                "invoice_number": {
                                    "type": "string",
                                    "format": "identifier",
                                },
                                "due_date": {"type": "string", "format": "date"},
                                "days_overdue": {"type": "integer", "unit": "days"},
                                "balance": {"type": "string", "unit": "EGP"},
                                "report_date": {"type": "string", "format": "date"},
                            },
                            "additionalProperties": False,
                        },
                    },
                    "payments": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": [
                                "id",
                                "invoice_id",
                                "amount",
                                "payment_date",
                                "method",
                            ],
                            "properties": {
                                "id": {"type": "string", "format": "uuid"},
                                "invoice_id": {"type": "string", "format": "uuid"},
                                "amount": {"type": "string", "unit": "EGP"},
                                "payment_date": {"type": "string", "format": "date"},
                                "method": {"type": "string"},
                            },
                            "additionalProperties": False,
                        },
                    },
                    "promises": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": [
                                "id",
                                "invoice_id",
                                "invoice_number",
                                "promised_amount",
                                "promise_date",
                                "status",
                                "source",
                                "recorded_by",
                                "resolved_at",
                            ],
                            "properties": {
                                "id": {"type": "string", "format": "uuid"},
                                "invoice_id": {"type": "string", "format": "uuid"},
                                "invoice_number": {
                                    "type": "string",
                                    "format": "identifier",
                                },
                                "promised_amount": {"type": "string", "unit": "EGP"},
                                "promise_date": {"type": "string", "format": "date"},
                                "status": {"type": "string"},
                                "source": {"type": ["string", "null"]},
                                "recorded_by": {"type": "string", "format": "uuid"},
                                "resolved_at": {
                                    "type": ["string", "null"],
                                    "format": "date-time",
                                },
                            },
                            "additionalProperties": False,
                        },
                    },
                    "broken_promises": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": [
                                "id",
                                "invoice_id",
                                "invoice_number",
                                "promised_amount",
                                "promise_date",
                                "status",
                                "source",
                                "recorded_by",
                                "resolved_at",
                            ],
                            "properties": {
                                "id": {"type": "string", "format": "uuid"},
                                "invoice_id": {"type": "string", "format": "uuid"},
                                "invoice_number": {
                                    "type": "string",
                                    "format": "identifier",
                                },
                                "promised_amount": {"type": "string", "unit": "EGP"},
                                "promise_date": {"type": "string", "format": "date"},
                                "status": {"type": "string", "enum": ["broken"]},
                                "source": {"type": ["string", "null"]},
                                "recorded_by": {"type": "string", "format": "uuid"},
                                "resolved_at": {
                                    "type": ["string", "null"],
                                    "format": "date-time",
                                },
                            },
                            "additionalProperties": False,
                        },
                    },
                    "notes": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": [
                                "id",
                                "note_type",
                                "text",
                                "author_id",
                                "source",
                                "created_at",
                            ],
                            "properties": {
                                "id": {"type": "string", "format": "uuid"},
                                "note_type": {"type": "string"},
                                "text": {"type": "string"},
                                "author_id": {"type": "string", "format": "uuid"},
                                "source": {"type": ["string", "null"]},
                                "created_at": {"type": "string", "format": "date-time"},
                            },
                            "additionalProperties": False,
                        },
                    },
                    "customer_tier": {"type": "string"},
                    "sales_rep": {"type": ["string", "null"]},
                    "sales_rep_note": {"type": ["string", "null"]},
                    "dispute_status": {
                        "type": "object",
                        "required": ["has_disputed_invoices", "invoice_numbers"],
                        "properties": {
                            "has_disputed_invoices": {"type": "boolean"},
                            "invoice_numbers": {
                                "type": "array",
                                "items": {"type": "string", "format": "identifier"},
                            },
                        },
                        "additionalProperties": False,
                    },
                    "truncated": {
                        "type": "object",
                        "required": [
                            "invoices",
                            "payments",
                            "promises",
                            "notes",
                            "overdue_history",
                            "disputed_invoice_numbers",
                        ],
                        "properties": {
                            "invoices": {"type": "boolean"},
                            "payments": {"type": "boolean"},
                            "promises": {"type": "boolean"},
                            "notes": {"type": "boolean"},
                            "overdue_history": {"type": "boolean"},
                            "disputed_invoice_numbers": {"type": "boolean"},
                        },
                        "additionalProperties": False,
                    },
                },
                "additionalProperties": False,
            },
            handler=get_customer_history,
        )
    )

    async def get_portfolio_kpis(
        arguments: dict[str, Any],
        context: ToolContext,
    ) -> dict[str, Any]:
        report_date = _resolved_date(arguments["as_of"])
        window_days = int(arguments["window_days"])
        period_start = report_date - timedelta(days=window_days - 1)
        invoice_inputs, payment_inputs, _ = _load_portfolio_inputs(
            context.access, report_date
        )
        opening_ar = _calculate_opening_ar_from_inputs(
            invoice_inputs, payment_inputs, period_start
        )
        result = calculate_receivables(
            invoices=invoice_inputs,
            payments=payment_inputs,
            report_date=report_date,
            period_start=period_start,
            period_end=report_date,
            opening_ar=opening_ar,
        )
        return {
            "report_date": report_date.isoformat(),
            "period_start": period_start.isoformat(),
            "period_end": report_date.isoformat(),
            "window_days": window_days,
            "total_receivables": _decimal(result.total_outstanding),
            "overdue_receivables": _decimal(result.overdue_amount),
            "overdue_ratio": _decimal(result.overdue_ratio),
            "disputed_outstanding": _decimal(result.disputed_outstanding),
            "adbt": _decimal(result.adbt),
            "dso": {
                "value": _decimal(result.dso.dso),
                "opening_ar_assumed": result.dso.opening_ar_assumed,
                "null_reason": (
                    "zero_credit_sales"
                    if result.dso.credit_sales == Decimal("0")
                    else None
                ),
                "credit_sales": _decimal(result.dso.credit_sales),
                "average_ar": _decimal(result.dso.average_ar),
                "days_in_period": result.dso.days_in_period,
            },
            "aging": {
                "report_date": report_date.isoformat(),
                "bucket_definitions": [
                    {"lower_day": lower, "upper_day": upper}
                    for lower, upper in result.aging.bucket_definitions
                ],
                "buckets": [
                    {
                        "key": "Current",
                        "lower_day": None,
                        "upper_day": None,
                        "total": _decimal(result.aging.buckets["Current"]),
                        "disputed": _decimal(result.aging.disputed_subtotal["Current"]),
                    },
                    *[
                        {
                            "key": label,
                            "lower_day": lower,
                            "upper_day": upper,
                            "total": _decimal(result.aging.buckets[label]),
                            "disputed": _decimal(result.aging.disputed_subtotal[label]),
                        }
                        for (lower, upper), label in zip(
                            result.aging.bucket_definitions,
                            tuple(result.aging.buckets)[1:],
                            strict=True,
                        )
                    ],
                ],
            },
        }

    registry.register(
        Tool(
            name="get_portfolio_kpis",
            description="Get existing tenant-scoped portfolio receivables, D43 aging, ADBT, and DSO KPIs.",
            input_schema=_input_schema(WindowToolInput),
            output_schema={
                "type": "object",
                "required": [
                    "report_date",
                    "period_start",
                    "period_end",
                    "window_days",
                    "total_receivables",
                    "overdue_receivables",
                    "overdue_ratio",
                    "disputed_outstanding",
                    "adbt",
                    "dso",
                    "aging",
                ],
                "properties": {
                    "report_date": {"type": "string", "format": "date"},
                    "period_start": {"type": "string", "format": "date"},
                    "period_end": {"type": "string", "format": "date"},
                    "window_days": {"type": "integer", "unit": "days"},
                    "total_receivables": {"type": "string", "unit": "EGP"},
                    "overdue_receivables": {"type": "string", "unit": "EGP"},
                    "overdue_ratio": {"type": ["string", "null"]},
                    "disputed_outstanding": {"type": "string", "unit": "EGP"},
                    "adbt": {"type": ["string", "null"], "unit": "days"},
                    "dso": {
                        "type": "object",
                        "required": [
                            "value",
                            "opening_ar_assumed",
                            "null_reason",
                            "credit_sales",
                            "average_ar",
                            "days_in_period",
                        ],
                        "properties": {
                            "value": {"type": ["string", "null"], "unit": "days"},
                            "opening_ar_assumed": {"type": "boolean"},
                            "null_reason": {"type": ["string", "null"]},
                            "credit_sales": {"type": "string", "unit": "EGP"},
                            "average_ar": {"type": "string", "unit": "EGP"},
                            "days_in_period": {"type": "integer", "unit": "days"},
                        },
                        "additionalProperties": False,
                    },
                    "aging": {
                        "type": "object",
                        "required": ["report_date", "bucket_definitions", "buckets"],
                        "properties": {
                            "report_date": {"type": "string", "format": "date"},
                            "bucket_definitions": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "required": ["lower_day", "upper_day"],
                                    "properties": {
                                        "lower_day": {
                                            "type": "integer",
                                            "unit": "days",
                                        },
                                        "upper_day": {
                                            "type": ["integer", "null"],
                                            "unit": "days",
                                        },
                                    },
                                    "additionalProperties": False,
                                },
                            },
                            "buckets": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "required": [
                                        "key",
                                        "lower_day",
                                        "upper_day",
                                        "total",
                                        "disputed",
                                    ],
                                    "properties": {
                                        "key": {"type": "string"},
                                        "lower_day": {
                                            "type": ["integer", "null"],
                                            "unit": "days",
                                        },
                                        "upper_day": {
                                            "type": ["integer", "null"],
                                            "unit": "days",
                                        },
                                        "total": {"type": "string", "unit": "EGP"},
                                        "disputed": {"type": "string", "unit": "EGP"},
                                    },
                                    "additionalProperties": False,
                                },
                            },
                        },
                        "additionalProperties": False,
                    },
                },
                "additionalProperties": False,
            },
            handler=get_portfolio_kpis,
            permission=Permission.VIEW_EXECUTIVE_DASHBOARD,
        )
    )

    async def forecast_cash(
        arguments: dict[str, Any],
        context: ToolContext,
    ) -> dict[str, Any]:
        report_date = _resolved_date(arguments["as_of"])
        window_days = int(arguments["window_days"])
        invoice_inputs, payment_inputs, promise_inputs = _load_portfolio_inputs(
            context.access, report_date
        )
        result = calculate_forecast(
            invoices=invoice_inputs,
            payments=payment_inputs,
            promises=promise_inputs,
            as_of=report_date,
            window_days=window_days,
        )
        return {
            "as_of": result.as_of.isoformat(),
            "window_days": result.window_days,
            "window_start": result.window_start.isoformat(),
            "window_end": result.window_end.isoformat(),
            "availability": result.availability,
            "low": _decimal(result.low),
            "expected": _decimal(result.expected),
            "high": _decimal(result.high),
            "confidence": result.confidence,
            "excluded_disputed_amount": _decimal(result.excluded_disputed_amount),
            "unforecasted_amount": _decimal(result.unforecasted_amount),
            "unavailable_reason": result.unavailable_reason,
            "forecasted_invoice_keys": [
                [customer_id, invoice_number]
                for customer_id, invoice_number in result.forecasted_invoice_keys[
                    :MAX_TOOL_OUTPUT_ROWS
                ]
            ],
            "forecasted_invoice_keys_truncated": (
                len(result.forecasted_invoice_keys) > MAX_TOOL_OUTPUT_ROWS
            ),
        }

    registry.register(
        Tool(
            name="forecast_cash",
            description="Get the existing D46 tenant-scoped 7/30-day expected-cash forecast.",
            input_schema=_input_schema(ForecastToolInput),
            output_schema={
                "type": "object",
                "required": [
                    "as_of",
                    "window_days",
                    "window_start",
                    "window_end",
                    "availability",
                    "low",
                    "expected",
                    "high",
                    "confidence",
                    "excluded_disputed_amount",
                    "unforecasted_amount",
                    "unavailable_reason",
                    "forecasted_invoice_keys",
                    "forecasted_invoice_keys_truncated",
                ],
                "properties": {
                    "as_of": {"type": "string", "format": "date"},
                    "window_days": {"type": "integer", "unit": "days"},
                    "window_start": {"type": "string", "format": "date"},
                    "window_end": {"type": "string", "format": "date"},
                    "availability": {"type": "string"},
                    "low": {"type": ["string", "null"], "unit": "EGP"},
                    "expected": {"type": ["string", "null"], "unit": "EGP"},
                    "high": {"type": ["string", "null"], "unit": "EGP"},
                    "confidence": {"type": ["string", "null"]},
                    "excluded_disputed_amount": {"type": "string", "unit": "EGP"},
                    "unforecasted_amount": {"type": "string", "unit": "EGP"},
                    "unavailable_reason": {"type": ["string", "null"]},
                    "forecasted_invoice_keys": {
                        "type": "array",
                        "items": {
                            "type": "array",
                            "items": {"type": "string", "format": "identifier"},
                            "minItems": 2,
                            "maxItems": 2,
                        },
                    },
                    "forecasted_invoice_keys_truncated": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            handler=forecast_cash,
            permission=Permission.VIEW_EXECUTIVE_DASHBOARD,
        )
    )


# Compatibility entry points for callers that prefer explicit task terminology.
register_agent_tools = register_domain_tools
register_production_tools = register_domain_tools
