from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal, cast
from uuid import UUID

from configuration.schemas import TenantSettingsSchema
from core.forecast import PromiseInput as ForecastPromiseInput
from core.forecast import calculate_forecast
from core.receivables import (
    InvoiceInput,
    InvoiceResult,
    PaymentInput,
    calculate_receivables,
)
from core.risk import PromiseInput, RiskScoringSettings, calculate_risk
from db.models import Customer, Invoice, Payment, PromiseToPay, TenantSettings
from db.tenant_access import TenantScopedDataAccess
from services.priority import calculate_collection_queue
from services.risk import RiskConfigurationNotFound


ZERO = Decimal("0")


@dataclass(frozen=True)
class HealthAgingBucket:
    key: str
    lower_day: int | None
    upper_day: int | None
    total: Decimal
    disputed_subtotal: Decimal
    account_count: int
    invoice_count: int


@dataclass(frozen=True)
class HealthReport:
    report_date: date
    data_state: Literal["available", "empty"]
    total_outstanding: Decimal
    overdue_outstanding: Decimal
    aging_buckets: tuple[HealthAgingBucket, ...]
    disputed_subtotal: Decimal
    risk_distribution: dict[str, int]
    top_accounts: tuple[object, ...]
    forecast_7: object
    forecast_30: object


class HealthReportDataIntegrityError(ValueError):
    """Raised when tenant-scoped financial relationships are inconsistent."""


def calculate_health_report(
    access: TenantScopedDataAccess,
    report_date: date,
) -> HealthReport:
    customers = access.list(Customer)
    invoices = access.list(Invoice)
    payments = access.list(Payment)
    promises = access.list(PromiseToPay)

    invoice_by_id = {invoice.id: invoice for invoice in invoices}
    eligible_invoices = [
        invoice for invoice in invoices if invoice.invoice_date <= report_date
    ]

    invoice_inputs = [
        InvoiceInput(
            customer_id=str(invoice.customer_id),
            invoice_number=invoice.invoice_number,
            invoice_date=invoice.invoice_date,
            due_date=invoice.due_date,
            amount=invoice.amount,
            status=cast(Literal["open", "paid", "disputed"], invoice.status),
        )
        for invoice in invoices
    ]

    payment_inputs: list[PaymentInput] = []
    forecast_payment_inputs: list[PaymentInput] = []
    for payment in payments:
        if payment.payment_date > report_date:
            continue
        invoice = invoice_by_id.get(payment.invoice_id)
        if (
            invoice is None
            or payment.customer_id != invoice.customer_id
            or invoice.customer_id not in {customer.id for customer in customers}
        ):
            raise HealthReportDataIntegrityError(
                "A payment does not match an invoice for the tenant customer."
            )
        payment_input = PaymentInput(
            customer_id=str(payment.customer_id),
            invoice_number=invoice.invoice_number,
            payment_date=payment.payment_date,
            amount=payment.amount,
        )
        payment_inputs.append(payment_input)
        forecast_payment_inputs.append(payment_input)

    receivables = calculate_receivables(
        invoices=invoice_inputs,
        payments=payment_inputs,
        report_date=report_date,
        period_start=report_date,
        period_end=report_date,
        opening_ar=ZERO,
    )

    aging_buckets = [_health_aging_current(receivables.invoice_results)]
    for (lower_day, upper_day), label in zip(
        receivables.aging.bucket_definitions,
        tuple(receivables.aging.buckets)[1:],
        strict=True,
    ):
        invoice_results = [
            result
            for result in receivables.invoice_results
            if result.balance > ZERO
            and result.days_overdue is not None
            and lower_day <= result.days_overdue
            and (upper_day is None or result.days_overdue <= upper_day)
        ]
        aging_buckets.append(
            HealthAgingBucket(
                key=label,
                lower_day=lower_day,
                upper_day=upper_day,
                total=receivables.aging.buckets[label],
                disputed_subtotal=receivables.aging.disputed_subtotal[label],
                account_count=len({result.customer_id for result in invoice_results}),
                invoice_count=len(invoice_results),
            )
        )

    tenant_settings = access.get(TenantSettings, access.tenant_id)
    if tenant_settings is None:
        raise RiskConfigurationNotFound("Tenant risk settings are unavailable.")
    settings = TenantSettingsSchema.model_validate(tenant_settings.settings)
    risk_settings = RiskScoringSettings(
        weights=(
            settings.risk_weights.days_overdue,
            settings.risk_weights.historical_payment_delay,
            settings.risk_weights.broken_promises,
            settings.risk_weights.recent_payment_behavior,
        ),
        caps=(
            settings.risk_caps.days_overdue,
            settings.risk_caps.historical_payment_delay,
            settings.risk_caps.broken_promises,
            settings.risk_caps.recent_payment_behavior,
        ),
        min_history_invoices=settings.min_history_invoices,
        insufficient_history_ratio=Decimal(str(settings.insufficient_history_ratio)),
        promise_grace_days=settings.promise_grace_days,
    )

    risk_distribution = {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}
    invoices_by_customer: dict[UUID, list[Invoice]] = {}
    for invoice in eligible_invoices:
        invoices_by_customer.setdefault(invoice.customer_id, []).append(invoice)
    payments_by_customer: dict[UUID, list[Payment]] = {}
    for payment in payments:
        if payment.payment_date <= report_date:
            payments_by_customer.setdefault(payment.customer_id, []).append(payment)
    promises_by_customer: dict[UUID, list[PromiseToPay]] = {}
    for promise in promises:
        if promise.created_at.date() <= report_date:
            promises_by_customer.setdefault(promise.customer_id, []).append(promise)

    for customer in customers:
        customer_invoices = invoices_by_customer.get(customer.id, [])
        customer_invoice_by_id = {invoice.id: invoice for invoice in customer_invoices}
        customer_invoice_inputs = [
            InvoiceInput(
                customer_id=str(invoice.customer_id),
                invoice_number=invoice.invoice_number,
                invoice_date=invoice.invoice_date,
                due_date=invoice.due_date,
                amount=invoice.amount,
                status=cast(Literal["open", "paid", "disputed"], invoice.status),
            )
            for invoice in customer_invoices
        ]
        customer_payment_inputs = []
        for payment in payments_by_customer.get(customer.id, []):
            invoice = customer_invoice_by_id.get(payment.invoice_id)
            if invoice is None or payment.customer_id != invoice.customer_id:
                raise HealthReportDataIntegrityError(
                    "A payment does not match an invoice for the tenant customer."
                )
            customer_payment_inputs.append(
                PaymentInput(
                    customer_id=str(payment.customer_id),
                    invoice_number=invoice.invoice_number,
                    payment_date=payment.payment_date,
                    amount=payment.amount,
                )
            )
        customer_promise_inputs = []
        for promise in promises_by_customer.get(customer.id, []):
            invoice = customer_invoice_by_id.get(promise.invoice_id)
            if invoice is None or promise.customer_id != invoice.customer_id:
                raise HealthReportDataIntegrityError(
                    "A promise does not match an invoice for the tenant customer."
                )
            customer_promise_inputs.append(
                PromiseInput(
                    status=promise.status,
                    promise_date=promise.promise_date,
                    resolved_at=promise.resolved_at,
                )
            )
        risk = calculate_risk(
            invoices=customer_invoice_inputs,
            payments=customer_payment_inputs,
            promises=customer_promise_inputs,
            report_date=report_date,
            settings=risk_settings,
        )
        risk_distribution[risk.level] += 1

    queue = calculate_collection_queue(access, customers, report_date)

    forecast_promise_inputs: list[ForecastPromiseInput] = []
    for promise in promises:
        if promise.created_at.date() > report_date:
            continue
        invoice = invoice_by_id.get(promise.invoice_id)
        if (
            invoice is None
            or promise.customer_id != invoice.customer_id
            or invoice.invoice_date > report_date
        ):
            raise HealthReportDataIntegrityError(
                "A promise does not match an eligible invoice for the tenant."
            )
        forecast_promise_inputs.append(
            ForecastPromiseInput(
                customer_id=str(promise.customer_id),
                invoice_number=invoice.invoice_number,
                promised_amount=promise.promised_amount,
                promise_date=promise.promise_date,
                status=cast(Literal["pending", "kept", "broken"], promise.status),
                resolved_at=promise.resolved_at.date()
                if promise.resolved_at is not None
                else None,
            )
        )

    forecast_7 = calculate_forecast(
        invoices=invoice_inputs,
        payments=forecast_payment_inputs,
        promises=forecast_promise_inputs,
        as_of=report_date,
        window_days=7,
    )
    forecast_30 = calculate_forecast(
        invoices=invoice_inputs,
        payments=forecast_payment_inputs,
        promises=forecast_promise_inputs,
        as_of=report_date,
        window_days=30,
    )

    return HealthReport(
        report_date=report_date,
        data_state="available" if eligible_invoices else "empty",
        total_outstanding=receivables.total_outstanding,
        overdue_outstanding=receivables.overdue_amount,
        aging_buckets=tuple(aging_buckets),
        disputed_subtotal=receivables.disputed_outstanding,
        risk_distribution=risk_distribution,
        top_accounts=tuple(queue[:20]),
        forecast_7=forecast_7,
        forecast_30=forecast_30,
    )


def _health_aging_current(
    invoice_results: tuple[InvoiceResult, ...],
) -> HealthAgingBucket:
    current_results = [
        result
        for result in invoice_results
        if result.balance > ZERO
        and (result.days_overdue is None or result.days_overdue <= 0)
    ]
    return HealthAgingBucket(
        key="Current",
        lower_day=None,
        upper_day=None,
        total=sum(
            (result.balance for result in current_results),
            ZERO,
        ),
        disputed_subtotal=sum(
            (result.balance for result in current_results if result.disputed),
            ZERO,
        ),
        account_count=len({result.customer_id for result in current_results}),
        invoice_count=len(current_results),
    )
