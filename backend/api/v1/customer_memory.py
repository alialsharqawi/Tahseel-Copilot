from __future__ import annotations

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from api.v1.schemas import (
    CallResultCreateRequest,
    CustomerAgentAnswerResponse,
    CustomerAgentQuestionRequest,
    CustomerNoteCreateRequest,
    CustomerNoteResponse,
    MemoryRecallRequest,
    MemoryRecallResponse,
    PromiseCreateRequest,
    PromiseResponse,
)
from auth.dependencies import (
    AuthenticatedUser,
    get_accessible_customer,
    get_current_user,
    get_tenant_access,
    require_permission,
)
from auth.permissions import Permission
from db.models import CustomerNote, PromiseToPay
from db.session import get_db
from db.tenant_access import TenantScopedDataAccess
from services.customer_memory import (
    CustomerMemoryAmbiguityError,
    CustomerMemoryService,
)
from services.embeddings import (
    EmbeddingError,
    MultilingualEmbeddingService,
    get_embedding_service,
)
from services.financial_loader import resolve_user_names
from services.memory_retrieval import recall_memory
from services.agent_orchestrator import run_agent
from services.llm_client import LLMClient, LLMConfigurationError
from services.memory_tool import register_memory_tool
from services.tool_registry import ToolRegistry

router = APIRouter(prefix="/customers", tags=["customer-memory"])


def _memory_service(
    access: TenantScopedDataAccess,
    db: Session,
    embeddings: MultilingualEmbeddingService | None = None,
) -> CustomerMemoryService:
    return CustomerMemoryService(access, db, embeddings)


@router.post("/{customer_id}/notes", response_model=CustomerNoteResponse)
def create_note(
    customer_id: UUID,
    payload: CustomerNoteCreateRequest,
    current_user: AuthenticatedUser = Depends(
        require_permission(Permission.RECORD_CUSTOMER_MEMORY)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
    embeddings: MultilingualEmbeddingService = Depends(get_embedding_service),
) -> CustomerNoteResponse:
    get_accessible_customer(access, current_user, customer_id)
    try:
        record = _memory_service(access, db, embeddings).create_note(
            customer_id=customer_id,
            actor_id=current_user.id,
            text=payload.text,
            note_type="collector",
        )
        db.commit()
        db.refresh(record)
    except EmbeddingError as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="The customer note could not be embedded and was not saved.",
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="The customer memory entry could not be created.",
        ) from exc
    return CustomerNoteResponse.model_validate(record).model_copy(
        update={"author_name": current_user.name}
    )


@router.get("/{customer_id}/notes", response_model=list[CustomerNoteResponse])
def list_notes(
    customer_id: UUID,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> list[CustomerNoteResponse]:
    get_accessible_customer(access, current_user, customer_id)
    records = _memory_service(access, db).list_notes(customer_id)
    author_names = resolve_user_names(access, (record.author_id for record in records))
    return [
        CustomerNoteResponse.model_validate(record).model_copy(
            update={"author_name": author_names.get(record.author_id)}
        )
        for record in records
    ]


@router.post(
    "/{customer_id}/call-results",
    response_model=CustomerNoteResponse,
)
def create_call_result(
    customer_id: UUID,
    payload: CallResultCreateRequest,
    current_user: AuthenticatedUser = Depends(
        require_permission(Permission.RECORD_CUSTOMER_MEMORY)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
    embeddings: MultilingualEmbeddingService = Depends(get_embedding_service),
) -> CustomerNoteResponse:
    get_accessible_customer(access, current_user, customer_id)
    try:
        record = _memory_service(access, db, embeddings).create_note(
            customer_id=customer_id,
            actor_id=current_user.id,
            text=payload.text,
            note_type="call_outcome",
        )
        db.commit()
        db.refresh(record)
    except EmbeddingError as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="The call result could not be embedded and was not saved.",
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="The call result could not be created.",
        ) from exc
    return CustomerNoteResponse.model_validate(record).model_copy(
        update={"author_name": current_user.name}
    )


@router.post(
    "/{customer_id}/recall",
    response_model=MemoryRecallResponse,
)
def recall_customer_memory(
    customer_id: UUID,
    payload: MemoryRecallRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    embeddings: MultilingualEmbeddingService = Depends(get_embedding_service),
) -> MemoryRecallResponse:
    get_accessible_customer(access, current_user, customer_id)
    try:
        result = recall_memory(payload.query, customer_id, access, embeddings)
    except EmbeddingError as exc:
        raise HTTPException(
            status_code=503,
            detail="Customer memory search is temporarily unavailable.",
        ) from exc
    return MemoryRecallResponse.model_validate(result.to_dict())


@router.post(
    "/{customer_id}/agent/ask",
    response_model=CustomerAgentAnswerResponse,
)
async def ask_agent_about_customer_memory(
    customer_id: UUID,
    payload: CustomerAgentQuestionRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
    embeddings: MultilingualEmbeddingService = Depends(get_embedding_service),
) -> CustomerAgentAnswerResponse:
    customer = get_accessible_customer(access, current_user, customer_id)
    registry = ToolRegistry()
    register_memory_tool(registry, embeddings, allowed_customer_id=customer_id)
    try:
        async with LLMClient() as llm:
            result = await run_agent(
                llm=llm,
                registry=registry,
                access=access,
                user=current_user,
                question=payload.query,
                language=payload.language,
                customer_id=customer_id,
                customer_name=getattr(customer, "name", None),
                required_tool_name="recall_memory",
                required_tool_customer_id=customer_id,
            )
        db.commit()
    except LLMConfigurationError as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="The customer memory assistant is not configured.",
        ) from exc
    except EmbeddingError as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Customer memory search is temporarily unavailable.",
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="The customer memory answer could not be saved.",
        ) from exc
    return CustomerAgentAnswerResponse(
        answer=result.answer,
        status=result.status,
        agent_run_id=result.agent_run_id,
        memories_used=result.memories_used,
    )


@router.get(
    "/{customer_id}/call-results",
    response_model=list[CustomerNoteResponse],
)
def list_call_results(
    customer_id: UUID,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> list[CustomerNoteResponse]:
    get_accessible_customer(access, current_user, customer_id)
    records = access.list(
        CustomerNote,
        CustomerNote.customer_id == customer_id,
        CustomerNote.note_type == "call_outcome",
    )
    author_names = resolve_user_names(access, (record.author_id for record in records))
    return [
        CustomerNoteResponse.model_validate(record).model_copy(
            update={"author_name": author_names.get(record.author_id)}
        )
        for record in records
    ]


@router.post("/{customer_id}/promises", response_model=PromiseResponse)
def create_promise(
    customer_id: UUID,
    payload: PromiseCreateRequest,
    current_user: AuthenticatedUser = Depends(
        require_permission(Permission.RECORD_CUSTOMER_MEMORY)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> PromiseResponse:
    get_accessible_customer(access, current_user, customer_id)
    try:
        record = _memory_service(access, db).create_promise(
            customer_id=customer_id,
            invoice_id=payload.invoice_id,
            promised_amount=payload.promised_amount,
            promise_date=payload.promise_date,
            actor_id=current_user.id,
        )
        db.commit()
        db.refresh(record)
    except CustomerMemoryAmbiguityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except IntegrityError as exc:
        db.rollback()
        constraint_name = getattr(
            getattr(exc.orig, "diag", None), "constraint_name", ""
        )
        if constraint_name == "uq_promises_to_pay_tenant_invoice_active":
            raise HTTPException(
                status_code=409,
                detail="An active promise already exists for this invoice.",
            ) from exc
        raise HTTPException(
            status_code=409,
            detail="The payment promise conflicts with existing records.",
        ) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="The payment promise could not be created.",
        ) from exc
    return PromiseResponse.model_validate(record).model_copy(
        update={"recorded_by_name": current_user.name}
    )


@router.get("/{customer_id}/promises", response_model=list[PromiseResponse])
def list_promises(
    customer_id: UUID,
    report_date: date | None = None,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> list[PromiseResponse]:
    get_accessible_customer(access, current_user, customer_id)
    try:
        records = _memory_service(access, db).list_promises(
            customer_id,
            reference_date=report_date,
        )
    except CustomerMemoryAmbiguityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    recorder_names = resolve_user_names(
        access,
        (view.promise.recorded_by for view in records),
    )
    return [
        PromiseResponse.model_validate(view.promise).model_copy(
            update={
                "status": view.status,
                "resolved_at": view.resolved_at,
                "recorded_by_name": recorder_names.get(view.promise.recorded_by),
            }
        )
        for view in records
    ]


@router.delete(
    "/{customer_id}/notes/{entry_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def soft_delete_note(
    customer_id: UUID,
    entry_id: UUID,
    current_user: AuthenticatedUser = Depends(
        require_permission(Permission.SOFT_DELETE_MEMORY)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> None:
    get_accessible_customer(access, current_user, customer_id)
    record = access.get(CustomerNote, entry_id)
    if (
        record is None
        or record.customer_id != customer_id
        or record.note_type == "call_outcome"
    ):
        raise HTTPException(status_code=404, detail="Customer note not found.")
    try:
        deleted = _memory_service(access, db).soft_delete(
            actor_id=current_user.id,
            model=CustomerNote,
            record_id=entry_id,
            entity_type="note",
        )
        if not deleted:
            raise HTTPException(status_code=404, detail="Customer note not found.")
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="The customer memory entry could not be deleted.",
        ) from exc


@router.delete(
    "/{customer_id}/call-results/{entry_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def soft_delete_call_result(
    customer_id: UUID,
    entry_id: UUID,
    current_user: AuthenticatedUser = Depends(
        require_permission(Permission.SOFT_DELETE_MEMORY)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> None:
    get_accessible_customer(access, current_user, customer_id)
    record = access.get(CustomerNote, entry_id)
    if (
        record is None
        or record.customer_id != customer_id
        or record.note_type != "call_outcome"
    ):
        raise HTTPException(status_code=404, detail="Call result not found.")
    try:
        deleted = _memory_service(access, db).soft_delete(
            actor_id=current_user.id,
            model=CustomerNote,
            record_id=entry_id,
            entity_type="call_outcome",
        )
        if not deleted:
            raise HTTPException(status_code=404, detail="Call result not found.")
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="The call result could not be deleted.",
        ) from exc


@router.delete(
    "/{customer_id}/promises/{entry_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def soft_delete_promise(
    customer_id: UUID,
    entry_id: UUID,
    current_user: AuthenticatedUser = Depends(
        require_permission(Permission.SOFT_DELETE_MEMORY)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> None:
    get_accessible_customer(access, current_user, customer_id)
    record = access.get(PromiseToPay, entry_id)
    if record is None or record.customer_id != customer_id:
        raise HTTPException(status_code=404, detail="Payment promise not found.")
    try:
        deleted = _memory_service(access, db).soft_delete(
            actor_id=current_user.id,
            model=PromiseToPay,
            record_id=entry_id,
            entity_type="promise",
        )
        if not deleted:
            raise HTTPException(status_code=404, detail="Payment promise not found.")
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="The payment promise could not be deleted.",
        ) from exc
