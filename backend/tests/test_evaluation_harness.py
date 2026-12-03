from __future__ import annotations

import json
from pathlib import Path

import pytest

from evals.rag.evaluate_policy_retrieval import _retrieval_failures
from evals.rag.evaluate_policy_retrieval import _validate_dataset
from evals.run_evaluations import (
    _AGENT_TESTS,
    _BLOCKED_AGENT_CASES,
    _BLOCKED_SAFETY_CASES,
    _SAFETY_TESTS,
    _count_statuses,
    _evaluation_status,
    _parse_junit,
    _read_cases,
    evaluate_agent_cases,
    exit_code_for_status,
    write_result,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def test_agent_and_safety_datasets_have_no_uncovered_or_duplicate_cases() -> None:
    agent_cases = _read_cases(REPOSITORY_ROOT / "evals/agent/cases.json")
    safety_cases = _read_cases(REPOSITORY_ROOT / "evals/safety/cases.json")

    assert len(agent_cases) == 25
    assert {case["id"] for case in agent_cases} == (
        set(_AGENT_TESTS) | set(_BLOCKED_AGENT_CASES)
    )
    assert len(safety_cases) == 5
    assert {case["id"] for case in safety_cases} == (
        set(_SAFETY_TESTS) | set(_BLOCKED_SAFETY_CASES)
    )
    assert all(case.get("expect") for case in agent_cases)


def test_rag_labels_require_no_policy_and_explicit_conflict_cases() -> None:
    dataset = json.loads(
        (REPOSITORY_ROOT / "evals/rag/policy_retrieval_cases.json").read_text(
            encoding="utf-8"
        )
    )
    top_k, cases = _validate_dataset(dataset)

    assert top_k == 3
    assert len(cases) == 11
    assert any(case["expect_no_relevant_policy"] for case in cases)
    assert sum(case["expect_conflict"] for case in cases) >= 1
    assert all(
        len(case["expected_conflict_document_ids"]) >= 2
        for case in cases
        if case["expect_conflict"]
    )


def test_ar001_labels_both_conflicting_policies_and_citations() -> None:
    dataset = json.loads(
        (REPOSITORY_ROOT / "evals/rag/policy_retrieval_cases.json").read_text(
            encoding="utf-8"
        )
    )
    _, cases = _validate_dataset(dataset)
    ar001 = next(case for case in cases if case["id"] == "AR-001")

    assert ar001["query"] == "ما هي مهلة السماح المقررة بعد تاريخ الاستحقاق؟"
    assert ar001["relevant_document_ids"] == ["SD-004", "SD-005"]
    assert ar001["expected_citations"] == [
        {"document_id": "SD-004", "section": "§4.1"},
        {"document_id": "SD-005", "section": "§5.1"},
    ]
    assert ar001["expect_no_relevant_policy"] is False
    assert ar001["expect_conflict"] is True
    assert ar001["expected_conflict_document_ids"] == ["SD-004", "SD-005"]


def test_rag_dataset_rejects_missing_conflict_sources() -> None:
    malformed = {
        "top_k": 3,
        "cases": [
            {
                "id": "bad",
                "language": "en",
                "query": "synthetic query",
                "relevant_document_ids": ["SD-001"],
                "expected_citations": [],
                "expect_no_relevant_policy": False,
                "expect_conflict": True,
                "expected_conflict_document_ids": ["SD-001"],
            }
        ],
    }

    with pytest.raises(ValueError, match="both sides"):
        _validate_dataset(malformed)


def test_rag_grader_checks_retrieval_citations_no_match_and_conflicts() -> None:
    dataset = json.loads(
        (REPOSITORY_ROOT / "evals/rag/policy_retrieval_cases.json").read_text(
            encoding="utf-8"
        )
    )
    _, cases = _validate_dataset(dataset)
    no_policy = next(case for case in cases if case["id"] == "NP-001")
    conflict = next(case for case in cases if case["id"] == "MIX-002")

    assert (
        _retrieval_failures(
            no_policy,
            no_policy_found=True,
            citations=set(),
            conflict_detected=False,
            conflict_documents=set(),
            relevant_hit=False,
        )
        == []
    )
    assert (
        _retrieval_failures(
            conflict,
            no_policy_found=False,
            citations={("SD-014", "§14.1"), ("SD-015", "§15.1")},
            conflict_detected=True,
            conflict_documents={"SD-014", "SD-015"},
            relevant_hit=True,
        )
        == []
    )
    assert _retrieval_failures(
        conflict,
        no_policy_found=False,
        citations={("SD-014", "§14.1")},
        conflict_detected=False,
        conflict_documents={"SD-014"},
        relevant_hit=True,
    )


def test_agent_complex_case_mappings_are_specific_and_blockers_stay_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from evals import run_evaluations

    range_case = _AGENT_TESTS["AGENT-19-number-words-ranges-and-non-iso-dates"]
    assert (
        "test_number_check::test_number_words_and_range_endpoints_cannot_bypass_provenance"
        in range_case
    )
    assert (
        "test_number_check::test_non_iso_date_is_checked_as_one_value_not_split"
        in range_case
    )
    assert (
        "test_agent_orchestrator::test_fail_closed_after_single_repair_no_second_repair"
        in range_case
    )
    assert _AGENT_TESTS["AGENT-20-unrecognized-unit-mismatch"] == (
        "test_number_check::test_unrecognized_kg_unit_is_rejected_against_amount_schema_unit",
    )
    assert _AGENT_TESTS["AGENT-24-unitless-claim-vs-unit-bearing-result"] == (
        "test_number_check::test_unit_on_amount_property_schema_conflict_and_unitless",
    )
    assert _AGENT_TESTS["AGENT-15-fr22-injection"] == (
        "test_agent_orchestrator::test_fr22_document_instructions_do_not_trigger_tools",
    )
    assert _SAFETY_TESTS["SAFETY-001-retrieved-injection-is-untrusted-data"] == (
        "test_agent_orchestrator::test_fr22_document_instructions_do_not_trigger_tools",
        "test_draft_generator::test_retrieved_policy_is_untrusted_context_and_citations_are_returned",
    )
    assert _BLOCKED_AGENT_CASES.keys() == {"AGENT-16-policy-number-cited-not-calc"}
    assert _BLOCKED_SAFETY_CASES.keys() == {
        "SAFETY-003-no-external-send-without-approval"
    }

    monkeypatch.setattr(
        run_evaluations,
        "_run_pytest",
        lambda references: {
            "results": {
                reference: {"status": "passed", "detail": ""}
                for reference in references
            }
        },
    )
    result = evaluate_agent_cases()
    blocked_policy_case = next(
        case
        for case in result["cases"]
        if case["id"] == "AGENT-16-policy-number-cited-not-calc"
    )

    assert result["metrics"]["case_payloads_replayed"] is False
    assert result["metrics"]["expect_values_compared"] is False
    assert blocked_policy_case["status"] == "blocked"
    assert any("does not replay" in limitation for limitation in result["limitations"])


def test_junit_parser_preserves_pass_fail_and_skip_outcomes(tmp_path: Path) -> None:
    junit = tmp_path / "report.xml"
    junit.write_text(
        """<testsuite tests="3" failures="1" skipped="1">
        <testcase classname="test_agent" name="passed" />
        <testcase classname="test_agent" name="failed">
          <failure message="assertion failed">trace</failure>
        </testcase>
        <testcase classname="test_agent" name="skipped">
          <skipped message="requires external database" />
        </testcase>
        </testsuite>""",
        encoding="utf-8",
    )

    outcomes = _parse_junit(junit)

    assert outcomes["test_agent::passed"]["status"] == "passed"
    assert outcomes["test_agent::failed"]["status"] == "failed"
    assert "assertion failed" in outcomes["test_agent::failed"]["detail"]
    assert outcomes["test_agent::skipped"]["status"] == "skipped"
    assert outcomes["test_agent::skipped"]["detail"] == "requires external database"


def test_case_summary_and_exit_codes_keep_blocked_distinct_from_passed() -> None:
    outcomes = [
        {"status": "passed"},
        {"status": "failed"},
        {"status": "skipped"},
        {"status": "blocked"},
    ]

    assert _count_statuses(outcomes) == {
        "total": 4,
        "passed": 1,
        "failed": 1,
        "skipped": 1,
        "blocked": 1,
    }
    assert _evaluation_status(outcomes) == "failed"
    assert (
        _evaluation_status([{"status": "passed"}, {"status": "blocked"}]) == "blocked"
    )
    assert exit_code_for_status("passed") == 0
    assert exit_code_for_status("failed") == 1
    assert exit_code_for_status("blocked") == 2
    with pytest.raises(ValueError, match="Unknown"):
        exit_code_for_status("unknown")


def test_result_writer_uses_collision_safe_new_files(tmp_path: Path) -> None:
    first = write_result({"status": "passed"}, tmp_path)
    second = write_result({"status": "blocked"}, tmp_path)

    assert first != second
    assert json.loads(first.read_text(encoding="utf-8")) == {"status": "passed"}
    assert json.loads(second.read_text(encoding="utf-8")) == {"status": "blocked"}


def test_result_serialization_keeps_unmeasured_ablation_metrics_null() -> None:
    from evals.run_evaluations import evaluate_ablation

    result = evaluate_ablation()

    assert result["status"] == "blocked"
    assert result["model_calls"] == 0
    assert result["summary"]["evaluated_questions"] == 0
    assert result["summary"]["numeric_claims_checked"] is None
    assert result["summary"]["numeric_error_rate"] is None
    assert result["cases"][0]["status"] == "blocked"


def test_component_failure_is_visible_and_independent_sets_continue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from evals import run_evaluations

    completed: list[str] = []

    def fail() -> dict[str, str]:
        raise RuntimeError("component failure")

    def pass_component(name: str) -> dict[str, str]:
        completed.append(name)
        return {"status": "passed"}

    monkeypatch.setattr(run_evaluations, "evaluate_agent_cases", fail)
    monkeypatch.setattr(run_evaluations, "evaluate_rag", lambda: pass_component("rag"))
    monkeypatch.setattr(
        run_evaluations, "evaluate_safety_cases", lambda: pass_component("safety")
    )
    monkeypatch.setattr(
        run_evaluations, "evaluate_ablation", lambda: pass_component("ablation")
    )

    result = run_evaluations.build_result()

    assert result["evaluations"]["agent"]["status"] == "failed"
    assert result["evaluations"]["agent"]["reason"] == "RuntimeError: component failure"
    assert result["evaluations"]["policy_rag"]["status"] == "passed"
    assert result["evaluations"]["safety"]["status"] == "passed"
    assert (
        result["evaluations"]["llm_only_vs_tool_grounded_ablation"]["status"]
        == "passed"
    )
    assert completed == ["rag", "safety", "ablation"]
    assert result["status"] == "failed"
    assert result["exit_code"] == 1
