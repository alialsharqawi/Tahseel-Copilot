from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Literal, cast
from uuid import UUID

from configuration.schemas import TenantSettingsSchema
from core.receivables import InvoiceInput, PaymentInput
from core.risk import (
    RiskScoreResult,
    RiskScoringSettings,
    calculate_risk,
)
from db.models import Customer, Invoice, Payment, PromiseToPay
from db.tenant_access import TenantScopedDataAccess
from services.financial_loader import (
    FinancialDataIntegrityError,
    LoadedFinancialData,
    RiskConfigurationNotFound,
    build_financial_data,
    load_financial_data,
    load_tenant_settings,
)

InvoiceStatus = Literal["open", "paid", "disputed"]


class RiskCustomerNotFound(LookupError):
    """Raised when a customer is not visible in the authenticated tenant."""


class RiskDataIntegrityError(ValueError):
    """Raised when tenant-scoped payment or promise relationships are inconsistent."""


def _scoring_settings(settings: TenantSettingsSchema) -> RiskScoringSettings:
    return RiskScoringSettings(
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


def calculate_customer_risk(
    access: TenantScopedDataAccess,
    customer_id: UUID,
    report_date: date,
    *,
    fallback_default_settings: bool = False,
) -> RiskScoreResult:
    """Load one tenant's customer history and calculate its explainable risk score."""
    customer = access.get(Customer, customer_id)
    if customer is None:
        raise RiskCustomerNotFound("Customer not found.")

    settings = load_tenant_settings(
        access,
        fallback_default=fallback_default_settings,
    )
    try:
        financial_data = load_financial_data(
            access,
            report_date,
            customer_ids=[customer_id],
            settings=settings,
        )
    except FinancialDataIntegrityError as exc:
        raise RiskDataIntegrityError(str(exc)) from exc

    return calculate_customer_risk_from_records(
        customer_id=customer_id,
        invoices=financial_data.invoices_by_customer.get(customer_id, ()),
        payments=financial_data.payments_by_customer.get(customer_id, ()),
        promises=financial_data.promises_by_customer.get(customer_id, ()),
        report_date=report_date,
        settings=settings,
        financial_data=financial_data,
    )


def calculate_customer_risk_from_records(
    *,
    customer_id: UUID,
    invoices: Sequence[Invoice] = (),
    payments: Sequence[Payment] = (),
    promises: Sequence[PromiseToPay] = (),
    report_date: date,
    settings: TenantSettingsSchema,
    financial_data: LoadedFinancialData | None = None,
) -> RiskScoreResult:
    """Calculate risk from preloaded customer records using canonical D45/T-014 rules."""
    if financial_data is None:
        try:
            financial_data = build_financial_data(
                invoices=invoices,
                payments=payments,
                promises=promises,
                report_date=report_date,
                grace_days=settings.promise_grace_days,
            )
        except FinancialDataIntegrityError as exc:
            raise RiskDataIntegrityError(str(exc)) from exc

    customer_invoices = financial_data.invoices_by_customer.get(customer_id, ())
    invoice_inputs = [
        InvoiceInput(
            customer_id=str(invoice.customer_id),
            invoice_number=invoice.invoice_number,
            invoice_date=invoice.invoice_date,
            due_date=invoice.due_date,
            amount=invoice.amount,
            status=cast(InvoiceStatus, invoice.status),
        )
        for invoice in customer_invoices
    ]
    customer_payments = financial_data.payments_by_customer.get(customer_id, ())
    payment_inputs = [
        PaymentInput(
            customer_id=str(payment.customer_id),
            invoice_number=financial_data.invoice_by_id[
                payment.invoice_id
            ].invoice_number,
            payment_date=payment.payment_date,
            amount=payment.amount,
        )
        for payment in customer_payments
    ]
    promise_inputs = financial_data.risk_promise_inputs_by_customer.get(customer_id, ())

    return calculate_risk(
        invoices=invoice_inputs,
        payments=payment_inputs,
        promises=promise_inputs,
        report_date=report_date,
        settings=_scoring_settings(settings),
    )


__all__ = [
    "RiskConfigurationNotFound",
    "RiskCustomerNotFound",
    "RiskDataIntegrityError",
    "calculate_customer_risk",
    "calculate_customer_risk_from_records",
]
