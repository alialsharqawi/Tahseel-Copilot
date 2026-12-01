"""Append-only tool-call + checker audit logging for T-043 (FR-27, D48).

Every tool call is logged. Records are minimal: no raw arguments, no raw tool
results, no duplicate full retrieved documents, no customer-sensitive payloads,
no secrets, no hashing. `agent_runs.tools_used` mirrors the same minimal
records; append-only `audit_logs` rows use existing columns only. `agent_runs`
output may contain the final answer; there is no separate raw-number ledger.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

from db.models import AgentRun, AuditLog
from db.tenant_access import TenantScopedDataAccess

if TYPE_CHECKING:
    from services.number_check import PostCheckResult
    from services.tool_registry import ToolOutcome

ACTION_TOOL_CALL = "agent.tool_call"
ACTION_TOOL_CALL_REJECTED = "agent.tool_call.rejected"
ACTION_POST_CHECK = "agent.post_check"
ACTION_POST_CHECK_REPAIR = "agent.post_check.repair"
ACTION_POST_CHECK_FAILED = "agent.post_check.failed"
ACTION_TOOL_LIMIT_EXCEEDED = "agent.tool_limit_exceeded"

ENTITY_TOOL_CALL = "agent_tool_call"
ENTITY_AGENT_RUN = "agent_run"


def tool_call_record(outcome: ToolOutcome, agent_run_id: UUID) -> dict[str, Any]:
    """Minimal per-call record; no raw args/results/secrets; no value text."""
    return {
        "tool_call_id": outcome.tool_call_id,
        "tool_name": outcome.tool_name,
        "agent_run_id": str(agent_run_id),
        "success": outcome.success,
        "schema_valid_input": outcome.schema_valid_input,
        "schema_valid_output": outcome.schema_valid_output,
        "rejected_reason": outcome.rejected_reason,
    }


def log_tool_call(
    access: TenantScopedDataAccess,
    *,
    user_id: UUID,
    agent_run: AgentRun,
    outcome: ToolOutcome,
    result_refs: list[str] | None = None,
) -> dict[str, Any]:
    """Record one tool call in agent_runs.tools_used + append-only audit_logs."""
    record = tool_call_record(outcome, agent_run.id)
    if result_refs:
        # source pointers only; no raw values
        record["result_refs"] = sorted(set(result_refs))
    tools_used = list(agent_run.tools_used or [])
    tools_used.append(record)
    agent_run.tools_used = tools_used
    access.insert(
        AuditLog,
        {
            "user_id": user_id,
            "action": ACTION_TOOL_CALL
            if outcome.success
            else ACTION_TOOL_CALL_REJECTED,
            "entity_type": ENTITY_TOOL_CALL,
            "entity_id": outcome.tool_call_id,
            "before": None,
            "after": record,
        },
    )
    return record


def log_post_check(
    access: TenantScopedDataAccess,
    *,
    user_id: UUID,
    agent_run: AgentRun,
    action: str,
    check: PostCheckResult,
) -> None:
    """Record checker outcome + source references; never value text (D48)."""
    after = {
        "agent_run_id": str(agent_run.id),
        **check.persistable(),
    }
    access.insert(
        AuditLog,
        {
            "user_id": user_id,
            "action": action,
            "entity_type": ENTITY_AGENT_RUN,
            "entity_id": str(agent_run.id),
            "before": None,
            "after": after,
        },
    )


def log_tool_limit_exceeded(
    access: TenantScopedDataAccess,
    *,
    user_id: UUID,
    agent_run: AgentRun,
    tool_invocations: int,
) -> None:
    """Append-only termination record for the tool-invocation cap; no raw data."""
    access.insert(
        AuditLog,
        {
            "user_id": user_id,
            "action": ACTION_TOOL_LIMIT_EXCEEDED,
            "entity_type": ENTITY_AGENT_RUN,
            "entity_id": str(agent_run.id),
            "before": None,
            "after": {
                "agent_run_id": str(agent_run.id),
                "status": "tool_limit_exceeded",
                "tool_invocations": tool_invocations,
            },
        },
    )
