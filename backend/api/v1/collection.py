from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import ValidationError

from api.v1.schemas import (
    CollectionQueueItemResponse,
    CollectionQueueResponse,
    ErrorResponse,
)
from auth.dependencies import (
    AuthenticatedUser,
    get_current_user,
    get_tenant_access,
    list_accessible_customers,
)
from core.receivables import ReceivablesValidationError
from core.risk import RiskDateRangeError
from db.tenant_access import TenantScopedDataAccess
from services.financial_loader import load_tenant_settings, tenant_today, utc_today
from services.priority import (
    PriorityDataIntegrityError,
    calculate_collection_queue,
)
from services.risk import RiskConfigurationNotFound

router = APIRouter(prefix="/collection", tags=["collection"])


@router.get(
    "/queue",
    response_model=CollectionQueueResponse,
    summary="Get the tenant-scoped collection priority queue",
    description=(
        "Calculate the queue from non-disputed overdue exposure, tenant risk and "
        "urgency settings, and the documented suggested-action rules."
    ),
    responses={
        401: {
            "model": ErrorResponse,
            "description": "Bearer token is missing, invalid, expired, or inactive.",
        },
        422: {
            "model": ErrorResponse,
            "description": "The optional report date is invalid.",
        },
        500: {
            "model": ErrorResponse,
            "description": "Stored queue data or tenant settings failed validation.",
        },
    },
)
def get_collection_queue(
    report_date: date | None = None,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> CollectionQueueResponse:
    customers = list_accessible_customers(access, current_user)
    try:
        if report_date is None:
            settings = load_tenant_settings(access, fallback_default=True)
            resolved_report_date = (
                utc_today() if settings.timezone == "UTC" else tenant_today(settings)
            )
        else:
            resolved_report_date = report_date
        items = calculate_collection_queue(access, customers, resolved_report_date)
    except RiskConfigurationNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Stored tenant risk settings failed validation.",
        ) from exc
    except RiskDateRangeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except (
        PriorityDataIntegrityError,
        ReceivablesValidationError,
        ValueError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Stored customer data or priority settings failed validation.",
        ) from exc

    return CollectionQueueResponse(
        report_date=resolved_report_date,
        items=[
            CollectionQueueItemResponse(
                customer_id=item.customer_id,
                customer_name=item.customer_name,
                tier=item.tier,
                risk_score=item.risk_score,
                risk_level=item.risk_level,
                overdue_exposure=item.overdue_exposure,
                max_days_overdue=item.max_days_overdue,
                urgency_multiplier=item.urgency_multiplier,
                urgency_reasons=list(item.urgency_reasons),
                priority=item.priority,
                suggested_action=item.suggested_action,
                requires_manager_review=item.requires_manager_review,
                credit_balance=item.credit_balance,
            )
            for item in items
        ],
    )
