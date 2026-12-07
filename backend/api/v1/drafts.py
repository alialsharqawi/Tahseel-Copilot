from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from api.v1.schemas import DraftGenerationRequest, DraftGenerationResponse
from auth.dependencies import (
    AuthenticatedUser,
    get_accessible_customer,
    get_current_user,
    get_tenant_access,
)
from db.session import get_db
from db.tenant_access import TenantScopedDataAccess
from services.draft_generator import (
    DraftConfigurationError,
    DraftContentError,
    DraftFinancialDataError,
    DraftInvoiceNotFoundError,
    DraftPermissionError,
    DraftUnavailableError,
    generate_customer_draft,
)
from services.embeddings import (
    EmbeddingError,
    MultilingualEmbeddingService,
    get_embedding_service,
)
from services.llm_client import LLMClient, LLMConfigurationError, LLMRequestError

router = APIRouter(prefix="/customers", tags=["drafts"])


@router.post(
    "/{customer_id}/drafts",
    response_model=DraftGenerationResponse,
    summary="Generate an Arabic collection draft",
)
async def generate_draft(
    customer_id: UUID,
    payload: DraftGenerationRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
    embeddings: MultilingualEmbeddingService = Depends(get_embedding_service),
) -> DraftGenerationResponse:
    customer = get_accessible_customer(access, user, customer_id)
    try:
        async with LLMClient() as llm:
            result = await generate_customer_draft(
                llm=llm,
                embeddings=embeddings,
                access=access,
                user=user,
                customer=customer,
                invoice_id=payload.invoice_id,
                requested_tone=payload.tone,
                override_reminder_cap=payload.override_reminder_cap,
            )
        db.commit()
    except DraftContentError as exc:
        _commit_failed_run(db)
        raise HTTPException(
            status_code=502,
            detail="The draft provider returned content that could not be verified.",
        ) from exc
    except DraftConfigurationError as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail=str(exc),
        ) from exc
    except LLMConfigurationError as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Draft generation is not configured.",
        ) from exc
    except EmbeddingError as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Tenant policy context is temporarily unavailable.",
        ) from exc
    except LLMRequestError as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Draft generation is temporarily unavailable.",
        ) from exc
    except DraftInvoiceNotFoundError as exc:
        db.rollback()
        raise HTTPException(
            status_code=404,
            detail="Invoice not found for this customer.",
        ) from exc
    except DraftUnavailableError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except DraftPermissionError as exc:
        db.rollback()
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DraftFinancialDataError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Customer receivables data could not be validated.",
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="The draft run could not be saved.",
        ) from exc

    return DraftGenerationResponse(
        customer_id=result.customer_id,
        invoice_id=result.invoice_id,
        invoice_number=result.invoice_number,
        tone=result.tone,
        tone_source=result.tone_source,
        draft=result.draft,
        balance=result.balance,
        due_date=result.due_date,
        days_overdue=result.days_overdue,
        report_date=result.report_date,
        policy_citations=[
            {
                "document": citation.document,
                "section": citation.section,
                "page": citation.page,
            }
            for citation in result.policy_citations
        ],
        policy_review_required=result.policy_review_required,
        agent_run_id=result.agent_run_id,
        reminder_cap_reached=result.reminder_cap_reached,
        reminder_cap_overridden=result.reminder_cap_overridden,
    )


def _commit_failed_run(db: Session) -> None:
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="The failed draft run could not be saved.",
        ) from exc
