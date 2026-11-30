from __future__ import annotations

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import ValidationError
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
from core.receivables import ReceivablesValidationError
from core.risk import RiskScoreResult
from db.models import RiskScore
from db.session import get_db
from db.tenant_access import TenantScopedDataAccess
from services.risk import (
    RiskConfigurationNotFound,
    RiskCustomerNotFound,
    RiskDataIntegrityError,
    calculate_customer_risk,
)

router = APIRouter(prefix="/customers", tags=["risk"])


def _response(record: RiskScore) -> RiskScoreResponse:
    return RiskScoreResponse(
        id=record.id,
        tenant_id=record.tenant_id,
        customer_id=record.customer_id,
        score=record.score,
        level=record.level,
        factors=[
            RiskFactorResponse(factor=name, **factor)
            for name, factor in record.factors.items()
        ],
        calculated_at=record.calculated_at,
    )


def _factor_data(result: RiskScoreResult) -> dict[str, dict[str, int | str]]:
    return {
        factor.factor: {"points": factor.points, "detail": factor.detail}
        for factor in result.factors
    }


@router.get(
    "/{customer_id}/risk",
    response_model=RiskScoreResponse,
    summary="Get the latest customer risk score",
)
def get_customer_risk(
    customer_id: UUID,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> RiskScoreResponse:
    get_accessible_customer(access, current_user, customer_id)
    records = access.list(RiskScore, RiskScore.customer_id == customer_id)
    if not records:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Risk score has not been calculated for this customer.",
        )
    return _response(max(records, key=lambda record: record.calculated_at))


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
    except (RiskDataIntegrityError, ReceivablesValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Stored customer data or risk settings failed validation.",
        ) from exc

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
    return _response(record)
