from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from core.forecast import calculate_forecast
from core.receivables import (
    InvoiceResult,
    calculate_receivables,
)
from core.risk import RiskScoreResult
from db.models import Customer
from db.tenant_access import TenantScopedDataAccess
from services.financial_loader import (
    FinancialDataIntegrityError,
    load_financial_data,
    load_tenant_settings,
)
from services.priority import calculate_collection_queue
from services.risk import calculate_customer_risk_from_records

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
    customer_ids = {customer.id for customer in customers}
    settings = load_tenant_settings(access, fallback_default=False)

    try:
        financial_data = load_financial_data(
            access,
            report_date,
            settings=settings,
        )
    except FinancialDataIntegrityError as exc:
        raise HealthReportDataIntegrityError(str(exc)) from exc

    for payment in financial_data.eligible_payments:
        if payment.customer_id not in customer_ids:
            raise HealthReportDataIntegrityError(
                "A payment does not match an invoice for the tenant customer."
            )

    receivables = calculate_receivables(
        invoices=financial_data.invoice_inputs,
        payments=financial_data.payment_inputs,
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

    risk_distribution = {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}
    risk_results: dict[UUID, RiskScoreResult] = {}
    customers_with_eligible_invoices = set(financial_data.invoices_by_customer)
    for customer in customers:
        if customer.id not in customers_with_eligible_invoices:
            continue
        risk = calculate_customer_risk_from_records(
            customer_id=customer.id,
            report_date=report_date,
            settings=settings,
            financial_data=financial_data,
        )
        risk_results[customer.id] = risk
        risk_distribution[risk.level] += 1

    queue = calculate_collection_queue(
        access,
        customers,
        report_date,
        preloaded_settings=settings,
        preloaded_financial_data=financial_data,
        preloaded_risk_results=risk_results,
    )

    forecast_7 = calculate_forecast(
        invoices=financial_data.invoice_inputs,
        payments=financial_data.payment_inputs,
        promises=financial_data.forecast_promise_inputs,
        as_of=report_date,
        window_days=7,
    )
    forecast_30 = calculate_forecast(
        invoices=financial_data.invoice_inputs,
        payments=financial_data.payment_inputs,
        promises=financial_data.forecast_promise_inputs,
        as_of=report_date,
        window_days=30,
    )

    return HealthReport(
        report_date=report_date,
        data_state="available" if financial_data.eligible_invoices else "empty",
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
