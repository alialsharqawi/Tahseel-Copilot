from __future__ import annotations

from uuid import uuid4

from db.models import AgentRun, AuditLog
from services.tool_logging import (
    ACTION_POST_CHECK,
    ACTION_TOOL_CALL,
    ACTION_TOOL_CALL_REJECTED,
    log_post_check,
    log_tool_call,
    tool_call_record,
)
from services.tool_registry import REJECT_UNKNOWN_TOOL, ToolOutcome


class FakeAccess:
    def __init__(self) -> None:
        self.inserted: list[tuple] = []

    def insert(self, model, values):  # noqa: ANN001
        self.inserted.append((model, dict(values)))
        return values


def _agent_run() -> AgentRun:
    return AgentRun(
        id=uuid4(),
        tenant_id=uuid4(),
        user_id=uuid4(),
        run_type="agent",
        input={"question": "q"},
        output=None,
        tools_used=[],
        status="running",
    )


def _outcome(success: bool = True, rejected: str | None = None) -> ToolOutcome:
    return ToolOutcome(
        success=success,
        schema_valid_input=True,
        schema_valid_output=success,
        result={"outstanding": 420000} if success else None,
        error=None if success else "Unknown tool",
        rejected_reason=rejected,
        tool_call_id="call-1",
        tool_name="fake_lookup",
    )


def test_tool_call_record_is_minimal_no_raw_args_or_results() -> None:
    record = tool_call_record(_outcome(), uuid4())
    assert set(record) <= {
        "tool_call_id",
        "tool_name",
        "agent_run_id",
        "success",
        "schema_valid_input",
        "schema_valid_output",
        "rejected_reason",
    }
    assert "420000" not in repr(record)
    assert "result" not in record and "arguments" not in record


def test_every_tool_call_logged_to_tools_used_and_append_only_audit() -> None:
    access = FakeAccess()
    run = _agent_run()
    user_id = uuid4()
    log_tool_call(
        access,
        user_id=user_id,
        agent_run=run,
        outcome=_outcome(),
        result_refs=["/outstanding"],
    )
    log_tool_call(
        access,
        user_id=user_id,
        agent_run=run,
        outcome=_outcome(success=False, rejected=REJECT_UNKNOWN_TOOL),
    )
    assert len(run.tools_used) == 2  # every call logged
    audit_rows = [v for m, v in access.inserted if m is AuditLog]
    assert len(audit_rows) == 2
    assert audit_rows[0]["action"] == ACTION_TOOL_CALL
    assert audit_rows[1]["action"] == ACTION_TOOL_CALL_REJECTED
    assert audit_rows[0]["entity_type"] == "agent_tool_call"
    assert audit_rows[0]["entity_id"] == "call-1"
    # no raw args/results/secrets persisted in append-only audit
    blob = repr(audit_rows)
    assert "420000" not in blob
    assert "outstanding" in blob  # source refs ok? result_refs holds pointer name
    # result_refs are pointers, not values
    assert audit_rows[0]["after"].get("result_refs") == ["/outstanding"]


def test_audit_rows_never_carry_value_text_or_hashes() -> None:
    access = FakeAccess()
    run = _agent_run()
    secret_result = {"outstanding": 420000, "note": "do not leak"}
    # raw result is not even passed into logging
    log_tool_call(
        access,
        user_id=uuid4(),
        agent_run=run,
        outcome=_outcome(),
        result_refs=["/outstanding"],
    )
    blob = repr(access.inserted)
    assert "420000" not in blob
    assert "do not leak" not in blob
    assert secret_result["outstanding"] == 420000  # untouched
    assert "hash" not in blob.lower()


def test_post_check_logging_omits_value_text() -> None:
    from services.number_check import PostCheckResult, ValueMatch

    access = FakeAccess()
    run = _agent_run()
    check = PostCheckResult(
        outcome="passed",
        checked=(
            ValueMatch(
                value="420000",
                normalized="420000",
                kind="number",
                matched=True,
                unit=None,
                source_pointer=None,
                reason=None,
            ),
        ),
        repair_attempted=False,
    )
    log_post_check(
        access, user_id=uuid4(), agent_run=run, action=ACTION_POST_CHECK, check=check
    )
    model, values = access.inserted[0]
    assert model is AuditLog
    assert values["action"] == ACTION_POST_CHECK
    blob = repr(values)
    assert "420000" not in blob  # no raw extracted value persisted
    assert values["after"]["outcome"] == "passed"
