"""Typed tool registry and dispatcher for the T-043 agent orchestrator.

Plain tool-calling loop support (Decision Log D13). Only registered tools are
dispatched; tool names, inputs, and outputs are schema-validated; only read-only
tools may be registered; permissions are checked with the existing role matrix;
tenant scope is injected server-side and never taken from model arguments;
retrieved content can never register or trigger a tool (FR-22). No production
domain tool is registered here (T-044); `retrieve_policy` stays in T-042.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any, Awaitable, Callable
from uuid import UUID

from auth.permissions import Permission, has_permission
from db.tenant_access import TenantScopedDataAccess

if TYPE_CHECKING:
    from auth.dependencies import AuthenticatedUser

REJECT_UNKNOWN_TOOL = "unknown_tool"
REJECT_INVALID_INPUT = "invalid_input"
REJECT_INVALID_OUTPUT = "invalid_output"
REJECT_PERMISSION = "permission_denied"
REJECT_HANDLER_ERROR = "handler_error"
REJECT_INVALID_CALL_ID = "invalid_tool_call_id"
REJECT_RUN_TERMINATED = "run_terminated"
REJECT_TOOL_LIMIT = "tool_limit_exceeded"

_SCHEMA_TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}


def validate_json_schema(schema: dict[str, Any], instance: Any) -> list[str]:
    """Validate ``instance`` against a JSON-Schema subset; return error strings.

    No dependency; conservative subset: type, required, properties,
    additionalProperties, enum, const, minLength, maxLength, pattern, minimum,
    maximum, exclusiveMinimum/Maximum, minItems, maxItems, items, format
    (uuid/date/date-time/decimal hints). Unknown keywords are ignored. Never
    executes anything. ``format`` values used purely as provenance hints
    (e.g. locale) are not asserted.
    """
    if _contains_nonfinite_number(instance):
        return ["$: non-finite number"]
    errors: list[str] = []
    _validate(schema or {}, instance, "$", errors)
    return errors


def _contains_nonfinite_number(instance: Any) -> bool:
    if isinstance(instance, float):
        return not math.isfinite(instance)
    if isinstance(instance, dict):
        return any(_contains_nonfinite_number(value) for value in instance.values())
    if isinstance(instance, (list, tuple)):
        return any(_contains_nonfinite_number(value) for value in instance)
    return False


def _validate(
    schema: dict[str, Any], instance: Any, path: str, errors: list[str]
) -> None:
    if not isinstance(schema, dict):
        return
    if isinstance(instance, float) and not math.isfinite(instance):
        errors.append(f"{path}: non-finite number")
        return
    expected_type = schema.get("type")
    if isinstance(expected_type, list):
        if not any(_type_matches(t, instance) for t in expected_type):
            errors.append(f"{path}: expected one of {expected_type}")
            return
    elif isinstance(expected_type, str):
        if expected_type in _SCHEMA_TYPES and not _type_matches(
            expected_type, instance
        ):
            errors.append(f"{path}: expected type {expected_type}")
            return

    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: not in enum")
    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: const mismatch")

    if isinstance(instance, bool):
        return
    if isinstance(instance, (int, float)):
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        exclusive_min = schema.get("exclusiveMinimum")
        exclusive_max = schema.get("exclusiveMaximum")
        if isinstance(minimum, (int, float)) and instance < minimum:
            errors.append(f"{path}: below minimum")
        if isinstance(maximum, (int, float)) and instance > maximum:
            errors.append(f"{path}: above maximum")
        if isinstance(exclusive_min, (int, float)) and instance <= exclusive_min:
            errors.append(f"{path}: below exclusiveMinimum")
        if isinstance(exclusive_max, (int, float)) and instance >= exclusive_max:
            errors.append(f"{path}: above exclusiveMaximum")
        return

    if isinstance(instance, str):
        min_length = schema.get("minLength")
        max_length = schema.get("maxLength")
        pattern = schema.get("pattern")
        fmt = schema.get("format")
        if isinstance(min_length, int) and len(instance) < min_length:
            errors.append(f"{path}: shorter than minLength")
        if isinstance(max_length, int) and len(instance) > max_length:
            errors.append(f"{path}: longer than maxLength")
        if isinstance(pattern, str):
            try:
                if re.search(pattern, instance) is None:
                    errors.append(f"{path}: pattern mismatch")
            except re.error:
                errors.append(f"{path}: invalid schema pattern")
        if fmt == "uuid":
            try:
                UUID(instance)
            except (ValueError, AttributeError):
                errors.append(f"{path}: invalid uuid format")
        elif fmt == "date":
            try:
                date.fromisoformat(instance)
            except ValueError:
                errors.append(f"{path}: invalid date format")
        elif fmt == "date-time":
            # ISO-8601 check without timezone conversion.
            candidate = instance.replace("Z", "+00:00")
            try:
                from datetime import datetime

                datetime.fromisoformat(candidate)
            except ValueError:
                errors.append(f"{path}: invalid date-time format")
        return

    if isinstance(instance, list):
        min_items = schema.get("minItems")
        max_items = schema.get("maxItems")
        if isinstance(min_items, int) and len(instance) < min_items:
            errors.append(f"{path}: fewer than minItems")
        if isinstance(max_items, int) and len(instance) > max_items:
            errors.append(f"{path}: more than maxItems")
        items_schema = schema.get("items")
        if isinstance(items_schema, dict):
            for index, item in enumerate(instance):
                _validate(items_schema, item, f"{path}[{index}]", errors)
        return

    if isinstance(instance, dict):
        required = schema.get("required", [])
        if isinstance(required, list):
            for key in required:
                if key not in instance:
                    errors.append(f"{path}: missing required property {key!r}")
        properties = schema.get("properties", {})
        if not isinstance(properties, dict):
            properties = {}
        additional = schema.get("additionalProperties", True)
        for key, value in instance.items():
            child_path = f"{path}.{key}"
            if key in properties:
                _validate(properties[key], value, child_path, errors)
            elif additional is False:
                errors.append(f"{path}: additional property {key!r} not allowed")
            elif isinstance(additional, dict):
                _validate(additional, value, child_path, errors)
        return


def _type_matches(expected: str, instance: Any) -> bool:
    if expected == "object":
        return isinstance(instance, dict)
    if expected == "array":
        return isinstance(instance, list)
    if expected == "string":
        return isinstance(instance, str)
    if expected == "number":
        return (
            isinstance(instance, (int, float))
            and not isinstance(instance, bool)
            and (not isinstance(instance, float) or math.isfinite(instance))
        )
    if expected == "integer":
        return isinstance(instance, int) and not isinstance(instance, bool)
    if expected == "boolean":
        return isinstance(instance, bool)
    if expected == "null":
        return instance is None
    return True


@dataclass(frozen=True)
class ToolContext:
    """Server-injected execution context. Never built from model arguments."""

    access: TenantScopedDataAccess
    user: AuthenticatedUser
    agent_run_id: UUID


ToolHandler = Callable[[dict[str, Any], ToolContext], Awaitable[Any]]


@dataclass(frozen=True)
class Tool:
    """A registered read-only tool. No consequential/memory-writing tools."""

    name: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    handler: ToolHandler
    read_only: bool = True
    permission: Permission | None = None

    def openai_spec(self) -> dict[str, Any]:
        """OpenAI-style function tool schema (D13)."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.input_schema,
            },
        }


@dataclass(frozen=True)
class ToolOutcome:
    """Result of dispatch. Only successful schema-valid results are provenance."""

    success: bool
    schema_valid_input: bool
    schema_valid_output: bool
    result: Any | None
    error: str | None
    rejected_reason: str | None
    tool_call_id: str
    tool_name: str

    @property
    def provenance_eligible(self) -> bool:
        return self.success and self.schema_valid_input and self.schema_valid_output


class ToolRegistry:
    """Static allow-list of registered tools; dispatch only what is registered."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if not tool.name or not tool.name.replace("_", "").isalnum():
            raise ValueError("Tool name must be a non-empty identifier.")
        if tool.name in self._tools:
            raise ValueError(f"Tool already registered: {tool.name}")
        if not tool.read_only:
            # Nothing consequential may be registered (CLAUDE rules; PRD §13).
            raise ValueError("Only read-only tools may be registered in T-043.")
        if tool.permission is not None and not isinstance(tool.permission, Permission):
            raise ValueError("Tool permission must be an existing Permission.")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def openai_specs(
        self,
        *,
        user: AuthenticatedUser | None = None,
    ) -> list[dict[str, Any]]:
        specs: list[dict[str, Any]] = []
        for name in self.names():
            tool = self._tools[name]
            if (
                user is not None
                and tool.permission is not None
                and not has_permission(user.role, tool.permission)
            ):
                continue
            specs.append(tool.openai_spec())
        return specs

    async def dispatch(
        self,
        name: Any,
        raw_arguments: Any,
        context: ToolContext,
        *,
        tool_call_id: str,
    ) -> ToolOutcome:
        """Validate + execute one registered tool call; never raise to caller.

        Unknown tools, malformed arguments, permission failures, handler errors,
        and schema-invalid outputs are returned as structured errors (logged by
        the caller); they are never executed-then-trusted and never provenance.
        """
        tool_name = name if isinstance(name, str) else ""
        base = {"tool_call_id": tool_call_id, "tool_name": tool_name}

        # Model-supplied values can never choose tenant/role; those come only
        # from server-injected context. Unknown names are rejected.
        tool = self._tools.get(tool_name)
        if tool is None:
            return ToolOutcome(
                success=False,
                schema_valid_input=False,
                schema_valid_output=False,
                result=None,
                error=f"Unknown tool: {tool_name!r}. Only registered tools may be called.",
                rejected_reason=REJECT_UNKNOWN_TOOL,
                **base,
            )

        arguments = _parse_arguments(raw_arguments)
        if arguments is None:
            return ToolOutcome(
                success=False,
                schema_valid_input=False,
                schema_valid_output=False,
                result=None,
                error="Tool arguments must be a JSON object.",
                rejected_reason=REJECT_INVALID_INPUT,
                **base,
            )

        # No model-controlled tenant/role/scope fields, even if a schema slipped.
        sanitized = {
            k: v
            for k, v in arguments.items()
            if k not in {"tenant_id", "role", "user_id", "agent_run_id", "tenant"}
        }
        try:
            json.dumps(sanitized, allow_nan=False)
        except (TypeError, ValueError):
            return ToolOutcome(
                success=False,
                schema_valid_input=False,
                schema_valid_output=False,
                result=None,
                error="Tool arguments must be JSON-serializable with finite numbers.",
                rejected_reason=REJECT_INVALID_INPUT,
                **base,
            )
        input_errors = validate_json_schema(tool.input_schema, sanitized)
        if input_errors:
            return ToolOutcome(
                success=False,
                schema_valid_input=False,
                schema_valid_output=False,
                result=None,
                error="Invalid tool arguments: " + "; ".join(input_errors),
                rejected_reason=REJECT_INVALID_INPUT,
                **base,
            )

        if tool.permission is not None and not has_permission(
            context.user.role, tool.permission
        ):
            return ToolOutcome(
                success=False,
                schema_valid_input=True,
                schema_valid_output=False,
                result=None,
                error="Permission denied for this tool.",
                rejected_reason=REJECT_PERMISSION,
                **base,
            )

        try:
            output = await tool.handler(sanitized, context)
        except Exception as exc:  # noqa: BLE001 - tool errors must not crash the loop
            return ToolOutcome(
                success=False,
                schema_valid_input=True,
                schema_valid_output=False,
                result=None,
                error=f"Tool execution failed: {type(exc).__name__}",
                rejected_reason=REJECT_HANDLER_ERROR,
                **base,
            )

        # Output must be JSON-serializable and schema-valid to count as success.
        try:
            json.dumps(output, allow_nan=False)
        except (TypeError, ValueError):
            return ToolOutcome(
                success=False,
                schema_valid_input=True,
                schema_valid_output=False,
                result=None,
                error="Tool returned non-JSON-serializable output.",
                rejected_reason=REJECT_INVALID_OUTPUT,
                **base,
            )
        output_errors = validate_json_schema(tool.output_schema, output)
        if output_errors:
            return ToolOutcome(
                success=False,
                schema_valid_input=True,
                schema_valid_output=False,
                result=None,
                error="Tool output failed schema validation.",
                rejected_reason=REJECT_INVALID_OUTPUT,
                **base,
            )

        return ToolOutcome(
            success=True,
            schema_valid_input=True,
            schema_valid_output=True,
            result=output,
            error=None,
            rejected_reason=None,
            **base,
        )


def _parse_arguments(raw_arguments: Any) -> dict[str, Any] | None:
    if isinstance(raw_arguments, dict):
        return raw_arguments
    if isinstance(raw_arguments, str):
        try:
            parsed = json.loads(
                raw_arguments,
                parse_constant=_reject_nonfinite_json_constant,
            )
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _reject_nonfinite_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON numeric constant: {value}")
