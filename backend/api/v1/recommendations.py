from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, status
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from api.v1.schemas import (
    RecommendationApproveRequest,
    RecommendationDraftResponse,
    RecommendationGenerateRequest,
    RecommendationRejectRequest,
    RecommendationResponse,
)
from auth.dependencies import (
    AuthenticatedUser,
    get_current_user,
    get_tenant_access,
)
from db.models import AgentRun, DraftVersion, Recommendation
from db.session import get_db
from db.tenant_access import TenantScopedDataAccess
from services.draft_guardrails import check_reminder_cap
from services.embeddings import MultilingualEmbeddingService, get_embedding_service
from services.recommendations import (
    RecommendationDecisionConflictError,
    RecommendationDraftUnavailableError,
    RecommendationService,
    RecommendationUnavailableError,
    RecommendationValidationError,
)

router = APIRouter(prefix="/collection", tags=["recommendations"])
customer_router = APIRouter(prefix="/customers", tags=["recommendations"])


def _service(
    access: TenantScopedDataAccess,
    db: Session,
) -> RecommendationService:
    return RecommendationService(access, db)


def _response(
    recommendation: Recommendation,
    drafts: list[DraftVersion],
    agent_run: AgentRun | None = None,
    live_reminder_cap_reached: bool | None = None,
) -> RecommendationResponse:
    run_output = (
        agent_run.output
        if agent_run is not None and isinstance(agent_run.output, dict)
        else {}
    )
    raw_passages = run_output.get("policy_passages")
    raw_memories = run_output.get("memories_used")
    reminder_cap_reached = (
        run_output["reminder_cap_reached"]
        if isinstance(run_output.get("reminder_cap_reached"), bool)
        else live_reminder_cap_reached
    )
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
        policy_passages=raw_passages if isinstance(raw_passages, list) else [],
        memories_used=raw_memories if isinstance(raw_memories, list) else [],
        no_relevant_policy_found=(
            run_output["no_relevant_policy_found"]
            if isinstance(run_output.get("no_relevant_policy_found"), bool)
            else None
        ),
        conflicting_policies=(
            run_output["conflicting_policies"]
            if isinstance(run_output.get("conflicting_policies"), bool)
            else None
        ),
        has_disputed_invoices=(
            run_output["has_disputed_invoices"]
            if isinstance(run_output.get("has_disputed_invoices"), bool)
            else None
        ),
        reminder_cap_reached=reminder_cap_reached,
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

    run_ids = list(dict.fromkeys(record.agent_run_id for record in recommendations))
    runs = access.list(AgentRun, AgentRun.id.in_(run_ids)) if run_ids else []
    runs_by_id = {run.id: run for run in runs}

    live_cap_cache: dict[UUID, bool | None] = {}
    responses: list[RecommendationResponse] = []
    for record in recommendations:
        run = runs_by_id.get(record.agent_run_id)
        run_output = (
            run.output if run is not None and isinstance(run.output, dict) else {}
        )
        live_cap: bool | None = None
        if not isinstance(run_output.get("reminder_cap_reached"), bool):
            if record.customer_id not in live_cap_cache:
                cap_status = check_reminder_cap(access, record.customer_id)
                live_cap_cache[record.customer_id] = (
                    cap_status.cap_reached if cap_status.cap is not None else None
                )
            live_cap = live_cap_cache[record.customer_id]
        responses.append(
            _response(
                record,
                drafts_by_recommendation.get(record.id, []),
                run,
                live_cap,
            )
        )
    return responses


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


@customer_router.post(
    "/{customer_id}/recommendations/generate",
    response_model=RecommendationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate and persist a pending recommendation for a customer",
)
async def generate_customer_recommendation(
    customer_id: UUID,
    payload: RecommendationGenerateRequest | None = Body(default=None),
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
    embeddings: MultilingualEmbeddingService = Depends(get_embedding_service),
) -> RecommendationResponse:
    request = payload or RecommendationGenerateRequest()
    try:
        record = await _service(access, db).generate_recommendation(
            current_user=current_user,
            customer_id=customer_id,
            embeddings=embeddings,
            report_date=request.report_date,
            include_draft=request.include_draft,
            requested_tone=request.tone,
            invoice_id=request.invoice_id,
        )
    except RecommendationUnavailableError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except RecommendationValidationError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The recommendation could not be generated.",
        ) from exc

    return _commit_response(record, access, db)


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
