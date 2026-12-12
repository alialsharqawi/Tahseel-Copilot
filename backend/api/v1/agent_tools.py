from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from api.v1.schemas import (
    ConversationDetailResponse,
    ConversationMessageResponse,
    ConversationSummaryResponse,
    CopilotAskRequest,
    CopilotAskResponse,
    CustomerAgentToolAnswerResponse,
    CustomerAgentToolQuestionRequest,
    PolicyCitationResponse,
)
from auth.dependencies import (
    AuthenticatedUser,
    get_accessible_customer,
    get_current_user,
    get_tenant_access,
)
from db.session import get_db
from db.tenant_access import TenantScopedDataAccess
from services.agent_orchestrator import run_agent
from services.conversations import (
    ConversationNotFoundError,
    get_customer_conversation_detail,
    get_or_create_conversation,
    list_customer_conversations,
    load_conversation_context,
    record_turn,
)
from services.domain_tools import register_domain_tools
from services.embeddings import (
    EmbeddingError,
    MultilingualEmbeddingService,
    get_embedding_service,
)
from services.financial_loader import load_tenant_settings, tenant_today, utc_today
from services.llm_client import LLMClient, LLMConfigurationError
from services.memory_tool import register_memory_tool
from services.policy_retrieval import register_policy_tool
from services.tool_registry import ToolRegistry

router = APIRouter(prefix="/customers", tags=["agent-tools"])


@router.post(
    "/{customer_id}/agent/tools/ask",
    response_model=CustomerAgentToolAnswerResponse,
)
async def ask_agent_with_customer_tools(
    customer_id: UUID,
    payload: CustomerAgentToolQuestionRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> CustomerAgentToolAnswerResponse:
    customer = get_accessible_customer(access, current_user, customer_id)
    registry = ToolRegistry()
    register_domain_tools(registry, allowed_customer_id=customer_id)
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
                trusted_report_date=payload.report_date,
            )
        db.commit()
    except LLMConfigurationError as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="The customer financial assistant is not configured.",
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="The customer financial answer could not be saved.",
        ) from exc
    return CustomerAgentToolAnswerResponse(
        answer=result.answer,
        status=result.status,
        agent_run_id=result.agent_run_id,
    )


@router.post(
    "/{customer_id}/copilot/ask",
    response_model=CopilotAskResponse,
    summary="Unified customer copilot with financial, policy, and memory tools",
)
async def ask_customer_copilot(
    customer_id: UUID,
    payload: CopilotAskRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
    embeddings: MultilingualEmbeddingService = Depends(get_embedding_service),
) -> CopilotAskResponse:
    customer = get_accessible_customer(access, current_user, customer_id)
    if payload.report_date is not None:
        effective_report_date = payload.report_date
    else:
        settings = load_tenant_settings(access, fallback_default=True)
        effective_report_date = (
            utc_today() if settings.timezone == "UTC" else tenant_today(settings)
        )

    try:
        conversation = get_or_create_conversation(
            access,
            current_user,
            customer_id,
            conversation_id=payload.conversation_id,
        )
        conversation_history = load_conversation_context(access, conversation.id)

        registry = ToolRegistry()
        register_domain_tools(registry, allowed_customer_id=customer_id)
        register_policy_tool(
            registry,
            embeddings,
            allowed_customer_id=customer_id,
            default_as_of=effective_report_date,
        )
        register_memory_tool(
            registry,
            embeddings,
            allowed_customer_id=customer_id,
        )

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
                trusted_report_date=effective_report_date,
                conversation_history=conversation_history or None,
            )
        record_turn(
            access,
            conversation.id,
            user_text=payload.query,
            assistant_text=result.answer,
            agent_run_id=result.agent_run_id,
        )
        db.commit()
    except ConversationNotFoundError as exc:
        db.rollback()
        raise HTTPException(
            status_code=404,
            detail="Conversation not found.",
        ) from exc
    except LLMConfigurationError as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="The customer copilot is not configured.",
        ) from exc
    except EmbeddingError as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Policy and memory search is temporarily unavailable.",
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="The copilot answer could not be saved.",
        ) from exc

    tools_used = list(
        dict.fromkeys(
            entry["tool_name"]
            for entry in result.tool_calls
            if isinstance(entry, dict)
            and isinstance(entry.get("tool_name"), str)
            and entry["tool_name"]
        )
    )
    return CopilotAskResponse(
        answer=result.answer,
        status=result.status,
        agent_run_id=result.agent_run_id,
        conversation_id=conversation.id,
        tools_used=tools_used,
        policy_citations=[
            PolicyCitationResponse(
                document=citation["document"],
                section=citation.get("section"),
                page=citation.get("page"),
            )
            for citation in result.policy_citations
        ],
        memories_used=result.memories_used,
        requires_human_review=result.requires_human_review,
        no_relevant_policy_found=result.no_relevant_policy_found,
    )


@router.get(
    "/{customer_id}/copilot/conversations",
    response_model=list[ConversationSummaryResponse],
    summary="List copilot conversation threads owned by the current user for a customer",
)
def list_copilot_conversations(
    customer_id: UUID,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> list[ConversationSummaryResponse]:
    get_accessible_customer(access, current_user, customer_id)
    rows = list_customer_conversations(access, current_user, customer_id)
    return [
        ConversationSummaryResponse(
            id=conversation.id,
            customer_id=conversation.customer_id,
            created_at=conversation.created_at,
            message_count=message_count,
            last_message_preview=preview,
        )
        for conversation, message_count, preview in rows
    ]


@router.get(
    "/{customer_id}/copilot/conversations/{conversation_id}",
    response_model=ConversationDetailResponse,
    summary="Load messages for one user-owned copilot conversation",
)
def get_copilot_conversation(
    customer_id: UUID,
    conversation_id: UUID,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> ConversationDetailResponse:
    get_accessible_customer(access, current_user, customer_id)
    try:
        conversation, messages = get_customer_conversation_detail(
            access,
            current_user,
            customer_id,
            conversation_id,
        )
    except ConversationNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found.",
        ) from exc

    return ConversationDetailResponse(
        id=conversation.id,
        customer_id=conversation.customer_id,
        created_at=conversation.created_at,
        messages=[ConversationMessageResponse.model_validate(msg) for msg in messages],
    )
