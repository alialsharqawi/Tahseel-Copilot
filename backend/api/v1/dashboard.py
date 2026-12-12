from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import ValidationError

from api.v1.schemas import (
    DashboardAgingBucketResponse,
    DashboardAgingResponse,
    DashboardDsoResponse,
    DashboardExpectedCashResponse,
    DashboardForecastWindowResponse,
    DashboardKpisResponse,
    DashboardMetricResponse,
    DashboardRiskBucketResponse,
    DashboardRiskDistributionResponse,
    DashboardTopAccountResponse,
    DashboardTopAccountsResponse,
    ErrorResponse,
    ExecutiveDashboardResponse,
)
from auth.dependencies import get_tenant_access, require_permission
from auth.permissions import Permission
from core.forecast import (
    ForecastDateRangeError,
    ForecastValidationError,
    calculate_forecast,
)
from core.receivables import (
    ReceivablesValidationError,
    calculate_receivables,
)
from core.risk import RiskDateRangeError
from db.models import Customer
from db.tenant_access import TenantScopedDataAccess
from services.financial_loader import (
    FinancialDataIntegrityError,
    calculate_opening_ar,
    load_financial_data,
    load_tenant_settings,
)
from services.risk import calculate_customer_risk_from_records

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

_ZERO = Decimal("0")
_TOP_ACCOUNT_LIMIT = 5

_INTEGRITY_DETAILS = {
    "payment_missing_invoice": (
        "Dashboard data contains a payment whose invoice is unavailable "
        "in the authenticated tenant."
    ),
    "payment_customer_mismatch": (
        "Dashboard data contains a payment whose customer does not match its invoice."
    ),
    "promise_missing_invoice": (
        "Dashboard data contains a promise whose invoice is unavailable "
        "in the authenticated tenant."
    ),
    "promise_customer_mismatch": (
        "Dashboard data contains a promise whose customer does not match its invoice."
    ),
}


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
    customer_by_id = {str(customer.id): customer for customer in customers}

    try:
        settings = load_tenant_settings(access, fallback_default=True)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Stored tenant risk settings failed validation.",
        ) from exc

    try:
        financial_data = load_financial_data(
            access,
            report_date,
            settings=settings,
        )
    except FinancialDataIntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=_INTEGRITY_DETAILS[exc.reason],
        ) from exc

    opening_ar = calculate_opening_ar(financial_data, period_start)

    try:
        result = calculate_receivables(
            invoices=financial_data.invoice_inputs,
            payments=financial_data.payment_inputs,
            report_date=report_date,
            period_start=period_start,
            period_end=period_end,
            opening_ar=opening_ar,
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

    outstanding_by_customer: dict[UUID, Decimal] = {}
    overdue_by_customer: dict[str, tuple[Decimal, Decimal]] = {}
    for invoice_result in result.invoice_results:
        if invoice_result.balance <= _ZERO:
            continue
        cid = UUID(invoice_result.customer_id)
        outstanding_by_customer[cid] = (
            outstanding_by_customer.get(cid, _ZERO) + invoice_result.balance
        )
        if invoice_result.days_overdue is None:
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

    risk_counts: dict[str, int] = {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}
    risk_exposure: dict[str, Decimal] = {
        "LOW": _ZERO,
        "MEDIUM": _ZERO,
        "HIGH": _ZERO,
        "CRITICAL": _ZERO,
    }
    customers_with_eligible_invoices = set(financial_data.invoices_by_customer)
    try:
        for customer in customers:
            if customer.id not in customers_with_eligible_invoices:
                continue
            risk = calculate_customer_risk_from_records(
                customer_id=customer.id,
                report_date=report_date,
                settings=settings,
                financial_data=financial_data,
            )
            risk_counts[risk.level] += 1
            risk_exposure[risk.level] += outstanding_by_customer.get(customer.id, _ZERO)
    except RiskDateRangeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except (ReceivablesValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Risk data failed validation.",
        ) from exc

    high_risk_exposure_value = risk_exposure["HIGH"] + risk_exposure["CRITICAL"]
    risk_distribution = DashboardRiskDistributionResponse(
        low=DashboardRiskBucketResponse(
            count=risk_counts["LOW"],
            exposure=risk_exposure["LOW"],
        ),
        medium=DashboardRiskBucketResponse(
            count=risk_counts["MEDIUM"],
            exposure=risk_exposure["MEDIUM"],
        ),
        high=DashboardRiskBucketResponse(
            count=risk_counts["HIGH"],
            exposure=risk_exposure["HIGH"],
        ),
        critical=DashboardRiskBucketResponse(
            count=risk_counts["CRITICAL"],
            exposure=risk_exposure["CRITICAL"],
        ),
    )

    try:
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
    except ForecastDateRangeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except (ForecastValidationError, ReceivablesValidationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Forecast data failed validation.",
        ) from exc

    disputed_overdue = sum(
        (
            invoice_result.balance
            for invoice_result in result.invoice_results
            if invoice_result.balance > _ZERO
            and invoice_result.disputed
            and invoice_result.days_overdue is not None
        ),
        _ZERO,
    )
    any_forecast_available = (
        forecast_7.availability == "available"
        or forecast_30.availability == "available"
    )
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
            disputed_overdue=disputed_overdue,
            adbt_days=result.adbt,
            dso=DashboardDsoResponse(
                value=result.dso.dso,
                opening_ar_assumed=result.dso.opening_ar_assumed,
                null_reason=dso_null_reason,
            ),
            high_risk_exposure=DashboardMetricResponse(
                availability="available",
                value=high_risk_exposure_value,
                reason=None,
            ),
        ),
        expected_cash=DashboardExpectedCashResponse(
            availability="available" if any_forecast_available else "unavailable",
            reason=None if any_forecast_available else "insufficient_history",
            next_7_days=DashboardForecastWindowResponse(
                availability=forecast_7.availability,
                window_start=forecast_7.window_start,
                window_end=forecast_7.window_end,
                low=forecast_7.low,
                expected=forecast_7.expected,
                high=forecast_7.high,
                confidence=forecast_7.confidence,
                excluded_disputed_amount=forecast_7.excluded_disputed_amount,
                unforecasted_amount=forecast_7.unforecasted_amount,
            ),
            next_30_days=DashboardForecastWindowResponse(
                availability=forecast_30.availability,
                window_start=forecast_30.window_start,
                window_end=forecast_30.window_end,
                low=forecast_30.low,
                expected=forecast_30.expected,
                high=forecast_30.high,
                confidence=forecast_30.confidence,
                excluded_disputed_amount=forecast_30.excluded_disputed_amount,
                unforecasted_amount=forecast_30.unforecasted_amount,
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
        risk_distribution=risk_distribution,
    )
