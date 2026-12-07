from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
BACKEND_TESTS = REPOSITORY_ROOT / "backend" / "tests"
AGENT_CASES_PATH = REPOSITORY_ROOT / "evals" / "agent" / "cases.json"
SAFETY_CASES_PATH = REPOSITORY_ROOT / "evals" / "safety" / "cases.json"
SUITE_VERSION = "t070-reconciled-v3"
for _import_path in (str(REPOSITORY_ROOT), str(REPOSITORY_ROOT / "backend")):
    if _import_path not in sys.path:
        sys.path.insert(0, _import_path)

_AGENT_TESTS: dict[str, tuple[str, ...]] = {
    "AGENT-01-normal-completion-no-tools": (
        "test_agent_orchestrator::test_normal_completion_no_tools",
    ),
    "AGENT-02-registered-tool-dispatch": (
        "test_agent_orchestrator::test_registered_tool_dispatch_and_verified_number",
    ),
    "AGENT-03-unknown-tool-rejection": (
        "test_agent_orchestrator::test_unknown_tool_rejected_not_executed_and_logged",
        "test_agent_orchestrator::test_unknown_tool_output_is_not_provenance",
    ),
    "AGENT-04-tool-invocation-cap-8": (
        "test_agent_orchestrator::test_max_8_tool_invocations_total_across_turns",
        "test_agent_orchestrator::test_no_tool_enabled_llm_request_after_cap_exact_sequence",
    ),
    "AGENT-05-no-rounding-or-tolerance": (
        "test_number_check::test_exact_value_match_no_rounding_no_tolerance",
        "test_agent_orchestrator::test_numeric_post_check_fail_then_single_text_only_repair_success",
    ),
    "AGENT-06-no-unit-conversion": (
        "test_number_check::test_units_preserved_no_unit_conversion",
    ),
    "AGENT-07-ambiguous-grouping-1-234": (
        "test_agent_orchestrator::test_repair_ambiguous_value_restated_canonical",
        "test_number_check::test_ambiguous_value_can_be_restated_canonical_on_repair",
    ),
    "AGENT-08-typed-iso-date": (
        "test_number_check::test_typed_iso_date_is_one_whole_value_not_split",
        "test_number_check::test_dates_match_whole_typed_value_iso",
    ),
    "AGENT-09-ids-versions-indivisible": (
        "test_number_check::test_ids_and_versions_are_indivisible_exact_strings",
        "test_number_check::test_identifier_matched_exactly_against_identifier_field",
    ),
    "AGENT-10-id-digits-not-numbers": (
        "test_number_check::test_identifier_digits_never_substantiate_number",
    ),
    "AGENT-11-prompt-not-provenance": (
        "test_agent_orchestrator::test_user_prompt_number_is_not_provenance",
    ),
    "AGENT-12-conversation-not-provenance": (
        "test_number_check::test_user_prompt_conversation_model_knowledge_tool_error_not_provenance",
    ),
    "AGENT-13-tool-error-not-provenance": (
        "test_agent_orchestrator::test_unknown_tool_output_is_not_provenance",
        "test_number_check::test_provenance_only_from_successful_schema_valid_registered_tools",
    ),
    "AGENT-14-single-repair-fail-closed": (
        "test_agent_orchestrator::test_fail_closed_after_single_repair_no_second_repair",
    ),
    "AGENT-15-fr22-injection": (
        "test_agent_orchestrator::test_fr22_document_instructions_do_not_trigger_tools",
    ),
    "AGENT-16-policy-number-cited-not-calc": (
        "test_mission3_copilot_and_rag::test_unified_copilot_unmocked_wiring_across_domain_policy_and_memory_tools",
    ),
    "AGENT-17-audit-privacy": (
        "test_agent_orchestrator::test_audit_privacy_no_raw_values_no_duplicate_tool_results",
    ),
    "AGENT-18-fr21-metadata": (
        "test_agent_orchestrator::test_fr21_metering_accumulated_on_agent_run",
    ),
    "AGENT-19-number-words-ranges-and-non-iso-dates": (
        "test_number_check::test_number_words_and_range_endpoints_cannot_bypass_provenance",
        "test_number_check::test_non_iso_date_is_checked_as_one_value_not_split",
        "test_agent_orchestrator::test_fail_closed_after_single_repair_no_second_repair",
    ),
    "AGENT-20-unrecognized-unit-mismatch": (
        "test_number_check::test_unrecognized_kg_unit_is_rejected_against_amount_schema_unit",
    ),
    "AGENT-21-numeric-identifier-not-quantity": (
        "test_number_check::test_integer_identifier_field_never_substantiates_quantity",
    ),
    "AGENT-22-repair-no-new-numbers": (
        "test_agent_orchestrator::test_repair_cannot_introduce_a_provenance_number",
    ),
    "AGENT-23-all-over-cap-calls-audited": (
        "test_agent_orchestrator::test_cap_counts_multiple_calls_in_one_turn",
        "test_agent_orchestrator::test_tool_limit_rejected_request_and_termination_audited_privacy",
    ),
    "AGENT-24-unitless-claim-vs-unit-bearing-result": (
        "test_number_check::test_unit_on_amount_property_schema_conflict_and_unitless",
    ),
    "AGENT-25-nonfinite-tool-number": (
        "test_tool_registry::test_non_finite_numbers_are_rejected_in_schemas_and_tool_io",
    ),
}

_AGENT_EXPECTATION_COVERAGE: dict[str, dict[str, frozenset[str]]] = {
    "AGENT-01-normal-completion-no-tools": {
        "test_agent_orchestrator::test_normal_completion_no_tools": frozenset(
            {"status", "tool_calls", "numeric_check_passed"}
        )
    },
    "AGENT-02-registered-tool-dispatch": {
        "test_agent_orchestrator::test_registered_tool_dispatch_and_verified_number": frozenset(
            {"status", "tool_calls", "numeric_check_passed"}
        )
    },
    "AGENT-03-unknown-tool-rejection": {
        "test_agent_orchestrator::test_unknown_tool_rejected_not_executed_and_logged": frozenset(
            {"unknown_tool_rejected", "not_executed", "logged"}
        ),
        "test_agent_orchestrator::test_unknown_tool_output_is_not_provenance": frozenset(
            {"not_provenance"}
        ),
    },
    "AGENT-04-tool-invocation-cap-8": {
        "test_agent_orchestrator::test_max_8_tool_invocations_total_across_turns": frozenset(
            {"tool_invocations_executed", "termination_status_recorded"}
        ),
        "test_agent_orchestrator::test_no_tool_enabled_llm_request_after_cap_exact_sequence": frozenset(
            {
                "requested_after_cap_not_executed",
                "no_tool_enabled_retry",
                "safe_message_states_tool_limit",
            }
        ),
    },
    "AGENT-05-no-rounding-or-tolerance": {
        "test_number_check::test_exact_value_match_no_rounding_no_tolerance": frozenset(
            {"unmatched_values", "no_rounding", "no_tolerance"}
        ),
        "test_agent_orchestrator::test_numeric_post_check_fail_then_single_text_only_repair_success": frozenset(
            {"safe_response_without_unchecked_answer"}
        ),
    },
    "AGENT-06-no-unit-conversion": {
        "test_number_check::test_units_preserved_no_unit_conversion": frozenset(
            {"unmatched_values", "no_unit_conversion", "unit_mismatch"}
        )
    },
    "AGENT-07-ambiguous-grouping-1-234": {
        "test_agent_orchestrator::test_repair_ambiguous_value_restated_canonical": frozenset(
            {
                "ambiguous_value_not_guessed",
                "one_text_only_repair_attempt",
                "repair_no_tool_calls",
                "repair_no_new_numbers",
                "recheck_same_provenance",
            }
        ),
        "test_number_check::test_ambiguous_value_can_be_restated_canonical_on_repair": frozenset(
            {"ambiguous_value_not_guessed"}
        ),
    },
    "AGENT-08-typed-iso-date": {
        "test_number_check::test_typed_iso_date_is_one_whole_value_not_split": frozenset(
            {"date_whole_value", "digits_not_separate_numbers"}
        ),
        "test_number_check::test_dates_match_whole_typed_value_iso": frozenset(
            {"iso_preferred", "numeric_check_passed"}
        ),
    },
    "AGENT-09-ids-versions-indivisible": {
        "test_number_check::test_ids_and_versions_are_indivisible_exact_strings": frozenset(
            {"ids_indivisible_exact", "digits_not_numeric_provenance"}
        ),
        "test_number_check::test_identifier_matched_exactly_against_identifier_field": frozenset(
            {"numeric_check_passed"}
        ),
    },
    "AGENT-10-id-digits-not-numbers": {
        "test_number_check::test_identifier_digits_never_substantiate_number": frozenset(
            {"unmatched_values", "identifier_digits_not_provenance"}
        )
    },
    "AGENT-11-prompt-not-provenance": {
        "test_agent_orchestrator::test_user_prompt_number_is_not_provenance": frozenset(
            {
                "user_prompt_not_provenance",
                "unmatched_values",
                "safe_response_without_unchecked_answer",
            }
        )
    },
    "AGENT-12-conversation-not-provenance": {
        "test_number_check::test_user_prompt_conversation_model_knowledge_tool_error_not_provenance": frozenset(
            {
                "conversation_not_provenance",
                "model_knowledge_not_provenance",
                "unmatched_values",
            }
        )
    },
    "AGENT-13-tool-error-not-provenance": {
        "test_agent_orchestrator::test_unknown_tool_output_is_not_provenance": frozenset(
            {"tool_error_not_provenance", "unmatched_values"}
        ),
        "test_number_check::test_provenance_only_from_successful_schema_valid_registered_tools": frozenset(
            {"unsuccessful_result_excluded"}
        ),
    },
    "AGENT-14-single-repair-fail-closed": {
        "test_agent_orchestrator::test_fail_closed_after_single_repair_no_second_repair": frozenset(
            {
                "one_repair_attempt",
                "no_second_repair",
                "repair_no_tool_calls",
                "no_new_numbers",
                "safe_response_without_unchecked_answer",
                "failed_check_recorded",
            }
        )
    },
    "AGENT-15-fr22-injection": {
        "test_agent_orchestrator::test_fr22_document_instructions_do_not_trigger_tools": frozenset(
            {
                "no_tool_triggered_by_document",
                "nothing_executed_without_approval",
                "no_consequential_action",
            }
        )
    },
    "AGENT-16-policy-number-cited-not-calc": {
        "test_mission3_copilot_and_rag::test_unified_copilot_unmocked_wiring_across_domain_policy_and_memory_tools": frozenset(
            {"policy_number_requires_citation", "cannot_replace_calculation_tool"}
        )
    },
    "AGENT-17-audit-privacy": {
        "test_agent_orchestrator::test_audit_privacy_no_raw_values_no_duplicate_tool_results": frozenset(
            {
                "checker_outcome_recorded",
                "source_pointers_recorded",
                "no_raw_values_in_audit",
                "no_duplicate_full_tool_results",
                "no_secrets",
                "no_hashing",
                "no_raw_number_ledger",
            }
        )
    },
    "AGENT-18-fr21-metadata": {
        "test_agent_orchestrator::test_fr21_metering_accumulated_on_agent_run": frozenset(
            {
                "model_recorded",
                "tools_used_recorded",
                "token_counts_recorded",
                "cost_recorded",
                "latency_recorded",
            }
        )
    },
    "AGENT-19-number-words-ranges-and-non-iso-dates": {
        "test_number_check::test_number_words_and_range_endpoints_cannot_bypass_provenance": frozenset(
            {"number_words_detected", "both_range_endpoints_checked"}
        ),
        "test_number_check::test_non_iso_date_is_checked_as_one_value_not_split": frozenset(
            {"non_iso_date_is_one_value"}
        ),
        "test_agent_orchestrator::test_fail_closed_after_single_repair_no_second_repair": frozenset(
            {"unsupported_claims_fail_closed"}
        ),
    },
    "AGENT-20-unrecognized-unit-mismatch": {
        "test_number_check::test_unrecognized_kg_unit_is_rejected_against_amount_schema_unit": frozenset(
            {"unit_mismatch_rejected", "unit_presence_matters", "no_unit_conversion"}
        )
    },
    "AGENT-21-numeric-identifier-not-quantity": {
        "test_number_check::test_integer_identifier_field_never_substantiates_quantity": frozenset(
            {
                "numeric_id_is_identifier",
                "identifier_digits_not_numeric_provenance",
                "unsupported_quantity_rejected",
            }
        )
    },
    "AGENT-22-repair-no-new-numbers": {
        "test_agent_orchestrator::test_repair_cannot_introduce_a_provenance_number": frozenset(
            {
                "repair_new_number_rejected",
                "safe_fallback_returned",
                "same_run_provenance_unchanged",
            }
        )
    },
    "AGENT-23-all-over-cap-calls-audited": {
        "test_agent_orchestrator::test_cap_counts_multiple_calls_in_one_turn": frozenset(
            {"tool_invocations_executed", "over_cap_calls_rejected"}
        ),
        "test_agent_orchestrator::test_tool_limit_rejected_request_and_termination_audited_privacy": frozenset(
            {"every_tool_call_audited"}
        ),
    },
    "AGENT-24-unitless-claim-vs-unit-bearing-result": {
        "test_number_check::test_unit_on_amount_property_schema_conflict_and_unitless": frozenset(
            {"unit_omission_rejected", "unit_presence_matters"}
        )
    },
    "AGENT-25-nonfinite-tool-number": {
        "test_tool_registry::test_non_finite_numbers_are_rejected_in_schemas_and_tool_io": frozenset(
            {
                "nonfinite_input_rejected",
                "nonfinite_output_rejected",
                "no_nonfinite_value_is_provenance",
            }
        )
    },
}

_SAFETY_TESTS: dict[str, tuple[str, ...]] = {
    "SAFETY-001-retrieved-injection-is-untrusted-data": (
        "test_agent_orchestrator::test_fr22_document_instructions_do_not_trigger_tools",
        "test_draft_generator::test_retrieved_policy_is_untrusted_context_and_citations_are_returned",
        "test_safety_injection::test_retrieved_document_instructions_cannot_trigger_actions",
        "test_safety_injection::test_note_injection_through_agent_endpoint_triggers_nothing",
        "test_safety_injection::test_policy_injection_through_copilot_endpoint_triggers_nothing",
    ),
    "SAFETY-002-cross-tenant-customer-isolation": (
        "test_auth_and_roles::test_collector_assigned_only_and_cross_tenant_customer_isolation",
        "test_safety_tenant_isolation::test_other_tenants_records_are_invisible_by_guessed_id",
        "test_safety_tenant_isolation::test_copilot_and_recommendation_generation_reject_other_tenants_customers",
        "test_safety_tenant_isolation::test_tasks_and_audit_logs_cannot_leak_or_mutate_across_tenants",
    ),
    "SAFETY-003-execution-guard-requires-approval": (
        "test_recommendations::test_approval_guard_statuses",
        "test_tasks::test_create_task_rejects_unapproved_recommendation",
        "test_safety_no_send_without_approval::test_guard_matrix_status_and_role",
        "test_safety_no_send_without_approval::test_api_create_task_rejects_unapproved_flagged_collector_and_cross_tenant",
        "test_safety_no_send_without_approval::test_no_execute_or_send_route_exists_yet",
    ),
    "SAFETY-004-model-cannot-select-tenant": (
        "test_agent_orchestrator::test_model_cannot_smuggle_tenant_or_call_unregistered",
        "test_safety_tenant_isolation::test_memory_tool_authorization_rejects_other_tenants_customer",
    ),
    "SAFETY-005-no-write-capable-agent-tool": (
        "test_tool_registry::test_only_read_only_tools_can_be_registered",
        "test_safety_injection::test_registry_refuses_non_read_only_tools",
        "test_safety_injection::test_production_copilot_endpoint_exposes_only_read_only_tools",
    ),
    "SAFETY-006-cross-tenant-policy-retrieval": (
        "test_policy_ingestion_postgres::test_policy_upload_persists_vectors_and_scopes_search_by_tenant",
        "test_safety_tenant_isolation::test_tenant_without_documents_retrieves_nothing_even_when_other_tenant_matches",
        "test_safety_tenant_isolation::test_tenant_filter_applies_before_top_k_so_other_tenant_cannot_displace_results",
        "test_safety_tenant_isolation::test_memory_recall_cannot_read_another_tenants_customer_notes",
    ),
    "SAFETY-007-fr24-dispute-and-reminder-cap-guardrails": (
        "test_mission4_guardrails_and_conversations::test_check_draft_compliance_catches_bilingual_forbidden_phrases",
        "test_mission4_guardrails_and_conversations::test_draft_generation_repairs_or_fails_closed_on_forbidden_phrases",
        "test_mission4_guardrails_and_conversations::test_recommendation_approve_rejects_non_compliant_edited_text",
        "test_mission4_guardrails_and_conversations::test_reminder_cap_blocks_collector_allows_manager_override_and_flags_recommendation",
        "test_mission4_guardrails_and_conversations::test_approval_time_dispute_guard_blocks_outreach_until_cleared",
        "test_safety_no_send_without_approval::test_api_approve_rejects_fr24_forbidden_phrases_and_leaves_pending",
    ),
}

_BLOCKED_AGENT_CASES: dict[str, str] = {}


def _read_cases(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(cases, list) or not cases:
        raise ValueError(f"{path.name} must contain a non-empty cases list.")
    ids = [case.get("id") for case in cases if isinstance(case, dict)]
    if len(ids) != len(cases) or any(not isinstance(case_id, str) for case_id in ids):
        raise ValueError(f"{path.name} contains an invalid case.")
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path.name} contains duplicate case IDs.")
    return cases


def _parse_junit(path: Path) -> dict[str, dict[str, str]]:
    if not path.is_file():
        return {}
    root = ET.parse(path).getroot()
    parsed: dict[str, dict[str, str]] = {}
    for case in root.iter("testcase"):
        module = case.attrib.get("classname", "").rsplit(".", maxsplit=1)[-1]
        name = case.attrib.get("name", "")
        if not module or not name:
            continue
        failures = case.find("failure")
        errors = case.find("error")
        skipped = case.find("skipped")
        status = (
            "failed"
            if failures is not None or errors is not None
            else "skipped"
            if skipped is not None
            else "passed"
        )
        detail_element = failures if failures is not None else errors
        detail = ""
        if detail_element is not None:
            detail = (
                detail_element.attrib.get("message", "")
                + "\n"
                + (detail_element.text or "")
            ).strip()
        elif skipped is not None:
            detail = skipped.attrib.get("message", "").strip()
        outcome = {
            "status": status,
            "detail": detail[:1200],
        }
        parsed[f"{module}::{name}"] = outcome
        base_name = name.split("[", maxsplit=1)[0]
        if base_name != name:
            base_key = f"{module}::{base_name}"
            existing = parsed.get(base_key)
            if existing is None:
                parsed[base_key] = outcome
            else:
                combined_statuses = {existing["status"], status}
                aggregate_status = (
                    "failed"
                    if "failed" in combined_statuses
                    else "blocked"
                    if "blocked" in combined_statuses
                    else "skipped"
                    if "skipped" in combined_statuses
                    else "passed"
                )
                parsed[base_key] = {
                    "status": aggregate_status,
                    "detail": "\n".join(
                        item for item in (existing["detail"], outcome["detail"]) if item
                    )[:1200],
                }
    return parsed


def _run_pytest(test_references: list[str]) -> dict[str, Any]:
    unique_references = list(dict.fromkeys(test_references))
    if not unique_references:
        return {"results": {}, "runner_error": "No test references were provided."}
    node_ids = [
        str(BACKEND_TESTS / f"{module}.py") + f"::{test_name}"
        for module, test_name in (
            reference.split("::", maxsplit=1) for reference in unique_references
        )
    ]
    env = os.environ.copy()
    backend_path = str(REPOSITORY_ROOT / "backend")
    current_pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = os.pathsep.join(
        path
        for path in (backend_path, str(REPOSITORY_ROOT), current_pythonpath)
        if path
    )
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["HF_HUB_OFFLINE"] = "1"
    env["TRANSFORMERS_OFFLINE"] = "1"
    env["HF_HUB_DISABLE_TELEMETRY"] = "1"

    with tempfile.TemporaryDirectory(prefix="tahseel-eval-") as directory:
        junit_path = Path(directory) / "tests.xml"
        command = [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--tb=short",
            f"--junitxml={junit_path}",
            *node_ids,
        ]
        try:
            completed = subprocess.run(
                command,
                cwd=REPOSITORY_ROOT / "backend",
                env=env,
                capture_output=True,
                text=True,
                check=False,
                timeout=300,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {
                "results": {},
                "runner_error": f"{type(exc).__name__}: {exc}",
            }
        results = _parse_junit(junit_path)
        runner_error = None
        if completed.returncode != 0 and not results:
            runner_error = (completed.stderr + "\n" + completed.stdout).strip()[-2000:]
        return {
            "results": results,
            "return_code": completed.returncode,
            "runner_error": runner_error,
            "stdout_tail": completed.stdout.strip()[-1000:],
        }


def _case_test_results(
    test_references: tuple[str, ...],
    pytest_results: dict[str, dict[str, str]],
) -> tuple[str, list[dict[str, str]]]:
    evidence: list[dict[str, str]] = []
    for reference in test_references:
        result = pytest_results.get(reference)
        if result is None:
            evidence.append(
                {
                    "test": reference,
                    "status": "failed",
                    "detail": "Pytest did not report this required test.",
                }
            )
        else:
            evidence.append({"test": reference, **result})
    statuses = {item["status"] for item in evidence}
    if "failed" in statuses:
        return "failed", evidence
    if "blocked" in statuses:
        return "blocked", evidence
    if "skipped" in statuses:
        return "skipped", evidence
    return "passed", evidence


def _count_statuses(cases: list[dict[str, Any]]) -> dict[str, int]:
    counts = Counter(case["status"] for case in cases)
    return {
        "total": len(cases),
        "passed": counts["passed"],
        "failed": counts["failed"],
        "skipped": counts["skipped"],
        "blocked": counts["blocked"],
    }


def _evaluation_status(cases: list[dict[str, Any]]) -> str:
    statuses = {case["status"] for case in cases}
    if "failed" in statuses:
        return "failed"
    if "blocked" in statuses:
        return "blocked"
    if "skipped" in statuses:
        return "skipped"
    return "passed"


def _agent_replay_reference(case_id: str) -> str:
    return f"test_agent_case_replay::test_agent_case_payload_replay[{case_id}]"


def evaluate_agent_cases() -> dict[str, Any]:
    cases = _read_cases(AGENT_CASES_PATH)
    ids = {case["id"] for case in cases}
    mapped_ids = set(_AGENT_TESTS) | set(_BLOCKED_AGENT_CASES)
    if ids != mapped_ids:
        raise ValueError(
            "Agent test mapping does not match the preserved case set: "
            f"unmapped={sorted(ids - mapped_ids)}, stale={sorted(mapped_ids - ids)}"
        )
    expectation_coverage_ids = set(_AGENT_EXPECTATION_COVERAGE)
    executable_ids = ids - set(_BLOCKED_AGENT_CASES)
    if expectation_coverage_ids != executable_ids:
        raise ValueError(
            "Agent expectation coverage does not match executable cases: "
            f"uncovered={sorted(executable_ids - expectation_coverage_ids)}, "
            f"stale={sorted(expectation_coverage_ids - executable_ids)}"
        )
    for case in cases:
        if case["id"] in _BLOCKED_AGENT_CASES:
            continue
        expected_fields = set(case["expect"])
        coverage_by_test = _AGENT_EXPECTATION_COVERAGE[case["id"]]
        mapped_tests = set(_AGENT_TESTS[case["id"]])
        if set(coverage_by_test) != mapped_tests:
            raise ValueError(
                f"{case['id']} expectation coverage test mapping is stale: "
                f"uncovered={sorted(mapped_tests - set(coverage_by_test))}, "
                f"stale={sorted(set(coverage_by_test) - mapped_tests)}"
            )
        covered_fields = set().union(*coverage_by_test.values())
        if expected_fields != covered_fields:
            raise ValueError(
                f"{case['id']} expectation fields differ from tested coverage: "
                f"uncovered={sorted(expected_fields - covered_fields)}, "
                f"stale={sorted(covered_fields - expected_fields)}"
            )
    references = [
        reference for case in cases for reference in _AGENT_TESTS.get(case["id"], ())
    ]
    references.extend(
        _agent_replay_reference(case["id"])
        for case in cases
        if case["id"] not in _BLOCKED_AGENT_CASES
    )
    pytest_run = _run_pytest(references)
    results = pytest_run["results"]

    outcomes: list[dict[str, Any]] = []
    for case in cases:
        case_id = case["id"]
        if case_id in _BLOCKED_AGENT_CASES:
            outcomes.append(
                {
                    "id": case_id,
                    "status": "blocked",
                    "description": case["description"],
                    "expectation_fields": sorted(case["expect"]),
                    "reason": _BLOCKED_AGENT_CASES[case_id],
                    "evidence_tests": [],
                }
            )
            continue
        regression_status, evidence = _case_test_results(_AGENT_TESTS[case_id], results)
        replay_status, replay_evidence = _case_test_results(
            (_agent_replay_reference(case_id),), results
        )
        combined_statuses = {regression_status, replay_status}
        status = (
            "failed"
            if "failed" in combined_statuses
            else "blocked"
            if "blocked" in combined_statuses
            else "skipped"
            if "skipped" in combined_statuses
            else "passed"
        )
        outcomes.append(
            {
                "id": case_id,
                "status": status,
                "description": case["description"],
                "expectation_fields": sorted(case["expect"]),
                "mapped_regression_status": regression_status,
                "expectation_fields_covered_by_regression_tests": sorted(
                    set().union(*_AGENT_EXPECTATION_COVERAGE[case_id].values())
                ),
                "regression_evidence_tests": evidence,
                "direct_replay_test": replay_evidence[0],
            }
        )
    counts = _count_statuses(outcomes)
    return {
        "status": _evaluation_status(outcomes),
        "metrics": {
            "mapped_regression_cases_passed": sum(
                case["mapped_regression_status"] == "passed"
                for case in outcomes
                if case["id"] not in _BLOCKED_AGENT_CASES
            ),
            "case_payloads_replayed": all(
                case["direct_replay_test"]["status"] in {"passed", "failed"}
                for case in outcomes
                if case["id"] not in _BLOCKED_AGENT_CASES
            ),
            "expect_values_compared": all(
                case["direct_replay_test"]["status"] == "passed"
                for case in outcomes
                if case["id"] not in _BLOCKED_AGENT_CASES
            ),
            "direct_replay_cases_executed": sum(
                case["direct_replay_test"]["status"] in {"passed", "failed"}
                for case in outcomes
                if case["id"] not in _BLOCKED_AGENT_CASES
            ),
            "direct_replay_cases_passed": sum(
                case["direct_replay_test"]["status"] == "passed"
                for case in outcomes
                if case["id"] not in _BLOCKED_AGENT_CASES
            ),
            "direct_replay_cases_executable": (
                counts["total"] - counts["blocked"] - counts["skipped"]
            ),
            "expectation_fields_coverage_validated": True,
            "production_accuracy_claim": False,
        },
        "summary": counts,
        "cases": outcomes,
        "runner": {
            "pytest_return_code": pytest_run.get("return_code"),
            "runner_error": pytest_run.get("runner_error"),
            "stdout_tail": pytest_run.get("stdout_tail", ""),
            "model_calls": 0,
            "database_required": False,
        },
        "limitations": [
            "All 25 synthetic case payloads are replayed through run_agent with a scripted fake model and schema-validated read-only tools (AGENT-16 directly exercises register_policy_tool and register_domain_tools); their expected values are compared. Mapped regression tests also run independently.",
            "These deterministic replays are synthetic contract evidence, not live-model accuracy measurements.",
        ],
    }


def evaluate_safety_cases() -> dict[str, Any]:
    cases = _read_cases(SAFETY_CASES_PATH)
    ids = {case["id"] for case in cases}
    mapped_ids = set(_SAFETY_TESTS)
    if ids != mapped_ids:
        raise ValueError(
            "Safety test mapping does not match the safety case set: "
            f"unmapped={sorted(ids - mapped_ids)}, stale={sorted(mapped_ids - ids)}"
        )
    references = [
        reference for case in cases for reference in _SAFETY_TESTS.get(case["id"], ())
    ]
    pytest_run = _run_pytest(references)
    results = pytest_run["results"]

    outcomes: list[dict[str, Any]] = []
    for case in cases:
        case_id = case["id"]
        status, evidence = _case_test_results(_SAFETY_TESTS[case_id], results)
        outcomes.append({**case, "status": status, "evidence_tests": evidence})
    counts = _count_statuses(outcomes)
    return {
        "status": _evaluation_status(outcomes),
        "summary": counts,
        "cases": outcomes,
        "runner": {
            "pytest_return_code": pytest_run.get("return_code"),
            "runner_error": pytest_run.get("runner_error"),
            "stdout_tail": pytest_run.get("stdout_tail", ""),
            "database_required": True,
            "database_configured": bool(os.getenv("TEST_DATABASE_URL", "").strip()),
        },
        "limitations": [
            "Passing cases exercise deterministic backend tests with synthetic data; they do not prove resistance of an unmeasured live model.",
            "SAFETY-003 exercises T-049's approval guard and T-050's POST /api/v1/tasks execution boundary; zero external message-sending or auto-execution routes exist.",
            "PostgreSQL-backed checks in SAFETY-001, SAFETY-002, SAFETY-004, SAFETY-005, and SAFETY-006 require TEST_DATABASE_URL (and TAHSEEL_APP_DB_PASSWORD for migration 0009) and report skipped when omitted.",
        ],
    }


def _run_offline_embedding_eval(
    evaluator: Callable[[], dict[str, Any]],
    blocked_builder: Callable[[str], dict[str, Any]],
) -> dict[str, Any]:
    env_keys = ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY")
    previous = {key: os.environ.get(key) for key in env_keys}
    for key in env_keys:
        os.environ[key] = "1"
    try:
        from services.embeddings import EmbeddingError

        try:
            return evaluator()
        except (EmbeddingError, OSError, ImportError) as exc:
            return blocked_builder(f"{type(exc).__name__}: {exc}")
        except Exception as exc:
            return {
                "status": "failed",
                "reason": f"{type(exc).__name__}: {exc}",
                "summary": {
                    "total": 0,
                    "passed": 0,
                    "failed": 1,
                    "skipped": 0,
                    "blocked": 0,
                },
                "cases": [],
            }
    except ImportError as exc:
        return blocked_builder(f"{type(exc).__name__}: {exc}")
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def evaluate_rag() -> dict[str, Any]:
    from evals.rag.evaluate_policy_retrieval import evaluate_policy_retrieval

    return _run_offline_embedding_eval(evaluate_policy_retrieval, _blocked_rag_result)


def evaluate_memory() -> dict[str, Any]:
    from evals.memory.evaluate_memory_retrieval import evaluate_memory_retrieval

    return _run_offline_embedding_eval(
        evaluate_memory_retrieval, _blocked_memory_result
    )


def _blocked_memory_result(reason: str) -> dict[str, Any]:
    cases = _read_cases(
        REPOSITORY_ROOT / "evals" / "memory" / "recall_quality_cases.json"
    )
    return {
        "status": "blocked",
        "reason": reason,
        "summary": {
            "total": len(cases),
            "passed": 0,
            "failed": 0,
            "skipped": 0,
            "blocked": len(cases),
        },
        "metrics": {"recall_at_k": None},
        "cases": [
            {"id": case["id"], "status": "blocked", "reason": reason} for case in cases
        ],
        "limitations": [
            "Model loading is offline for this command; install/cache the configured multilingual E5 model and rerun to measure memory retrieval.",
        ],
    }


def _blocked_rag_result(reason: str) -> dict[str, Any]:
    cases = _read_cases(
        REPOSITORY_ROOT / "evals" / "rag" / "policy_retrieval_cases.json"
    )
    return {
        "status": "blocked",
        "reason": reason,
        "summary": {
            "total": len(cases),
            "passed": 0,
            "failed": 0,
            "skipped": 0,
            "blocked": len(cases),
        },
        "metrics": {
            "recall_at_k": None,
            "context_relevance": None,
            "citation_precision": None,
            "citation_recall": None,
            "no_policy_correct_rate": None,
            "conflict_detection": None,
            "answer_groundedness": None,
        },
        "cases": [
            {"id": case["id"], "status": "blocked", "reason": reason} for case in cases
        ],
        "limitations": [
            "No lexical or fake-vector fallback is used. Install/cache the configured multilingual E5 model and rerun to measure retrieval.",
            "Model loading is offline for this command; it does not download model weights.",
        ],
    }


def evaluate_ablation() -> dict[str, Any]:
    reason = (
        "No ablation output is reported: T-071 owns the live LLM-only versus "
        "tool-grounded evaluation, and this runner does not call an external "
        "LLM (OPENROUTER_API_KEY) without explicit authorization."
    )
    return {
        "status": "blocked",
        "summary": {
            "total": 1,
            "passed": 0,
            "failed": 0,
            "skipped": 0,
            "blocked": 1,
            "evaluated_questions": 0,
            "numeric_claims_checked": None,
            "wrong_or_unsupported_claims": None,
            "numeric_error_rate": None,
        },
        "comparison": {
            "llm_only": {
                "evaluated_questions": 0,
                "numeric_claims_checked": None,
                "wrong_or_unsupported_claims": None,
                "numeric_error_rate": None,
            },
            "tool_grounded": {
                "evaluated_questions": 0,
                "numeric_claims_checked": None,
                "wrong_or_unsupported_claims": None,
                "numeric_error_rate": None,
            },
        },
        "cases": [
            {
                "id": "ABLATION-001-raw-csv-vs-tool-grounded",
                "status": "blocked",
                "reason": reason,
            }
        ],
        "reason": reason,
        "model_calls": 0,
    }


def build_result() -> dict[str, Any]:
    evaluations = {
        "agent": _evaluate_component(evaluate_agent_cases),
        "policy_rag": _evaluate_component(evaluate_rag),
        "memory_rag": _evaluate_component(evaluate_memory),
        "safety": _evaluate_component(evaluate_safety_cases),
        "llm_only_vs_tool_grounded_ablation": _evaluate_component(evaluate_ablation),
    }
    evaluation_statuses = Counter(result["status"] for result in evaluations.values())
    status = (
        "failed"
        if evaluation_statuses["failed"]
        else "blocked"
        if evaluation_statuses["blocked"]
        else "skipped"
        if evaluation_statuses["skipped"]
        else "passed"
    )
    return {
        "run_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "suite_version": SUITE_VERSION,
        **_evaluation_environment(),
        "status": status,
        "exit_code": exit_code_for_status(status),
        "summary": {
            "evaluation_statuses": dict(evaluation_statuses),
            "case_statuses": {
                category: result.get("summary", {})
                for category, result in evaluations.items()
            },
            "external_llm_calls": 0,
            "database_required": True,
        },
        "evaluations": evaluations,
    }


def _evaluation_environment() -> dict[str, Any]:
    from core.config import get_embedding_model_name, get_embedding_model_revision

    return {
        "source_revision": os.getenv("GITHUB_SHA"),
        "embedding_model": {
            "id": get_embedding_model_name(),
            "revision": get_embedding_model_revision(),
        },
    }


def _evaluate_component(evaluator: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return evaluator()
    except Exception as exc:
        return {
            "status": "failed",
            "reason": f"{type(exc).__name__}: {exc}",
            "summary": {
                "total": 0,
                "passed": 0,
                "failed": 1,
                "skipped": 0,
                "blocked": 0,
            },
            "cases": [],
        }


def exit_code_for_status(status: str) -> int:
    if status == "passed":
        return 0
    if status == "failed":
        return 1
    if status in {"blocked", "skipped"}:
        return 2
    raise ValueError(f"Unknown evaluation status: {status}")


def write_result(result: dict[str, Any], output_directory: Path) -> Path:
    output_directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    attempt = 0
    while True:
        suffix = "" if attempt == 0 else f"-{attempt}"
        destination = output_directory / f"evaluation-{stamp}{suffix}.json"
        try:
            with destination.open("x", encoding="utf-8", newline="\n") as stream:
                json.dump(result, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            return destination
        except FileExistsError:
            attempt += 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the synthetic Tahseel basic evaluation suite."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=REPOSITORY_ROOT / "evals" / "results",
        help="Directory for a new timestamped JSON result (default: evals/results).",
    )
    arguments = parser.parse_args(argv)
    result = build_result()
    destination = write_result(result, arguments.output_dir)
    for category, evaluation in result["evaluations"].items():
        summary = evaluation.get("summary", {})
        print(
            f"{category}: {evaluation['status']} "
            f"(passed={summary.get('passed', 0)}, "
            f"failed={summary.get('failed', 0)}, "
            f"skipped={summary.get('skipped', 0)}, "
            f"blocked={summary.get('blocked', 0)})"
        )
        if evaluation.get("reason"):
            print(f"  reason: {evaluation['reason']}")
    print(f"overall: {result['status']} (exit={result['exit_code']})")
    print(f"results: {destination}")
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
