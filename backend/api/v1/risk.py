from __future__ import annotations

from datetime import date, datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from api.v1.schemas import RiskFactorResponse, RiskScoreResponse
from auth.dependencies import (
    AuthenticatedUser,
    get_accessible_customer,
    get_current_user,
    get_tenant_access,
    require_roles,
)
from auth.permissions import Role
from configuration.schemas import TenantSettingsSchema
from core.receivables import ReceivablesValidationError
from core.risk import RiskDateRangeError, RiskScoreResult
from db.models import RiskScore
from db.session import get_db
from db.tenant_access import TenantScopedDataAccess
from services.financial_loader import load_tenant_settings, tenant_today, utc_today
from services.risk import (
    RiskConfigurationNotFound,
    RiskCustomerNotFound,
    RiskDataIntegrityError,
    calculate_customer_risk,
)

router = APIRouter(prefix="/customers", tags=["risk"])


def _factor_max_points(settings: TenantSettingsSchema) -> dict[str, int]:
    return {
        "days_overdue": settings.risk_weights.days_overdue,
        "historical_delay": settings.risk_weights.historical_payment_delay,
        "broken_promises": settings.risk_weights.broken_promises,
        "recent_behavior": settings.risk_weights.recent_payment_behavior,
    }


def _response(
    record: RiskScore,
    max_points_by_factor: dict[str, int] | None = None,
) -> RiskScoreResponse:
    resolved_max_points = (
        _factor_max_points(TenantSettingsSchema())
        if max_points_by_factor is None
        else max_points_by_factor
    )
    return RiskScoreResponse(
        id=record.id,
        tenant_id=record.tenant_id,
        customer_id=record.customer_id,
        score=record.score,
        level=record.level,
        factors=[
            RiskFactorResponse(
                factor=name,
                max_points=resolved_max_points.get(name),
                **factor,
            )
            for name, factor in record.factors.items()
        ],
        calculated_at=record.calculated_at,
        is_live=False,
    )


def _live_response(
    *,
    tenant_id: UUID,
    customer_id: UUID,
    result: RiskScoreResult,
    max_points_by_factor: dict[str, int],
) -> RiskScoreResponse:
    return RiskScoreResponse(
        id=None,
        tenant_id=tenant_id,
        customer_id=customer_id,
        score=result.score,
        level=result.level,
        factors=[
            RiskFactorResponse(
                factor=factor.factor,
                points=factor.points,
                detail=factor.detail,
                max_points=max_points_by_factor.get(factor.factor),
            )
            for factor in result.factors
        ],
        calculated_at=datetime.now(timezone.utc),
        is_live=True,
    )


def _factor_data(result: RiskScoreResult) -> dict[str, dict[str, int | str]]:
    return {
        factor.factor: {"points": factor.points, "detail": factor.detail}
        for factor in result.factors
    }


@router.get(
    "/{customer_id}/risk",
    response_model=RiskScoreResponse,
    summary="Get the latest or live customer risk score",
)
def get_customer_risk(
    customer_id: UUID,
    report_date: date | None = None,
    live: bool = False,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> RiskScoreResponse:
    get_accessible_customer(access, current_user, customer_id)
    try:
        settings = load_tenant_settings(access, fallback_default=True)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Stored tenant risk settings failed validation.",
        ) from exc
    max_points = _factor_max_points(settings)

    if not live and report_date is None:
        records = access.list(RiskScore, RiskScore.customer_id == customer_id)
        if records:
            return _response(
                max(records, key=lambda record: record.calculated_at),
                max_points,
            )

    resolved_report_date = (
        (utc_today() if settings.timezone == "UTC" else tenant_today(settings))
        if report_date is None
        else report_date
    )
    try:
        result = calculate_customer_risk(
            access,
            customer_id,
            resolved_report_date,
            fallback_default_settings=True,
        )
    except RiskCustomerNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except RiskDateRangeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except (RiskDataIntegrityError, ReceivablesValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Stored customer data or risk settings failed validation.",
        ) from exc

    return _live_response(
        tenant_id=access.tenant_id,
        customer_id=customer_id,
        result=result,
        max_points_by_factor=max_points,
    )


@router.post(
    "/{customer_id}/risk/recalculate",
    response_model=RiskScoreResponse,
    summary="Calculate and save a customer risk score",
)
def recalculate_customer_risk(
    customer_id: UUID,
    report_date: date,
    current_user: AuthenticatedUser = Depends(
        require_roles(Role.OWNER, Role.FINANCE_MANAGER)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> RiskScoreResponse:
    get_accessible_customer(access, current_user, customer_id)
    try:
        settings = load_tenant_settings(access, fallback_default=False)
        result = calculate_customer_risk(access, customer_id, report_date)
    except RiskCustomerNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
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
    except (RiskDataIntegrityError, ReceivablesValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Stored customer data or risk settings failed validation.",
        ) from exc

    try:
        record = access.insert(
            RiskScore,
            {
                "customer_id": customer_id,
                "score": result.score,
                "level": result.level,
                "factors": _factor_data(result),
            },
        )
        db.commit()
        db.refresh(record)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Risk score could not be saved.",
        ) from exc
    return _response(record, _factor_max_points(settings))
