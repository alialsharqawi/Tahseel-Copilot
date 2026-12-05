from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal, cast
from uuid import UUID

from configuration.schemas import TenantSettingsSchema
from core.risk import (
    PromiseInput,
    RiskScoreResult,
    RiskScoringSettings,
    calculate_risk,
)
from core.receivables import InvoiceInput, PaymentInput
from db.models import Customer, Invoice, Payment, PromiseToPay, TenantSettings
from db.tenant_access import TenantScopedDataAccess


class RiskCustomerNotFound(LookupError):
    """Raised when a customer is not visible in the authenticated tenant."""


class RiskConfigurationNotFound(LookupError):
    """Raised when validated settings are unavailable for the authenticated tenant."""


class RiskDataIntegrityError(ValueError):
    """Raised when tenant-scoped payment or promise relationships are inconsistent."""


def calculate_customer_risk(
    access: TenantScopedDataAccess,
    customer_id: UUID,
    report_date: date,
) -> RiskScoreResult:
    """Load one tenant's customer history and calculate its explainable risk score."""
    customer = access.get(Customer, customer_id)
    if customer is None:
        raise RiskCustomerNotFound("Customer not found.")

    tenant_settings = access.get(TenantSettings, customer.tenant_id)
    if tenant_settings is None:
        raise RiskConfigurationNotFound("Tenant risk settings are unavailable.")
    settings = TenantSettingsSchema.model_validate(tenant_settings.settings)

    invoices = access.list(Invoice, Invoice.customer_id == customer_id)
    payments = access.list(Payment, Payment.customer_id == customer_id)
    promises = access.list(
        PromiseToPay,
        PromiseToPay.customer_id == customer_id,
    )
    return calculate_customer_risk_from_records(
        customer_id=customer_id,
        invoices=invoices,
        payments=payments,
        promises=promises,
        report_date=report_date,
        settings=settings,
    )


def calculate_customer_risk_from_records(
    *,
    customer_id: UUID,
    invoices: list[Invoice],
    payments: list[Payment],
    promises: list[PromiseToPay],
    report_date: date,
    settings: TenantSettingsSchema,
) -> RiskScoreResult:
    """Calculate risk from preloaded customer records using the T-014 rules."""
    invoice_by_id = {invoice.id: invoice for invoice in invoices}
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
    for payment in payments:
        if payment.payment_date > report_date:
            continue
        invoice = invoice_by_id.get(payment.invoice_id)
        if invoice is None:
            raise RiskDataIntegrityError(
                "A payment does not match an invoice for the requested customer."
            )
        if invoice.invoice_date > report_date:
            payment_inputs.append(
                PaymentInput(
                    customer_id=str(payment.customer_id),
                    invoice_number=invoice.invoice_number,
                    payment_date=payment.payment_date,
                    amount=payment.amount,
                )
            )
            continue
        if invoice.customer_id != payment.customer_id:
            raise RiskDataIntegrityError(
                "A payment does not match an invoice for the requested customer."
            )
        payment_inputs.append(
            PaymentInput(
                customer_id=str(payment.customer_id),
                invoice_number=invoice.invoice_number,
                payment_date=payment.payment_date,
                amount=payment.amount,
            )
        )

    promise_inputs: list[PromiseInput] = []
    for promise in promises:
        invoice = invoice_by_id.get(promise.invoice_id)
        if invoice is None:
            raise RiskDataIntegrityError(
                "A promise does not match an invoice for the requested customer."
            )
        if (
            invoice.invoice_date > report_date
            or promise.created_at.date() > report_date
        ):
            continue
        if invoice.customer_id != promise.customer_id:
            raise RiskDataIntegrityError(
                "A promise does not match an invoice for the requested customer."
            )
        promise_inputs.append(
            PromiseInput(
                status=promise.status,
                promise_date=promise.promise_date,
                resolved_at=promise.resolved_at,
            )
        )

    scoring_settings = RiskScoringSettings(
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
    return calculate_risk(
        invoices=invoice_inputs,
        payments=payment_inputs,
        promises=promise_inputs,
        report_date=report_date,
        settings=scoring_settings,
    )
