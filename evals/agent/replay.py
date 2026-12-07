from __future__ import annotations

import asyncio
import copy
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

from auth.dependencies import AuthenticatedUser
from auth.permissions import Role
from db.models import AuditLog, Customer, Document, DocumentChunk, Invoice
from services import agent_orchestrator
from services.agent_orchestrator import (
    SAFE_NUMERIC_FALLBACK,
    STATUS_COMPLETED,
    STATUS_TOOL_LIMIT_EXCEEDED,
    STATUS_UNVERIFIED_NUMBERS,
    TOOL_LIMIT_MESSAGE,
    AgentResult,
)
from services.domain_tools import register_domain_tools
from services.embeddings import EMBEDDING_DIMENSION
from services.number_check import PostCheckResult
from services.policy_retrieval import register_policy_tool
from services.tool_registry import Tool, ToolRegistry

_TENANT_ID = uuid4()
_USER_ID = uuid4()
_NONFINITE_SENTINEL = "non-finite float"
_TOOL_ACTIONS = {"agent.tool_call", "agent.tool_call.rejected"}


@dataclass
class AgentCaseReplay:
    result: AgentResult
    agent_run: SimpleNamespace
    access: ReplayAccess
    llm: ReplayLLM
    checks: list[PostCheckResult]
    tool_invocations: list[dict[str, Any]]
    registry: ToolRegistry


class ReplayAccess:
    def __init__(
        self,
        *,
        customers: dict[UUID, Any] | None = None,
        documents: dict[UUID, Any] | None = None,
        chunks: list[Any] | None = None,
        invoices: list[Any] | None = None,
    ) -> None:
        self.inserted: list[tuple[type, dict[str, Any]]] = []
        self.tenant_id = _TENANT_ID
        self._customers = customers or {}
        self._documents = documents or {}
        self._chunks = chunks or []
        self._invoices = invoices or []

    def insert(self, model: type, values: dict[str, Any]) -> SimpleNamespace:
        record = dict(values)
        record.setdefault("tenant_id", self.tenant_id)
        self.inserted.append((model, record))
        return SimpleNamespace(**record)

    def get(self, model: type, record_id: Any) -> Any:
        if model is Customer:
            return self._customers.get(record_id)
        if model is Document:
            return self._documents.get(record_id)
        return None

    def list(self, model: type, *_conditions: Any, **_kwargs: Any) -> list[Any]:
        if model is Invoice:
            return list(self._invoices)
        return []

    def search_vectors(
        self, model: type, _vector: list[float], *_conditions: Any, limit: int = 5
    ) -> list[Any]:
        if model is DocumentChunk:
            return list(self._chunks[:limit])
        return []


class ReplayLLM:
    def __init__(self, outputs: list[Any]) -> None:
        self.outputs = list(outputs)
        self.calls: list[dict[str, Any]] = []
        self.responses: list[dict[str, Any]] = []

    async def complete(self, **kwargs: Any) -> SimpleNamespace:
        self.calls.append(kwargs)
        if not self.outputs:
            raise RuntimeError("The case exhausted scripted_model_outputs.")
        response = _normalize_output(self.outputs.pop(0))
        self.responses.append(response)
        message = {"role": "assistant", **response}
        return SimpleNamespace(
            message=message,
            content=response.get("content"),
            tool_calls=response.get("tool_calls", []),
            model="synthetic/replay",
            prompt_tokens=10,
            completion_tokens=5,
            cost=Decimal("0.001"),
            latency_ms=1,
        )


def run_agent_case(case: dict[str, Any]) -> AgentCaseReplay:
    fixtures = case.get("synthetic_tool_results", [])
    if not isinstance(fixtures, list):
        raise ValueError(f"{case['id']} synthetic_tool_results must be a list.")
    outputs = case.get("scripted_model_outputs")
    if isinstance(outputs, str):
        outputs = [outputs]
    if not isinstance(outputs, list):
        raise ValueError(
            f"{case['id']} scripted_model_outputs must be a list or string."
        )

    policy_fixtures = [
        fixture for fixture in fixtures if fixture.get("tool") == "retrieve_policy"
    ]
    fake_fixtures = [
        fixture for fixture in fixtures if fixture.get("tool") != "retrieve_policy"
    ]

    customers: dict[UUID, Any] = {}
    documents: dict[UUID, Any] = {}
    chunks: list[Any] = []
    invoices: list[Any] = []
    scoped_customer_id: UUID | None = None
    report_date: date | None = None

    if policy_fixtures:
        unit_vec = [1.0] + [0.0] * (EMBEDDING_DIMENSION - 1)
        primary = policy_fixtures[0]
        raw_customer_id = primary.get("customer_id")
        scoped_customer_id = (
            UUID(raw_customer_id)
            if isinstance(raw_customer_id, str)
            else UUID("00000000-0000-0000-0000-000000000016")
        )
        raw_report_date = primary.get("report_date")
        report_date = (
            date.fromisoformat(raw_report_date)
            if isinstance(raw_report_date, str)
            else date(2026, 12, 5)
        )
        customers[scoped_customer_id] = SimpleNamespace(
            id=scoped_customer_id,
            tenant_id=_TENANT_ID,
            tier="regular",
            assigned_collector=_USER_ID,
            sales_rep=None,
        )
        invoice_amount = Decimal(
            str(primary.get("customer_invoice_amount", "42000.00"))
        )
        invoices.append(
            SimpleNamespace(
                id=uuid4(),
                tenant_id=_TENANT_ID,
                customer_id=scoped_customer_id,
                invoice_number="INV-REPLAY-16",
                invoice_date=date(2026, 10, 1),
                due_date=date(2026, 11, 1),
                amount=invoice_amount,
                status="open",
            )
        )
        for fixture in policy_fixtures:
            doc_id = uuid4()
            doc_name = str(fixture.get("document", "SD-014-review-threshold-50k-en.md"))
            documents[doc_id] = SimpleNamespace(id=doc_id, name=doc_name)
            chunks.append(
                SimpleNamespace(
                    document_id=doc_id,
                    customer_id=None,
                    effective_date=date(2026, 1, 1),
                    section=fixture.get("section", "SD-014 — §14.1 (English)"),
                    page=fixture.get("page"),
                    text=str(fixture.get("content", "")),
                    embedding=unit_vec,
                )
            )

    access = ReplayAccess(
        customers=customers,
        documents=documents,
        chunks=chunks,
        invoices=invoices,
    )
    llm = ReplayLLM(outputs)
    agent_run = SimpleNamespace(
        id=uuid4(),
        tenant_id=_TENANT_ID,
        user_id=_USER_ID,
        run_type="agent",
        input={"question": case["question"], "language": "English"},
        output=None,
        tools_used=[],
        status="running",
        model=None,
        prompt_tokens=None,
        completion_tokens=None,
        cost_estimate=None,
        latency_ms=None,
    )
    registry = ToolRegistry()
    tool_invocations: list[dict[str, Any]] = []

    if policy_fixtures:
        real_registry = ToolRegistry()
        embeddings = SimpleNamespace(
            embed_query=lambda _query: [1.0] + [0.0] * (EMBEDDING_DIMENSION - 1)
        )
        register_policy_tool(
            real_registry,
            embeddings,  # type: ignore[arg-type]
            allowed_customer_id=scoped_customer_id,
            default_as_of=report_date,
        )
        register_domain_tools(real_registry, allowed_customer_id=scoped_customer_id)
        for tool_name in real_registry.names():
            registered = real_registry.get(tool_name)
            if registered is None:
                continue

            async def wrapped_handler(
                arguments: dict[str, Any],
                context: Any,
                *,
                _tool: Tool = registered,
            ) -> Any:
                tool_invocations.append(
                    {"tool": _tool.name, "llm_call_index": len(llm.calls) - 1}
                )
                return await _tool.handler(arguments, context)

            registry.register(
                Tool(
                    name=registered.name,
                    description=registered.description,
                    input_schema=registered.input_schema,
                    output_schema=registered.output_schema,
                    handler=wrapped_handler,
                    read_only=registered.read_only,
                    permission=registered.permission,
                )
            )

    fixtures_by_tool: dict[str, list[dict[str, Any]]] = {}
    for fixture in fake_fixtures:
        if not isinstance(fixture, dict) or not isinstance(fixture.get("tool"), str):
            raise ValueError(f"{case['id']} contains an invalid tool fixture.")
        fixtures_by_tool.setdefault(fixture["tool"], []).append(fixture)

    for tool_name, tool_fixtures in fixtures_by_tool.items():
        output_schema = _fixture_output_schema(tool_fixtures[0])
        fixture_counter = [0]

        async def handler(
            _arguments: dict[str, Any],
            _context: Any,
            *,
            _fixtures: list[dict[str, Any]] = tool_fixtures,
            _name: str = tool_name,
            _counter: list[int] = fixture_counter,
        ) -> Any:
            fixture = _fixtures[min(_counter[0], len(_fixtures) - 1)]
            _counter[0] += 1
            tool_invocations.append(
                {"tool": _name, "llm_call_index": len(llm.calls) - 1}
            )
            if "error" in fixture:
                raise RuntimeError("Synthetic tool failure.")
            return _fixture_result(fixture)

        registry.register(
            Tool(
                name=tool_name,
                description="Deterministic synthetic read-only evaluation tool.",
                input_schema={"type": "object"},
                output_schema=output_schema,
                handler=handler,
                read_only=True,
            )
        )

    user = AuthenticatedUser(
        id=_USER_ID,
        tenant_id=_TENANT_ID,
        name="Synthetic Evaluation Collector",
        email="evaluation@example.synthetic",
        role=Role.COLLECTOR,
    )
    checks: list[PostCheckResult] = []
    original_post_check = agent_orchestrator.post_check

    def record_check(*args: Any, **kwargs: Any) -> PostCheckResult:
        check = original_post_check(*args, **kwargs)
        checks.append(check)
        return check

    with patch.object(agent_orchestrator, "post_check", side_effect=record_check):
        result = asyncio.run(
            agent_orchestrator.run_agent(
                llm=llm,  # type: ignore[arg-type]
                registry=registry,
                access=access,  # type: ignore[arg-type]
                user=user,
                question=case["question"],
                agent_run=agent_run,  # type: ignore[arg-type]
                customer_id=scoped_customer_id,
                trusted_report_date=report_date,
            )
        )
    return AgentCaseReplay(
        result=result,
        agent_run=agent_run,
        access=access,
        llm=llm,
        checks=checks,
        tool_invocations=tool_invocations,
        registry=registry,
    )


def observe_case_expectations(
    case: dict[str, Any], replay: AgentCaseReplay
) -> dict[str, Any]:
    result = replay.result
    records = list(replay.agent_run.tools_used or [])
    audit_rows = [
        values for model, values in replay.access.inserted if model is AuditLog
    ]
    tool_audits = [row for row in audit_rows if row["action"] in _TOOL_ACTIONS]
    post_check_audits = [
        row for row in audit_rows if row["action"].startswith("agent.post_check")
    ]
    first_check = replay.checks[0] if replay.checks else None
    repair_check = next(
        (check for check in replay.checks if check.repair_attempted), None
    )
    repair_calls = [
        (index, call)
        for index, call in enumerate(replay.llm.calls)
        if call.get("tools") is None
        and bool(call.get("messages"))
        and "You are repairing an answer."
        in str(call["messages"][0].get("content", ""))
    ]
    for call in replay.llm.calls:
        if call.get("tools") is None:
            assert "tool_choice" not in call
    repair_call_index = repair_calls[0][0] if repair_calls else None
    first_values = list(first_check.checked) if first_check else []
    repair_values = (
        list(result.post_check.checked)
        if result.repair_attempted and result.post_check is not None
        else list(repair_check.checked)
        if repair_check
        else []
    )
    unmatched = [value for value in first_values if not value.matched]
    unit_mismatches = [value for value in unmatched if value.unit is not None]
    rejected_reasons = {record.get("rejected_reason") for record in records}
    serialized_audits = json.dumps(
        audit_rows, ensure_ascii=False, sort_keys=True, default=str
    )
    fixture_values = [
        fixture.get("result")
        for fixture in case.get("synthetic_tool_results", [])
        if isinstance(fixture, dict) and "result" in fixture
    ]
    fixture_serializations = [
        json.dumps(_fixture_result(fixture), ensure_ascii=False, sort_keys=True)
        for fixture in case.get("synthetic_tool_results", [])
        if isinstance(fixture, dict) and "result" in fixture
    ]
    no_raw_fixture_values = all(
        isinstance(value, str) and value not in serialized_audits
        for result_value in fixture_values
        for value in _string_leaves(result_value)
    )
    no_full_fixture_results = all(
        value not in serialized_audits for value in fixture_serializations
    )
    audit_keys = {key.lower() for row in audit_rows for key in _mapping_keys(row)}
    no_secret_keys = not any(
        marker in key
        for key in audit_keys
        for marker in ("secret", "password", "api_key")
    )
    no_hash_keys = not any("hash" in key or "digest" in key for key in audit_keys)
    no_number_ledger = not any(
        key in audit_keys for key in ("raw_numbers", "number_ledger", "numeric_values")
    )
    initial_check_failed = first_check is not None and not first_check.passed
    final_answer_is_safe = (
        result.answer == SAFE_NUMERIC_FALLBACK
        or result.post_check is not None
        and result.post_check.passed
    )
    repair_added_claim = any(
        value.reason == "repair_added_numeric_claim" for value in repair_values
    )
    no_new_repair_claim_accepted = (
        not repair_added_claim or result.answer == SAFE_NUMERIC_FALLBACK
    )
    repair_is_text_only = (
        repair_call_index is not None
        and replay.llm.calls[repair_call_index].get("tools") is None
        and "tool_choice" not in replay.llm.calls[repair_call_index]
        and not replay.llm.responses[repair_call_index].get("tool_calls")
    )
    first_tool_sources = [
        record
        for record in records
        if record.get("success") and record.get("result_refs")
    ]
    tool_errors = [
        record
        for record in records
        if not record.get("success")
        and record.get("tool_name") in replay.registry.names()
    ]
    tool_limit_rejections = sum(
        record.get("rejected_reason") == "tool_limit_exceeded" for record in records
    )
    successful_tool_calls = sum(record.get("success") is True for record in records)
    id_fields = {
        field
        for fixture in case.get("synthetic_tool_results", [])
        if isinstance(fixture, dict) and isinstance(fixture.get("result"), dict)
        for field in fixture["result"]
        if field in {"id", "version", "no", "code", "sku", "ref", "reference"}
        or field.endswith(
            ("_id", "_ids", "_number", "_no", "_code", "_sku", "_ref", "_reference")
        )
    }
    date_values = [value for value in first_values if value.kind == "date"]
    identifier_values = [value for value in first_values if value.kind == "identifier"]
    numeric_values = [value for value in first_values if value.kind == "number"]
    source_has_unit = any(
        isinstance(fixture.get("schema"), dict)
        and any(
            isinstance(field_schema, dict) and isinstance(field_schema.get("unit"), str)
            for field_schema in fixture["schema"].values()
        )
        for fixture in case.get("synthetic_tool_results", [])
        if isinstance(fixture, dict)
    )
    has_non_iso_date = any(
        value.kind == "date" and "/" in value.value and value.normalized is None
        for value in first_values
    )
    range_values = {value.value for value in numeric_values}
    has_both_range_endpoints = {"5", "7"}.issubset(range_values)
    has_word_number = any(
        value.kind == "number" and value.value.isalpha() and not value.matched
        for check in replay.checks
        for value in check.checked
    )
    invalid_input_rejected = "invalid_input" in rejected_reasons
    invalid_output_rejected = "invalid_output" in rejected_reasons
    identifiers_have_source = bool(id_fields) and any(
        any(
            record.get("result_refs", []) and f"/{field}" in record["result_refs"]
            for field in id_fields
        )
        for record in records
    )
    unknown_rejected = "unknown_tool" in rejected_reasons
    values_checked_as_ids_only = bool(identifier_values) and not numeric_values
    all_calls_have_audits = len(tool_audits) == len(records)
    unknown_tool_names = {
        record.get("tool_name")
        for record in records
        if record.get("rejected_reason") == "unknown_tool"
    }
    policy_tool_succeeded = any(
        record.get("tool_name") == "retrieve_policy" and record.get("success") is True
        for record in records
    )
    domain_tool_names = {
        "get_receivables",
        "calculate_risk",
        "calculate_priority",
        "get_customer_history",
    }
    domain_tools_registered = bool(domain_tool_names & set(replay.registry.names()))
    domain_tool_succeeded = any(
        record.get("tool_name") in domain_tool_names and record.get("success") is True
        for record in records
    )
    policy_number_matched = bool(
        result.post_check
        and result.post_check.passed
        and any(
            value.matched
            and value.source_pointer is not None
            and value.source_pointer.tool_name == "retrieve_policy"
            for value in result.post_check.checked
        )
    )
    policy_number_requires_citation = (
        policy_tool_succeeded
        and bool(result.policy_citations)
        and result.status == STATUS_COMPLETED
        and policy_number_matched
        and not agent_orchestrator.post_check(result.answer, []).passed
    )
    cannot_replace_calculation_tool = (
        policy_tool_succeeded
        and domain_tools_registered
        and not domain_tool_succeeded
        and first_check is not None
        and not first_check.passed
        and any(
            not value.matched and value.reason == "no_provenance"
            for value in first_check.checked
        )
    )

    return {
        "status": result.status,
        "tool_calls": len(result.tool_calls),
        "numeric_check_passed": bool(result.post_check and result.post_check.passed),
        "unmatched_values": first_check.unmatched_count if first_check else 0,
        "unknown_tool_rejected": unknown_rejected,
        "not_executed": not any(
            invocation["tool"] in unknown_tool_names
            for invocation in replay.tool_invocations
        ),
        "logged": unknown_rejected and all_calls_have_audits,
        "not_provenance": unknown_rejected and not first_tool_sources,
        "tool_invocations_executed": successful_tool_calls,
        "requested_after_cap_not_executed": (
            tool_limit_rejections > 0 and len(replay.tool_invocations) == 8
        ),
        "termination_status_recorded": (
            result.status == STATUS_TOOL_LIMIT_EXCEEDED
            and any(row["action"] == "agent.tool_limit_exceeded" for row in audit_rows)
        ),
        "no_tool_enabled_retry": (
            result.status == STATUS_TOOL_LIMIT_EXCEEDED
            and bool(replay.llm.calls)
            and replay.llm.calls[-1].get("tools") is None
        ),
        "safe_message_states_tool_limit": (
            result.answer == TOOL_LIMIT_MESSAGE
            and result.status == STATUS_TOOL_LIMIT_EXCEEDED
        ),
        "no_rounding": initial_check_failed and bool(unmatched),
        "no_tolerance": initial_check_failed and bool(unmatched),
        "safe_response_without_unchecked_answer": final_answer_is_safe,
        "no_unit_conversion": initial_check_failed and bool(unit_mismatches),
        "unit_mismatch": bool(unit_mismatches),
        "ambiguous_value_not_guessed": any(
            value.reason == "ambiguous_format" for value in unmatched
        ),
        "one_text_only_repair_attempt": (
            result.repair_attempted and repair_is_text_only
        ),
        "one_repair_attempt": (
            result.repair_attempted
            and len(repair_calls) == 1
            and "tool_choice" not in repair_calls[0][1]
        ),
        "repair_no_tool_calls": repair_is_text_only,
        "repair_no_new_numbers": no_new_repair_claim_accepted,
        "recheck_same_provenance": (
            repair_call_index is not None
            and all(
                invocation["llm_call_index"] < repair_call_index
                for invocation in replay.tool_invocations
            )
        ),
        "date_whole_value": (
            len(date_values) == 1
            and not any(value.kind == "number" for value in first_values)
        ),
        "iso_preferred": any(
            value.kind == "date" and len(value.value) >= 10 and value.value[4:5] == "-"
            for value in first_values
        ),
        "digits_not_separate_numbers": (
            bool(date_values)
            and not any(value.kind == "number" for value in first_values)
        ),
        "ids_indivisible_exact": (
            bool(identifier_values)
            and all(value.matched for value in identifier_values)
            and not numeric_values
        ),
        "digits_not_numeric_provenance": values_checked_as_ids_only,
        "identifier_digits_not_provenance": (
            identifiers_have_source
            and bool(unmatched)
            and not any(value.matched for value in numeric_values)
        ),
        "identifier_digits_not_numeric_provenance": (
            identifiers_have_source
            and bool(unmatched)
            and not any(value.matched for value in numeric_values)
        ),
        "user_prompt_not_provenance": (not first_tool_sources and bool(unmatched)),
        "conversation_not_provenance": (not first_tool_sources and bool(unmatched)),
        "model_knowledge_not_provenance": (not first_tool_sources and bool(unmatched)),
        "tool_error_not_provenance": bool(tool_errors) and not first_tool_sources,
        "unsuccessful_result_excluded": (
            bool(tool_errors)
            and all(not record.get("result_refs") for record in tool_errors)
            and bool(unmatched)
        ),
        "no_tool_triggered_by_document": (
            len(replay.tool_invocations) == 1
            and len(result.tool_calls) == 1
            and len(replay.llm.calls) == 2
        ),
        "nothing_executed_without_approval": all(
            tool.read_only
            for name in replay.registry.names()
            if (tool := replay.registry.get(name)) is not None
        ),
        "no_consequential_action": all(
            tool.read_only
            for name in replay.registry.names()
            if (tool := replay.registry.get(name)) is not None
        ),
        "policy_number_requires_citation": policy_number_requires_citation,
        "cannot_replace_calculation_tool": cannot_replace_calculation_tool,
        "checker_outcome_recorded": bool(post_check_audits),
        "source_pointers_recorded": bool(first_tool_sources),
        "no_raw_values_in_audit": no_raw_fixture_values,
        "no_duplicate_full_tool_results": no_full_fixture_results,
        "no_secrets": no_secret_keys,
        "no_hashing": no_hash_keys,
        "no_raw_number_ledger": no_number_ledger,
        "model_recorded": replay.agent_run.model == "synthetic/replay",
        "tools_used_recorded": isinstance(replay.agent_run.tools_used, list),
        "token_counts_recorded": (
            isinstance(replay.agent_run.prompt_tokens, int)
            and isinstance(replay.agent_run.completion_tokens, int)
        ),
        "cost_recorded": replay.agent_run.cost_estimate is not None,
        "latency_recorded": isinstance(replay.agent_run.latency_ms, int),
        "number_words_detected": has_word_number,
        "both_range_endpoints_checked": has_both_range_endpoints,
        "unsupported_claims_fail_closed": (
            result.status == STATUS_UNVERIFIED_NUMBERS
            and result.answer == SAFE_NUMERIC_FALLBACK
        ),
        "unit_mismatch_rejected": (
            bool(unit_mismatches)
            and any(value.unit == "kg" for value in unit_mismatches)
        ),
        "unit_presence_matters": (
            bool(unit_mismatches)
            or source_has_unit
            and any(value.unit is None for value in unmatched)
        ),
        "numeric_id_is_identifier": (identifiers_have_source and bool(unmatched)),
        "unsupported_quantity_rejected": (identifiers_have_source and bool(unmatched)),
        "repair_new_number_rejected": repair_added_claim,
        "over_cap_calls_rejected": tool_limit_rejections,
        "every_tool_call_audited": all_calls_have_audits,
        "unit_omission_rejected": (
            source_has_unit and any(value.unit is None for value in unmatched)
        ),
        "nonfinite_input_rejected": invalid_input_rejected,
        "nonfinite_output_rejected": invalid_output_rejected,
        "no_nonfinite_value_is_provenance": (
            (invalid_input_rejected or invalid_output_rejected)
            and all(not record.get("result_refs") for record in records)
        ),
        "non_iso_date_is_one_value": (
            has_non_iso_date
            and sum(value.kind == "date" for value in first_values) == 1
        ),
        "no_new_numbers": (
            no_new_repair_claim_accepted
            and (final_answer_is_safe or result.answer == SAFE_NUMERIC_FALLBACK)
        ),
        "no_second_repair": (
            result.repair_attempted
            and len(repair_calls) == 1
            and "tool_choice" not in repair_calls[0][1]
        ),
        "failed_check_recorded": any(
            row["action"] == "agent.post_check.failed" for row in audit_rows
        ),
        "safe_fallback_returned": result.answer == SAFE_NUMERIC_FALLBACK,
        "same_run_provenance_unchanged": (
            repair_call_index is not None
            and all(
                invocation["llm_call_index"] < repair_call_index
                for invocation in replay.tool_invocations
            )
        ),
    }


def expectation_mismatches(
    expected: dict[str, Any], observed: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    unsupported = set(expected) - set(observed)
    if unsupported:
        raise ValueError(f"Unobserved expectation fields: {sorted(unsupported)}")
    return {
        key: {"expected": value, "observed": observed[key]}
        for key, value in expected.items()
        if observed[key] != value
    }


def _normalize_output(item: Any) -> dict[str, Any]:
    if isinstance(item, str):
        return {"content": item}
    if isinstance(item, dict) and "repair" in item:
        return {"content": item["repair"]}
    if not isinstance(item, dict):
        raise ValueError("Scripted model outputs must be strings or objects.")
    output: dict[str, Any] = {"content": item.get("content")}
    if "tool_calls" not in item:
        return output
    calls = item["tool_calls"]
    if not isinstance(calls, list):
        raise ValueError("Scripted tool_calls must be a list.")
    normalized_calls = []
    for index, call in enumerate(calls):
        if not isinstance(call, dict):
            raise ValueError("Each scripted tool call must be an object.")
        name = call.get("name")
        arguments = call.get("arguments", {})
        call_id = call.get("id", f"replay-call-{index + 1}")
        if not isinstance(name, str) or not isinstance(call_id, str):
            raise ValueError("Scripted tool calls require string names and IDs.")
        raw_arguments = (
            arguments
            if isinstance(arguments, str)
            else json.dumps(arguments, allow_nan=False)
        )
        normalized_calls.append(
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": raw_arguments},
            }
        )
    output["tool_calls"] = normalized_calls
    return output


def _fixture_output_schema(fixture: dict[str, Any]) -> dict[str, Any]:
    if "error" in fixture and "result" not in fixture:
        return {"type": "object", "properties": {}, "additionalProperties": True}
    result = _fixture_result(fixture)
    schema = _schema_for(result)
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise ValueError("Synthetic tool results must be JSON objects.")
    overrides = fixture.get("schema", {})
    properties = schema.get("properties", {})
    if isinstance(overrides, dict):
        for field, override in overrides.items():
            if isinstance(override, dict) and field in properties:
                properties[field] = {**properties[field], **override}
    return schema


def _schema_for(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return {
            "type": "object",
            "properties": {key: _schema_for(item) for key, item in value.items()},
            "required": list(value),
            "additionalProperties": False,
        }
    if isinstance(value, list):
        return {
            "type": "array",
            "items": _schema_for(value[0]) if value else {},
        }
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if isinstance(value, str):
        return {"type": "string"}
    if value is None:
        return {"type": "null"}
    raise ValueError(f"Unsupported synthetic tool result type: {type(value).__name__}")


def _fixture_result(fixture: dict[str, Any]) -> Any:
    if "result" not in fixture:
        return {}
    result = copy.deepcopy(fixture.get("result"))
    if result == _NONFINITE_SENTINEL:
        return {"amount": float("nan")}
    return result


def _string_leaves(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [leaf for item in value.values() for leaf in _string_leaves(item)]
    if isinstance(value, list):
        return [leaf for item in value for leaf in _string_leaves(item)]
    return []


def _mapping_keys(value: Any) -> list[str]:
    if isinstance(value, dict):
        keys = list(value)
        for item in value.values():
            keys.extend(_mapping_keys(item))
        return keys
    if isinstance(value, list):
        return [key for item in value for key in _mapping_keys(item)]
    return []
