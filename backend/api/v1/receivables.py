from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import ValidationError

from api.v1.schemas import (
    ErrorResponse,
    HealthReportAgingBucketResponse,
    HealthReportAgingBucketDefinitionResponse,
    HealthReportAgingResponse,
    HealthReportExpectedCashResponse,
    HealthReportForecastWindowResponse,
    HealthReportResponse,
    HealthReportTopAccountResponse,
    HealthReportTopAccountsResponse,
)
from auth.dependencies import get_tenant_access
from auth.permissions import Permission
from auth.dependencies import require_permission
from core.forecast import ForecastValidationError
from core.receivables import ReceivablesValidationError
from db.tenant_access import TenantScopedDataAccess
from services.financial_loader import load_tenant_settings, tenant_today, utc_today
from services.health_report import (
    HealthReportDataIntegrityError,
    calculate_health_report,
)
from services.priority import PriorityDataIntegrityError
from services.risk import RiskConfigurationNotFound


router = APIRouter(prefix="/receivables", tags=["receivables"])


@router.get(
    "/health-report",
    response_model=HealthReportResponse,
    summary="Get the tenant receivables health report",
    description=(
        "Return D43 aging, tenant risk distribution, the top 20 priority accounts, "
        "and T-017 7-day and 30-day expected-cash estimates."
    ),
    dependencies=[Depends(require_permission(Permission.VIEW_EXECUTIVE_DASHBOARD))],
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required."},
        403: {
            "model": ErrorResponse,
            "description": "Owner or Finance Manager role required.",
        },
        422: {"model": ErrorResponse, "description": "The report date is invalid."},
        500: {
            "model": ErrorResponse,
            "description": "Stored report data failed validation.",
        },
    },
)
def get_health_report(
    report_date: date | None = None,
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> HealthReportResponse:
    try:
        if report_date is None:
            settings = load_tenant_settings(access, fallback_default=True)
            resolved_report_date = (
                utc_today() if settings.timezone == "UTC" else tenant_today(settings)
            )
        else:
            resolved_report_date = report_date
        report = calculate_health_report(access, resolved_report_date)
    except RiskConfigurationNotFound as exc:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
        ) from exc
    except ValidationError as exc:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Stored tenant settings failed validation.",
        ) from exc
    except (
        HealthReportDataIntegrityError,
        PriorityDataIntegrityError,
        ReceivablesValidationError,
        ForecastValidationError,
        ValueError,
    ) as exc:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Stored receivables data or report settings failed validation.",
        ) from exc

    aging_buckets = [
        HealthReportAgingBucketResponse(
            key=bucket.key,
            lower_day=bucket.lower_day,
            upper_day=bucket.upper_day,
            total=bucket.total,
            disputed_subtotal=bucket.disputed_subtotal,
            account_count=bucket.account_count,
            invoice_count=bucket.invoice_count,
        )
        for bucket in report.aging_buckets
    ]
    bucket_definitions = [
        HealthReportAgingBucketDefinitionResponse(
            key=bucket.key,
            lower_day=bucket.lower_day,
            upper_day=bucket.upper_day,
        )
        for bucket in report.aging_buckets
    ]

    top_items = [
        HealthReportTopAccountResponse(
            customer_id=item.customer_id,
            customer_name=item.customer_name,
            tier=item.tier,
            risk_score=item.risk_score,
            risk_level=item.risk_level,
            overdue_exposure=item.overdue_exposure,
            max_days_overdue=item.max_days_overdue,
            urgency_multiplier=item.urgency_multiplier,
            priority=item.priority,
            suggested_action=item.suggested_action,
        )
        for item in report.top_accounts
    ]

    forecast_7 = report.forecast_7
    forecast_30 = report.forecast_30
    return HealthReportResponse(
        report_date=report.report_date,
        data_state=report.data_state,
        total_outstanding=report.total_outstanding,
        overdue_outstanding=report.overdue_outstanding,
        disputed_subtotal=report.disputed_subtotal,
        aging=HealthReportAgingResponse(
            availability="available" if report.data_state == "available" else "empty",
            bucket_definitions=bucket_definitions,
            buckets=aging_buckets,
            disputed_subtotal=report.disputed_subtotal,
        ),
        risk_distribution=report.risk_distribution,
        top_accounts=HealthReportTopAccountsResponse(
            availability="available" if top_items else "empty",
            ordering="priority_descending",
            items=top_items,
        ),
        expected_cash=HealthReportExpectedCashResponse(
            next_7_days=HealthReportForecastWindowResponse(
                availability=forecast_7.availability,
                low=forecast_7.low,
                expected=forecast_7.expected,
                high=forecast_7.high,
                confidence=forecast_7.confidence,
                unavailable_reason=forecast_7.unavailable_reason,
            ),
            next_30_days=HealthReportForecastWindowResponse(
                availability=forecast_30.availability,
                low=forecast_30.low,
                expected=forecast_30.expected,
                high=forecast_30.high,
                confidence=forecast_30.confidence,
                unavailable_reason=forecast_30.unavailable_reason,
            ),
        ),
    )
