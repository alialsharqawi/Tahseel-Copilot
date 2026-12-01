from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal, cast

from fastapi import APIRouter, Depends, HTTPException, status

from api.v1.schemas import (
    DashboardAgingBucketResponse,
    DashboardAgingResponse,
    DashboardDsoResponse,
    DashboardExpectedCashResponse,
    DashboardForecastWindowResponse,
    DashboardKpisResponse,
    DashboardMetricResponse,
    DashboardTopAccountResponse,
    DashboardTopAccountsResponse,
    ErrorResponse,
    ExecutiveDashboardResponse,
)
from auth.dependencies import get_tenant_access, require_permission
from auth.permissions import Permission
from core.receivables import (
    InvoiceInput,
    PaymentInput,
    ReceivablesValidationError,
    calculate_receivables,
)
from core.forecast import ForecastValidationError, PromiseInput, calculate_forecast
from db.models import Customer, Invoice, Payment, PromiseToPay
from db.tenant_access import TenantScopedDataAccess

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

_ZERO = Decimal("0")
_TOP_ACCOUNT_LIMIT = 5


@router.get(
    "/executive",
    response_model=ExecutiveDashboardResponse,
    summary="Get the executive dashboard",
    description=(
        "Return tenant-wide receivables KPIs for the requested report date and "
        "period. Owner and Finance Manager only."
    ),
    dependencies=[Depends(require_permission(Permission.VIEW_EXECUTIVE_DASHBOARD))],
    responses={
        401: {
            "model": ErrorResponse,
            "description": "Bearer token is missing, invalid, expired, or inactive.",
        },
        403: {
            "model": ErrorResponse,
            "description": "The authenticated user cannot view the executive dashboard.",
        },
        500: {
            "model": ErrorResponse,
            "description": "Stored receivables data failed validation.",
        },
    },
)
def get_executive_dashboard(
    report_date: date,
    period_start: date,
    period_end: date,
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> ExecutiveDashboardResponse:
    if period_start > period_end:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="period_start must not be after period_end.",
        )
    if not period_start <= report_date <= period_end:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="report_date must be within the inclusive reporting period.",
        )

    customers = access.list(Customer)
    invoices = access.list(Invoice)
    payments = access.list(Payment)
    promises = access.list(PromiseToPay)

    customer_by_id = {str(customer.id): customer for customer in customers}
    eligible_invoices = [
        invoice for invoice in invoices if invoice.invoice_date <= report_date
    ]
    eligible_invoice_ids = {invoice.id for invoice in eligible_invoices}
    all_invoice_ids = {invoice.id for invoice in invoices}
    eligible_invoice_by_id = {invoice.id: invoice for invoice in eligible_invoices}
    invoice_by_id = {invoice.id: invoice for invoice in invoices}

    invoice_inputs: list[InvoiceInput] = []
    for invoice in invoices:
        invoice_inputs.append(
            InvoiceInput(
                customer_id=str(invoice.customer_id),
                invoice_number=invoice.invoice_number,
                invoice_date=invoice.invoice_date,
                due_date=invoice.due_date,
                amount=invoice.amount,
                # T-013 must apply the as-of cutoff before validating invoice fields.
                status=cast(Literal["open", "paid", "disputed"], invoice.status),
            )
        )

    payment_inputs: list[PaymentInput] = []
    for payment in payments:
        if payment.payment_date > report_date:
            continue
        if payment.invoice_id not in all_invoice_ids:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=(
                    "Dashboard data contains a payment whose invoice is unavailable "
                    "in the authenticated tenant."
                ),
            )
        if payment.invoice_id not in eligible_invoice_ids:
            continue
        invoice = eligible_invoice_by_id.get(payment.invoice_id)
        if invoice is None:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=(
                    "Dashboard data contains a payment whose invoice is unavailable "
                    "in the authenticated tenant."
                ),
            )
        if payment.customer_id != invoice.customer_id:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=(
                    "Dashboard data contains a payment whose customer does not match "
                    "its invoice."
                ),
            )
        payment_inputs.append(
            PaymentInput(
                customer_id=str(payment.customer_id),
                invoice_number=invoice.invoice_number,
                payment_date=payment.payment_date,
                amount=payment.amount,
            )
        )

    try:
        result = calculate_receivables(
            invoices=invoice_inputs,
            payments=payment_inputs,
            report_date=report_date,
            period_start=period_start,
            period_end=period_end,
            opening_ar=None,
        )
    except ReceivablesValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Receivables data failed validation.",
        ) from exc

    aging_buckets = [
        DashboardAgingBucketResponse(
            key="Current",
            lower_day=None,
            upper_day=None,
            total=result.aging.buckets["Current"],
            disputed=result.aging.disputed_subtotal["Current"],
        )
    ]
    for (lower_day, upper_day), label in zip(
        result.aging.bucket_definitions,
        tuple(result.aging.buckets)[1:],
        strict=True,
    ):
        aging_buckets.append(
            DashboardAgingBucketResponse(
                key=label,
                lower_day=lower_day,
                upper_day=upper_day,
                total=result.aging.buckets[label],
                disputed=result.aging.disputed_subtotal[label],
            )
        )

    overdue_by_customer: dict[str, tuple[Decimal, Decimal]] = {}
    for invoice_result in result.invoice_results:
        if invoice_result.balance <= _ZERO or invoice_result.days_overdue is None:
            continue
        current_total, current_disputed = overdue_by_customer.get(
            invoice_result.customer_id,
            (_ZERO, _ZERO),
        )
        disputed_amount = invoice_result.balance if invoice_result.disputed else _ZERO
        overdue_by_customer[invoice_result.customer_id] = (
            current_total + invoice_result.balance,
            current_disputed + disputed_amount,
        )

    top_accounts: list[DashboardTopAccountResponse] = []
    ranked_accounts = sorted(
        overdue_by_customer.items(),
        key=lambda item: (-item[1][0], item[0]),
    )[:_TOP_ACCOUNT_LIMIT]
    for customer_id, (overdue_amount, disputed_overdue_amount) in ranked_accounts:
        customer = customer_by_id.get(customer_id)
        if customer is None:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Dashboard invoice data references an unavailable customer.",
            )
        top_accounts.append(
            DashboardTopAccountResponse(
                customer_id=customer.id,
                customer_name=customer.name,
                overdue_amount=overdue_amount,
                disputed_overdue_amount=disputed_overdue_amount,
            )
        )

    promise_inputs: list[PromiseInput] = []
    for promise in promises:
        # Keep historical dashboard forecasts independent of later-recorded
        # promises, matching the report-date cutoff used for payments.
        if promise.created_at.date() > report_date:
            continue
        invoice = invoice_by_id.get(promise.invoice_id)
        if invoice is None:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=(
                    "Dashboard data contains a promise whose invoice is unavailable "
                    "in the authenticated tenant."
                ),
            )
        if promise.customer_id != invoice.customer_id:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=(
                    "Dashboard data contains a promise whose customer does not "
                    "match its invoice."
                ),
            )
        if invoice.invoice_date > report_date:
            continue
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

    try:
        forecast_7 = calculate_forecast(
            invoices=invoice_inputs,
            payments=payment_inputs,
            promises=promise_inputs,
            as_of=report_date,
            window_days=7,
        )
        forecast_30 = calculate_forecast(
            invoices=invoice_inputs,
            payments=payment_inputs,
            promises=promise_inputs,
            as_of=report_date,
            window_days=30,
        )
    except (ForecastValidationError, ReceivablesValidationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Forecast data failed validation.",
        ) from exc

    dso_null_reason = "zero_credit_sales" if result.dso.credit_sales == _ZERO else None
    return ExecutiveDashboardResponse(
        report_date=report_date,
        period_start=period_start,
        period_end=period_end,
        data_state="available" if result.invoice_results else "empty",
        kpis=DashboardKpisResponse(
            availability="available",
            total_receivables=result.total_outstanding,
            overdue_receivables=result.overdue_amount,
            overdue_ratio=result.overdue_ratio,
            disputed_outstanding=result.disputed_outstanding,
            adbt_days=result.adbt,
            dso=DashboardDsoResponse(
                value=result.dso.dso,
                opening_ar_assumed=result.dso.opening_ar_assumed,
                null_reason=dso_null_reason,
            ),
            high_risk_exposure=DashboardMetricResponse(
                availability="unavailable",
                value=None,
                reason="risk_dashboard_aggregation_not_implemented",
            ),
        ),
        expected_cash=DashboardExpectedCashResponse(
            availability=(
                "available"
                if forecast_7.availability == "available"
                and forecast_30.availability == "available"
                else "unavailable"
            ),
            reason=(
                None
                if forecast_7.availability == "available"
                and forecast_30.availability == "available"
                else "insufficient_history"
            ),
            next_7_days=DashboardForecastWindowResponse(
                availability=forecast_7.availability,
                low=forecast_7.low,
                expected=forecast_7.expected,
                high=forecast_7.high,
                confidence=forecast_7.confidence,
            ),
            next_30_days=DashboardForecastWindowResponse(
                availability=forecast_30.availability,
                low=forecast_30.low,
                expected=forecast_30.expected,
                high=forecast_30.high,
                confidence=forecast_30.confidence,
            ),
        ),
        aging=DashboardAgingResponse(
            availability="available",
            buckets=aging_buckets,
        ),
        top_accounts=DashboardTopAccountsResponse(
            availability="available",
            ordering="overdue_amount_descending",
            items=top_accounts,
        ),
    )
