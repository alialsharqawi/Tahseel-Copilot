from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from api.v1.schemas import (
    RecommendationApproveRequest,
    RecommendationDraftResponse,
    RecommendationRejectRequest,
    RecommendationResponse,
)
from auth.dependencies import (
    AuthenticatedUser,
    get_current_user,
    get_tenant_access,
)
from db.models import DraftVersion, Recommendation
from db.session import get_db
from db.tenant_access import TenantScopedDataAccess
from services.recommendations import (
    RecommendationDecisionConflictError,
    RecommendationDraftUnavailableError,
    RecommendationService,
    RecommendationUnavailableError,
    RecommendationValidationError,
)

router = APIRouter(prefix="/collection", tags=["recommendations"])


def _service(
    access: TenantScopedDataAccess,
    db: Session,
) -> RecommendationService:
    return RecommendationService(access, db)


def _response(
    recommendation: Recommendation,
    drafts: list[DraftVersion],
) -> RecommendationResponse:
    return RecommendationResponse(
        id=recommendation.id,
        tenant_id=recommendation.tenant_id,
        customer_id=recommendation.customer_id,
        agent_run_id=recommendation.agent_run_id,
        action=recommendation.action,
        reasons=recommendation.reasons,
        citations=recommendation.citations,
        requires_manager_review=recommendation.requires_manager_review,
        status=recommendation.status,
        decided_by=recommendation.decided_by,
        decided_at=recommendation.decided_at,
        decision_reason=recommendation.decision_reason,
        created_at=recommendation.created_at,
        drafts=[RecommendationDraftResponse.model_validate(draft) for draft in drafts],
    )


def _responses(
    recommendations: list[Recommendation],
    access: TenantScopedDataAccess,
) -> list[RecommendationResponse]:
    if not recommendations:
        return []
    recommendation_ids = [record.id for record in recommendations]
    drafts = access.list(
        DraftVersion,
        DraftVersion.recommendation_id.in_(recommendation_ids),
        order_by=DraftVersion.created_at.desc(),
    )
    drafts_by_recommendation: dict[UUID, list[DraftVersion]] = {}
    for draft in drafts:
        drafts_by_recommendation.setdefault(draft.recommendation_id, []).append(draft)
    return [
        _response(record, drafts_by_recommendation.get(record.id, []))
        for record in recommendations
    ]


def _commit_response(
    record: Recommendation,
    access: TenantScopedDataAccess,
    db: Session,
) -> RecommendationResponse:
    try:
        response = _responses([record], access)[0]
        db.commit()
    except (SQLAlchemyError, ValidationError) as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The recommendation decision could not be saved.",
        ) from exc
    return response


@router.get("/recommendations", response_model=list[RecommendationResponse])
def list_recommendations(
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> list[RecommendationResponse]:
    records = _service(access, db).list_recommendations(
        current_user=current_user,
    )
    return _responses(records, access)


@router.post(
    "/recommendations/{recommendation_id}/approve",
    response_model=RecommendationResponse,
)
def approve_recommendation(
    recommendation_id: UUID,
    payload: RecommendationApproveRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> RecommendationResponse:
    try:
        record = _service(access, db).approve_recommendation(
            recommendation_id=recommendation_id,
            current_user=current_user,
            edited_text=payload.edited_text,
            reason=payload.reason,
        )
    except RecommendationUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except RecommendationDecisionConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except RecommendationDraftUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except RecommendationValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The recommendation decision could not be saved.",
        ) from exc

    return _commit_response(record, access, db)


@router.post(
    "/recommendations/{recommendation_id}/reject",
    response_model=RecommendationResponse,
)
def reject_recommendation(
    recommendation_id: UUID,
    payload: RecommendationRejectRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> RecommendationResponse:
    try:
        record = _service(access, db).reject_recommendation(
            recommendation_id=recommendation_id,
            current_user=current_user,
            reason=payload.reason,
        )
    except RecommendationUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except RecommendationDecisionConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except RecommendationValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The recommendation decision could not be saved.",
        ) from exc

    return _commit_response(record, access, db)
