"""Tenant-scoped read-only financial tools for the agent orchestrator."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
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
    CustomerNote,
    Invoice,
    Payment,
    PromiseToPay,
    TenantSettings,
)
from services.customer_memory import derive_promise_status
from services.priority import calculate_collection_queue
from services.risk import calculate_customer_risk
from services.tool_registry import Tool, ToolContext, ToolRegistry


def _decimal(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


def _datetime(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _utc_today() -> date:
    return datetime.now(timezone.utc).date()


def _resolved_date(value: date | str | None) -> date:
    if value is None:
        return _utc_today()
    if isinstance(value, date):
        return value
    return date.fromisoformat(value)


class CustomerToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: UUID
    report_date: date | None = None


class WindowToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    window_days: int = Field(ge=1, le=3650)
    as_of: date | None = None


class ForecastToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    window_days: Literal[7, 30]
    as_of: date | None = None


class HistoryToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: UUID
    report_date: date | None = None


def _input_schema(model: type[BaseModel]) -> dict[str, Any]:
    return model.model_json_schema()


def _load_customer_inputs(
    access: Any,
    customer_id: UUID,
    report_date: date,
) -> tuple[list[InvoiceInput], list[PaymentInput]]:
    invoices = access.list(Invoice, Invoice.customer_id == customer_id)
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
    for payment in access.list(Payment, Payment.customer_id == customer_id):
        if payment.payment_date > report_date:
            continue
        invoice = invoice_by_id.get(payment.invoice_id)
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
    invoices = access.list(Invoice)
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
    for payment in access.list(Payment):
        if payment.payment_date > report_date:
            continue
        invoice = invoice_by_id.get(payment.invoice_id)
        if (
            invoice is None
            or payment.customer_id != invoice.customer_id
            or invoice.invoice_date > report_date
        ):
            raise ValueError("Payment does not match a valid tenant invoice.")
        payment_inputs.append(
            PaymentInput(
                customer_id=str(payment.customer_id),
                invoice_number=invoice.invoice_number,
                payment_date=payment.payment_date,
                amount=payment.amount,
            )
        )

    promise_inputs: list[PromiseInput] = []
    for promise in access.list(PromiseToPay):
        if promise.created_at.date() > report_date:
            continue
        invoice = invoice_by_id.get(promise.invoice_id)
        if (
            invoice is None
            or promise.customer_id != invoice.customer_id
            or invoice.invoice_date > report_date
        ):
            raise ValueError("Promise does not match a valid tenant invoice.")
        promise_inputs.append(
            PromiseInput(
                customer_id=str(promise.customer_id),
                invoice_number=invoice.invoice_number,
                promised_amount=promise.promised_amount,
                promise_date=promise.promise_date,
                status=promise.status,
                resolved_at=(
                    promise.resolved_at.date()
                    if promise.resolved_at is not None
                    else None
                ),
            )
        )
    return invoice_inputs, payment_inputs, promise_inputs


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
    ],
    "properties": {
        "customer_id": {"type": "string", "format": "uuid"},
        "report_date": {"type": "string", "format": "date"},
        "total_outstanding": {"type": "string"},
        "overdue_amount": {"type": "string"},
        "overdue_ratio": {"type": ["string", "null"]},
        "disputed_outstanding": {"type": "string"},
        "adbt": {"type": ["string", "null"]},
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
                            "lower_day": {"type": "integer"},
                            "upper_day": {"type": ["integer", "null"]},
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
                            "lower_day": {"type": ["integer", "null"]},
                            "upper_day": {"type": ["integer", "null"]},
                            "total": {"type": "string"},
                            "disputed": {"type": "string"},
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
                    "invoice_number": {"type": "string"},
                    "balance": {"type": "string"},
                    "credit_balance": {"type": "string"},
                    "disputed": {"type": "boolean"},
                    "days_overdue": {"type": ["integer", "null"]},
                    "final_settlement_date": {
                        "type": ["string", "null"],
                        "format": "date",
                    },
                },
                "additionalProperties": False,
            },
        },
    },
    "additionalProperties": False,
}


def register_domain_tools(registry: ToolRegistry) -> None:
    """Register all six production financial/history tools."""

    async def get_receivables(
        arguments: dict[str, Any],
        context: ToolContext,
    ) -> dict[str, Any]:
        customer_id = UUID(arguments["customer_id"])
        get_accessible_customer(context.access, context.user, customer_id)
        report_date = _resolved_date(arguments.get("report_date"))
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
                for invoice in result.invoice_results
            ],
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
        get_accessible_customer(context.access, context.user, customer_id)
        report_date = _resolved_date(arguments.get("report_date"))
        result = calculate_customer_risk(context.access, customer_id, report_date)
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
        get_accessible_customer(context.access, context.user, customer_id)
        report_date = _resolved_date(arguments.get("report_date"))
        customers = list_accessible_customers(context.access, context.user)
        items = calculate_collection_queue(context.access, customers, report_date)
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
                            "overdue_exposure": {"type": "string"},
                            "max_days_overdue": {"type": "integer"},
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
        get_accessible_customer(context.access, context.user, customer_id)
        report_date = _resolved_date(arguments.get("report_date"))

        invoices = context.access.list(
            Invoice,
            Invoice.customer_id == customer_id,
            order_by=Invoice.invoice_date,
        )
        invoice_by_id = {invoice.id: invoice for invoice in invoices}
        payments = context.access.list(
            Payment,
            Payment.customer_id == customer_id,
            order_by=Payment.payment_date,
        )
        notes = context.access.list(
            CustomerNote,
            CustomerNote.customer_id == customer_id,
            order_by=CustomerNote.created_at,
        )
        promises = context.access.list(
            PromiseToPay,
            PromiseToPay.customer_id == customer_id,
            order_by=PromiseToPay.promise_date,
        )

        grace_days = 0
        tenant_settings = context.access.get(TenantSettings, context.access.tenant_id)
        if tenant_settings is not None:
            settings = TenantSettingsSchema.model_validate(tenant_settings.settings)
            grace_days = settings.promise_grace_days

        promise_rows: list[dict[str, Any]] = []
        for promise in promises:
            if promise.created_at.date() > report_date:
                continue
            invoice = invoice_by_id.get(promise.invoice_id)
            invoice_payments = [
                payment
                for payment in payments
                if payment.invoice_id == promise.invoice_id
                and payment.payment_date <= report_date
            ]
            status, resolved_at = derive_promise_status(
                promised_amount=promise.promised_amount,
                promise_date=promise.promise_date,
                payments=invoice_payments,
                grace_days=grace_days,
                reference_date=report_date,
            )
            promise_rows.append(
                {
                    "id": str(promise.id),
                    "invoice_id": str(promise.invoice_id),
                    "invoice_number": invoice.invoice_number
                    if invoice is not None
                    else None,
                    "promised_amount": _decimal(promise.promised_amount),
                    "promise_date": promise.promise_date.isoformat(),
                    "status": status,
                    "source": promise.source,
                    "recorded_by": str(promise.recorded_by),
                    "resolved_at": _datetime(resolved_at),
                }
            )

        return {
            "customer_id": str(customer_id),
            "report_date": report_date.isoformat(),
            "invoices": [
                {
                    "id": str(invoice.id),
                    "invoice_number": invoice.invoice_number,
                    "invoice_date": invoice.invoice_date.isoformat(),
                    "due_date": invoice.due_date.isoformat(),
                    "amount": _decimal(invoice.amount),
                    "status": invoice.status,
                }
                for invoice in invoices
                if invoice.invoice_date <= report_date
            ],
            "payments": [
                {
                    "id": str(payment.id),
                    "invoice_id": str(payment.invoice_id),
                    "amount": _decimal(payment.amount),
                    "payment_date": payment.payment_date.isoformat(),
                    "method": payment.method,
                }
                for payment in payments
                if payment.payment_date <= report_date
            ],
            "promises": promise_rows,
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
                if note.created_at.date() <= report_date
            ],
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
                    "payments",
                    "promises",
                    "notes",
                ],
                "properties": {
                    "customer_id": {"type": "string", "format": "uuid"},
                    "report_date": {"type": "string", "format": "date"},
                    "invoices": {"type": "array", "items": {"type": "object"}},
                    "payments": {"type": "array", "items": {"type": "object"}},
                    "promises": {"type": "array", "items": {"type": "object"}},
                    "notes": {"type": "array", "items": {"type": "object"}},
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
        report_date = _resolved_date(arguments.get("as_of"))
        window_days = int(arguments["window_days"])
        period_start = report_date - timedelta(days=window_days - 1)
        invoice_inputs, payment_inputs, _ = _load_portfolio_inputs(
            context.access, report_date
        )
        result = calculate_receivables(
            invoices=invoice_inputs,
            payments=payment_inputs,
            report_date=report_date,
            period_start=period_start,
            period_end=report_date,
            opening_ar=None,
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
                    "window_days": {"type": "integer"},
                    "total_receivables": {"type": "string"},
                    "overdue_receivables": {"type": "string"},
                    "overdue_ratio": {"type": ["string", "null"]},
                    "disputed_outstanding": {"type": "string"},
                    "adbt": {"type": ["string", "null"]},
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
                            "value": {"type": ["string", "null"]},
                            "opening_ar_assumed": {"type": "boolean"},
                            "null_reason": {"type": ["string", "null"]},
                            "credit_sales": {"type": "string"},
                            "average_ar": {"type": "string"},
                            "days_in_period": {"type": "integer"},
                        },
                        "additionalProperties": False,
                    },
                    "aging": {"type": "object"},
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
        report_date = _resolved_date(arguments.get("as_of"))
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
                for customer_id, invoice_number in result.forecasted_invoice_keys
            ],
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
                ],
                "properties": {
                    "as_of": {"type": "string", "format": "date"},
                    "window_days": {"type": "integer"},
                    "window_start": {"type": "string", "format": "date"},
                    "window_end": {"type": "string", "format": "date"},
                    "availability": {"type": "string"},
                    "low": {"type": ["string", "null"]},
                    "expected": {"type": ["string", "null"]},
                    "high": {"type": ["string", "null"]},
                    "confidence": {"type": ["string", "null"]},
                    "excluded_disputed_amount": {"type": "string"},
                    "unforecasted_amount": {"type": "string"},
                    "unavailable_reason": {"type": ["string", "null"]},
                    "forecasted_invoice_keys": {
                        "type": "array",
                        "items": {
                            "type": "array",
                            "items": {"type": "string"},
                            "minItems": 2,
                            "maxItems": 2,
                        },
                    },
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
