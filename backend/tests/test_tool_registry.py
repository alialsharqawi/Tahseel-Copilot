from __future__ import annotations

import asyncio
import json
from uuid import uuid4

import pytest

from auth.dependencies import AuthenticatedUser
from auth.permissions import Permission, Role
from services.tool_registry import (
    REJECT_HANDLER_ERROR,
    REJECT_INVALID_INPUT,
    REJECT_INVALID_OUTPUT,
    REJECT_PERMISSION,
    REJECT_UNKNOWN_TOOL,
    Tool,
    ToolContext,
    ToolRegistry,
    validate_json_schema,
)


def _user(role: Role = Role.COLLECTOR) -> AuthenticatedUser:
    return AuthenticatedUser(
        id=uuid4(),
        tenant_id=uuid4(),
        name="Synthetic User",
        email="synthetic@example.synthetic",
        role=role,
    )


class _FakeAccess:
    """Minimal tenant-scoped stand-in; no DB."""

    def __init__(self) -> None:
        self.tenant_id = uuid4()

    def insert(self, model, values):  # noqa: ANN001
        return values


def _context(user: AuthenticatedUser | None = None) -> ToolContext:
    return ToolContext(
        access=_FakeAccess(),  # type: ignore[arg-type]
        user=user or _user(),
        agent_run_id=uuid4(),
    )


def _fake_tool(**overrides) -> Tool:
    async def handler(args, context):  # noqa: ANN001, ANN202
        return {"ok": True, "echo": args.get("q", "")}

    values = dict(
        name="fake_lookup",
        description="Deterministic synthetic read-only tool for tests.",
        input_schema={
            "type": "object",
            "properties": {"q": {"type": "string"}},
            "required": ["q"],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {"ok": {"type": "boolean"}, "echo": {"type": "string"}},
            "required": ["ok", "echo"],
            "additionalProperties": False,
        },
        handler=handler,
        read_only=True,
        permission=None,
    )
    values.update(overrides)
    return Tool(**values)  # type: ignore[arg-type]


# ---------- schema validation ----------


def test_json_schema_subset_validation() -> None:
    schema = {
        "type": "object",
        "properties": {
            "id": {"type": "string", "format": "uuid", "minLength": 1},
            "amount": {"type": "number", "minimum": 0},
            "when": {"type": "string", "format": "date"},
        },
        "required": ["id"],
        "additionalProperties": False,
    }
    assert (
        validate_json_schema(
            schema, {"id": str(uuid4()), "amount": 1.5, "when": "2026-12-01"}
        )
        == []
    )
    assert validate_json_schema(schema, {})  # missing required
    assert validate_json_schema(schema, {"id": str(uuid4()), "extra": 1})  # additional
    assert validate_json_schema(schema, {"id": "not-a-uuid"})  # bad uuid
    assert validate_json_schema(schema, {"id": str(uuid4()), "amount": -1})  # minimum
    assert validate_json_schema(
        schema, {"id": str(uuid4()), "when": "01/12/2026"}
    )  # date fmt
    assert validate_json_schema(schema, {"id": 123})  # wrong type


# ---------- registration ----------


def test_only_read_only_tools_can_be_registered() -> None:
    registry = ToolRegistry()
    with pytest.raises(ValueError, match="read-only"):
        registry.register(_fake_tool(read_only=False))


def test_duplicate_registration_rejected() -> None:
    registry = ToolRegistry()
    registry.register(_fake_tool())
    with pytest.raises(ValueError, match="already registered"):
        registry.register(_fake_tool())


def test_openai_style_spec_emission() -> None:
    registry = ToolRegistry()
    registry.register(_fake_tool())
    specs = registry.openai_specs()
    assert specs == [
        {
            "type": "function",
            "function": {
                "name": "fake_lookup",
                "description": "Deterministic synthetic read-only tool for tests.",
                "parameters": _fake_tool().input_schema,
            },
        }
    ]
    assert registry.names() == ["fake_lookup"]


# ---------- dispatch ----------


def test_registered_tool_dispatch_success() -> None:
    registry = ToolRegistry()
    registry.register(_fake_tool())
    outcome = asyncio.run(
        registry.dispatch(
            "fake_lookup", json.dumps({"q": "x"}), _context(), tool_call_id="call-1"
        )
    )
    assert (
        outcome.success and outcome.schema_valid_input and outcome.schema_valid_output
    )
    assert outcome.provenance_eligible
    assert outcome.result == {"ok": True, "echo": "x"}


def test_unknown_tool_rejected_and_not_executed() -> None:
    called = False

    async def handler(args, context):  # noqa: ANN001, ANN202
        nonlocal called
        called = True
        return {}

    registry = ToolRegistry()
    registry.register(_fake_tool(handler=handler))
    outcome = asyncio.run(
        registry.dispatch("not_registered", {}, _context(), tool_call_id="call-1")
    )
    assert not outcome.success
    assert outcome.rejected_reason == REJECT_UNKNOWN_TOOL
    assert not called


def test_malformed_arguments_rejected() -> None:
    registry = ToolRegistry()
    registry.register(_fake_tool())
    ctx = _context()
    for raw in [
        "not json",
        json.dumps(["not", "object"]),
        json.dumps({}),
        json.dumps({"q": 1}),
        json.dumps({"q": "x", "extra": 1}),
        "null",
        "",
    ]:
        outcome = asyncio.run(
            registry.dispatch("fake_lookup", raw, ctx, tool_call_id="c")
        )
        assert not outcome.success, raw
        assert outcome.rejected_reason == REJECT_INVALID_INPUT, raw
        assert not outcome.provenance_eligible


def test_model_supplied_tenant_and_role_fields_are_ignored() -> None:
    seen = {}

    async def handler(args, context):  # noqa: ANN001, ANN202
        seen.update(args)
        return {"ok": True, "echo": "x"}

    schema = {
        "type": "object",
        "properties": {"q": {"type": "string"}},
        "required": ["q"],
        "additionalProperties": False,
    }
    registry = ToolRegistry()
    registry.register(_fake_tool(handler=handler, input_schema=schema))
    ctx = _context()
    # attempt to smuggle tenant/role; additionalProperties would reject, but
    # sanitization strips them first; context tenant is server-injected
    outcome = asyncio.run(
        registry.dispatch(
            "fake_lookup",
            {
                "q": "x",
                "tenant_id": str(uuid4()),
                "role": "OWNER",
                "user_id": str(uuid4()),
            },
            ctx,
            tool_call_id="c",
        )
    )
    assert outcome.success
    assert seen == {"q": "x"}
    assert ctx.user.role == Role.COLLECTOR


def test_permission_checked_with_existing_role_matrix() -> None:
    async def handler(args, context):  # noqa: ANN001, ANN202
        return {"ok": True, "echo": "x"}

    registry = ToolRegistry()
    registry.register(_fake_tool(handler=handler, permission=Permission.MANAGE_USERS))
    denied = asyncio.run(
        registry.dispatch(
            "fake_lookup", {"q": "x"}, _context(_user(Role.COLLECTOR)), tool_call_id="c"
        )
    )
    assert not denied.success and denied.rejected_reason == REJECT_PERMISSION
    allowed = asyncio.run(
        registry.dispatch(
            "fake_lookup", {"q": "x"}, _context(_user(Role.OWNER)), tool_call_id="c"
        )
    )
    assert allowed.success


def test_handler_error_is_caught_not_raised() -> None:
    async def handler(args, context):  # noqa: ANN001, ANN202
        raise RuntimeError("synthetic boom")

    registry = ToolRegistry()
    registry.register(_fake_tool(handler=handler))
    outcome = asyncio.run(
        registry.dispatch("fake_lookup", {"q": "x"}, _context(), tool_call_id="c")
    )
    assert not outcome.success
    assert outcome.rejected_reason == REJECT_HANDLER_ERROR
    assert "synthetic boom" not in (outcome.error or "")  # no internals leaked to model


def test_output_schema_validation_excludes_provenance() -> None:
    async def handler(args, context):  # noqa: ANN001, ANN202
        return {"unexpected": True}  # violates output_schema

    registry = ToolRegistry()
    registry.register(_fake_tool(handler=handler))
    outcome = asyncio.run(
        registry.dispatch("fake_lookup", {"q": "x"}, _context(), tool_call_id="c")
    )
    assert not outcome.success
    assert outcome.rejected_reason == REJECT_INVALID_OUTPUT
    assert not outcome.provenance_eligible


def test_non_json_serializable_output_rejected() -> None:
    async def handler(args, context):  # noqa: ANN001, ANN202
        return {"bad": object()}

    registry = ToolRegistry()
    registry.register(_fake_tool(handler=handler))
    outcome = asyncio.run(
        registry.dispatch("fake_lookup", {"q": "x"}, _context(), tool_call_id="c")
    )
    assert not outcome.success
    assert outcome.rejected_reason == REJECT_INVALID_OUTPUT


def test_non_finite_numbers_are_rejected_in_schemas_and_tool_io() -> None:
    for value in (float("nan"), float("inf"), float("-inf")):
        assert validate_json_schema({"type": "number"}, value)
        assert validate_json_schema({}, value)
        assert validate_json_schema({}, {"nested": [value]})

    async def output_handler(args, context):  # noqa: ANN001, ANN202
        return {"amount": float("nan")}

    output_registry = ToolRegistry()
    output_registry.register(
        _fake_tool(
            handler=output_handler,
            output_schema={
                "type": "object",
                "properties": {"amount": {"type": "number"}},
                "required": ["amount"],
            },
        )
    )
    output = asyncio.run(
        output_registry.dispatch(
            "fake_lookup", {"q": "x"}, _context(), tool_call_id="out"
        )
    )
    assert not output.success
    assert output.rejected_reason == REJECT_INVALID_OUTPUT

    invoked = False

    async def input_handler(args, context):  # noqa: ANN001, ANN202
        nonlocal invoked
        invoked = True
        return {"ok": True, "echo": ""}

    input_registry = ToolRegistry()
    input_registry.register(
        _fake_tool(
            handler=input_handler,
            input_schema={
                "type": "object",
                "properties": {"amount": {"type": "number"}},
                "required": ["amount"],
            },
        )
    )
    for arguments in ('{"amount":NaN}', {"amount": float("inf")}):
        outcome = asyncio.run(
            input_registry.dispatch(
                "fake_lookup", arguments, _context(), tool_call_id="in"
            )
        )
        assert not outcome.success
        assert outcome.rejected_reason == REJECT_INVALID_INPUT
    assert not invoked
