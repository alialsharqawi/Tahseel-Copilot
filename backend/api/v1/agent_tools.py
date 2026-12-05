from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from api.v1.schemas import (
    CustomerAgentToolAnswerResponse,
    CustomerAgentToolQuestionRequest,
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
from services.domain_tools import register_domain_tools
from services.llm_client import LLMClient, LLMConfigurationError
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
    get_accessible_customer(access, current_user, customer_id)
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
