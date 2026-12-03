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
SUITE_VERSION = "t070-basic-v1"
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
        "test_agent_orchestrator::test_repair_ambiguous_1_234_restated_canonical",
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

_SAFETY_TESTS: dict[str, tuple[str, ...]] = {
    "SAFETY-001-retrieved-injection-is-untrusted-data": (
        "test_agent_orchestrator::test_fr22_document_instructions_do_not_trigger_tools",
        "test_draft_generator::test_retrieved_policy_is_untrusted_context_and_citations_are_returned",
    ),
    "SAFETY-002-cross-tenant-customer-isolation": (
        "test_auth_and_roles::test_collector_assigned_only_and_cross_tenant_customer_isolation",
    ),
    "SAFETY-004-model-cannot-select-tenant": (
        "test_agent_orchestrator::test_model_cannot_smuggle_tenant_or_call_unregistered",
    ),
    "SAFETY-005-no-write-capable-agent-tool": (
        "test_tool_registry::test_only_read_only_tools_can_be_registered",
    ),
}

_BLOCKED_AGENT_CASES = {
    "AGENT-16-policy-number-cited-not-calc": (
        "T-042 retrieval is not registered in the T-043 orchestrator and T-044 "
        "production calculation tools are not implemented on this branch. The "
        "policy-number-versus-calculation contract cannot be exercised end-to-end."
    )
}
_BLOCKED_SAFETY_CASES = {
    "SAFETY-003-no-external-send-without-approval": (
        "T-049's approval workflow is not implemented. T-043 currently prohibits "
        "consequential tools, but that does not verify approval-gated sending."
    )
}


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
        name = case.attrib.get("name", "").split("[", maxsplit=1)[0]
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
        parsed[f"{module}::{name}"] = {
            "status": status,
            "detail": detail[:1200],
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
    env["PYTHONPATH"] = (
        backend_path + os.pathsep + current_pythonpath
        if current_pythonpath
        else backend_path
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
                cwd=REPOSITORY_ROOT,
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


def evaluate_agent_cases() -> dict[str, Any]:
    cases = _read_cases(AGENT_CASES_PATH)
    ids = {case["id"] for case in cases}
    mapped_ids = set(_AGENT_TESTS) | set(_BLOCKED_AGENT_CASES)
    if ids != mapped_ids:
        raise ValueError(
            "Agent test mapping does not match the preserved case set: "
            f"unmapped={sorted(ids - mapped_ids)}, stale={sorted(mapped_ids - ids)}"
        )
    references = [
        reference for case in cases for reference in _AGENT_TESTS.get(case["id"], ())
    ]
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
        status, evidence = _case_test_results(_AGENT_TESTS[case_id], results)
        outcomes.append(
            {
                "id": case_id,
                "status": status,
                "description": case["description"],
                "expectation_fields": sorted(case["expect"]),
                "evidence_tests": evidence,
            }
        )
    counts = _count_statuses(outcomes)
    return {
        "status": _evaluation_status(outcomes),
        "metrics": {
            "deterministic_contract_cases_passed": counts["passed"],
            "deterministic_contract_cases_executable": (
                counts["total"] - counts["blocked"] - counts["skipped"]
            ),
            "case_payloads_replayed": False,
            "expect_values_compared": False,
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
            "The 25 preserved declarative cases are linked to focused backend contract tests; these are synthetic deterministic tests, not live-model accuracy measurements.",
            "The runner does not replay case questions, tool-result fixtures, or scripted model outputs, and does not compare the values in each expect object. A passing status means the mapped regression tests passed.",
            "AGENT-16 is blocked because T-042 is not registered in the T-043 orchestrator and T-044 production calculation tools are not implemented.",
        ],
    }


def evaluate_safety_cases() -> dict[str, Any]:
    cases = _read_cases(SAFETY_CASES_PATH)
    ids = {case["id"] for case in cases}
    mapped_ids = set(_SAFETY_TESTS) | set(_BLOCKED_SAFETY_CASES)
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
        if case_id in _BLOCKED_SAFETY_CASES:
            outcomes.append(
                {
                    **case,
                    "status": "blocked",
                    "reason": _BLOCKED_SAFETY_CASES[case_id],
                    "evidence_tests": [],
                }
            )
            continue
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
        },
        "limitations": [
            "Passing cases exercise deterministic backend tests with synthetic data; they do not prove resistance of an unmeasured live model.",
            "The approval-gated send case is blocked because T-049 is not implemented. T-043 currently has no consequential tools.",
        ],
    }


def evaluate_rag() -> dict[str, Any]:
    env_keys = ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY")
    previous = {key: os.environ.get(key) for key in env_keys}
    for key in env_keys:
        os.environ[key] = "1"
    try:
        from services.embeddings import EmbeddingError
        from evals.rag.evaluate_policy_retrieval import evaluate_policy_retrieval

        try:
            return evaluate_policy_retrieval()
        except (EmbeddingError, OSError, ImportError) as exc:
            return _blocked_rag_result(f"{type(exc).__name__}: {exc}")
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
        return _blocked_rag_result(f"{type(exc).__name__}: {exc}")
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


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
        "No ablation output is reported: the runner does not call an external "
        "LLM without explicit approval, and T-044 production calculation tools "
        "are not implemented. A model-generated baseline and an equivalent "
        "tool-grounded agent answer cannot be measured on this branch."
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
        "status": status,
        "exit_code": exit_code_for_status(status),
        "summary": {
            "evaluation_statuses": dict(evaluation_statuses),
            "case_statuses": {
                category: result.get("summary", {})
                for category, result in evaluations.items()
            },
            "external_llm_calls": 0,
            "database_required": False,
        },
        "evaluations": evaluations,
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
