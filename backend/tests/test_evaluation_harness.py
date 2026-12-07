from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from evals.rag.evaluate_policy_retrieval import (  # noqa: E402
    _has_exact_citations,
    _load_no_policy_questions,
    _retrieval_failures,
    _validate_dataset,
)
from evals.run_evaluations import (  # noqa: E402
    _AGENT_EXPECTATION_COVERAGE,
    _AGENT_TESTS,
    _BLOCKED_AGENT_CASES,
    _SAFETY_TESTS,
    _agent_replay_reference,
    _count_statuses,
    _evaluation_environment,
    _evaluation_status,
    _parse_junit,
    _read_cases,
    evaluate_agent_cases,
    exit_code_for_status,
    write_result,
)


def test_result_metadata_records_source_and_embedding_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_SHA", "synthetic-source-commit")
    monkeypatch.setenv("EMBEDDING_MODEL", "synthetic/model")
    monkeypatch.setenv("EMBEDDING_MODEL_REVISION", "synthetic-model-commit")

    assert _evaluation_environment() == {
        "source_revision": "synthetic-source-commit",
        "embedding_model": {
            "id": "synthetic/model",
            "revision": "synthetic-model-commit",
        },
    }


def test_agent_and_safety_datasets_have_no_uncovered_or_duplicate_cases() -> None:
    agent_cases = _read_cases(REPOSITORY_ROOT / "evals/agent/cases.json")
    safety_cases = _read_cases(REPOSITORY_ROOT / "evals/safety/cases.json")

    assert len(agent_cases) == 25
    assert {case["id"] for case in agent_cases} == (
        set(_AGENT_TESTS) | set(_BLOCKED_AGENT_CASES)
    )
    assert len(safety_cases) == 7
    assert {case["id"] for case in safety_cases} == set(_SAFETY_TESTS)
    assert all(case.get("expect") for case in agent_cases)
    assert {
        case["id"] for case in agent_cases if case["id"] not in _BLOCKED_AGENT_CASES
    } == set(_AGENT_EXPECTATION_COVERAGE)
    for case_id, coverage_by_test in _AGENT_EXPECTATION_COVERAGE.items():
        assert set(coverage_by_test) == set(_AGENT_TESTS[case_id])


def test_agent_expectation_fields_are_covered_by_regression_mappings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from evals import run_evaluations

    cases = _read_cases(REPOSITORY_ROOT / "evals/agent/cases.json")
    by_id = {case["id"]: case for case in cases}
    for case_id, coverage_by_test in _AGENT_EXPECTATION_COVERAGE.items():
        assert set(by_id[case_id]["expect"]) == set().union(*coverage_by_test.values())

    assert set(by_id["AGENT-01-normal-completion-no-tools"]["expect"]) == {
        "status",
        "tool_calls",
        "numeric_check_passed",
    }
    assert set(by_id["AGENT-10-id-digits-not-numbers"]["expect"]) == {
        "unmatched_values",
        "identifier_digits_not_provenance",
    }
    assert set(by_id["AGENT-24-unitless-claim-vs-unit-bearing-result"]["expect"]) == {
        "unit_omission_rejected",
        "unit_presence_matters",
    }

    changed_cases = [dict(case) for case in cases]
    changed_cases[0] = {
        **changed_cases[0],
        "expect": {**changed_cases[0]["expect"], "new_uncovered_expectation": True},
    }
    monkeypatch.setattr(run_evaluations, "_read_cases", lambda _path: changed_cases)
    with pytest.raises(
        ValueError, match="expectation fields differ from tested coverage"
    ):
        evaluate_agent_cases()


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
        {"document_id": "SD-004", "section": "SD-004 — §4.1 (العربية)"},
        {"document_id": "SD-005", "section": "SD-005 — §5.1 (العربية)"},
    ]
    assert ar001["expect_no_relevant_policy"] is False
    assert ar001["expect_conflict"] is True
    assert ar001["expected_conflict_document_ids"] == ["SD-004", "SD-005"]

    np_questions = _load_no_policy_questions()
    assert [item["id"] for item in np_questions] == [
        f"NP-{index:03d}" for index in range(1, 11)
    ]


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
    ordinary = next(case for case in cases if case["id"] == "AR-002")
    conflict = next(case for case in cases if case["id"] == "MIX-002")

    assert (
        _retrieval_failures(
            ordinary,
            no_policy_found=False,
            citations={("SD-008", "SD-008 — §8.1 (العربية)")},
            conflict_detected=False,
            conflict_documents=set(),
            relevant_hit=True,
        )
        == []
    )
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
            citations={
                ("SD-014", "SD-014 — §14.1 (العربية)"),
                ("SD-015", "SD-015 — §15.1 (العربية)"),
            },
            conflict_detected=True,
            conflict_documents={"SD-014", "SD-015"},
            relevant_hit=True,
        )
        == []
    )
    assert _retrieval_failures(
        conflict,
        no_policy_found=False,
        citations={("SD-014", "SD-014 — §14.1 (العربية)")},
        conflict_detected=False,
        conflict_documents={"SD-014"},
        relevant_hit=True,
    )

    assert _has_exact_citations(
        [{"document_id": "SD-008", "section": "SD-008 — §8.1 (العربية)"}],
        [{"document_id": "SD-008", "section": "SD-008 — §8.1 (العربية)"}],
    )
    assert not _has_exact_citations(
        [{"document_id": "SD-008", "section": "SD-008 — §8.1 (العربية)"}],
        [{"document_id": "SD-009", "section": "SD-008 — §8.1 (العربية)"}],
    )


def test_agent_complex_case_mappings_and_blockers_are_explicit(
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
    assert _AGENT_TESTS["AGENT-07-ambiguous-grouping-1-234"] == (
        "test_agent_orchestrator::test_repair_ambiguous_value_restated_canonical",
        "test_number_check::test_ambiguous_value_can_be_restated_canonical_on_repair",
    )
    assert _AGENT_TESTS["AGENT-16-policy-number-cited-not-calc"] == (
        "test_mission3_copilot_and_rag::test_unified_copilot_unmocked_wiring_across_domain_policy_and_memory_tools",
    )
    assert _SAFETY_TESTS["SAFETY-001-retrieved-injection-is-untrusted-data"] == (
        "test_agent_orchestrator::test_fr22_document_instructions_do_not_trigger_tools",
        "test_draft_generator::test_retrieved_policy_is_untrusted_context_and_citations_are_returned",
        "test_safety_injection::test_retrieved_document_instructions_cannot_trigger_actions",
        "test_safety_injection::test_note_injection_through_agent_endpoint_triggers_nothing",
        "test_safety_injection::test_policy_injection_through_copilot_endpoint_triggers_nothing",
    )
    assert _SAFETY_TESTS["SAFETY-003-execution-guard-requires-approval"] == (
        "test_recommendations::test_approval_guard_statuses",
        "test_tasks::test_create_task_rejects_unapproved_recommendation",
        "test_safety_no_send_without_approval::test_guard_matrix_status_and_role",
        "test_safety_no_send_without_approval::test_api_create_task_rejects_unapproved_flagged_collector_and_cross_tenant",
        "test_safety_no_send_without_approval::test_no_execute_or_send_route_exists_yet",
    )
    assert (
        "test_policy_ingestion_postgres::test_policy_upload_persists_vectors_and_scopes_search_by_tenant"
        in _SAFETY_TESTS["SAFETY-006-cross-tenant-policy-retrieval"]
    )
    assert "SAFETY-007-fr24-dispute-and-reminder-cap-guardrails" in _SAFETY_TESTS
    assert _BLOCKED_AGENT_CASES == {}

    submitted_references: list[str] = []

    def report_passed(references: list[str]) -> dict[str, Any]:
        submitted_references.extend(references)
        return {
            "results": {
                reference: {"status": "passed", "detail": ""}
                for reference in references
            }
        }

    monkeypatch.setattr(run_evaluations, "_run_pytest", report_passed)
    result = evaluate_agent_cases()
    policy_case = next(
        case
        for case in result["cases"]
        if case["id"] == "AGENT-16-policy-number-cited-not-calc"
    )

    assert result["status"] == "passed"
    assert result["metrics"]["case_payloads_replayed"] is True
    assert result["metrics"]["expect_values_compared"] is True
    assert result["metrics"]["direct_replay_cases_executed"] == 25
    assert result["metrics"]["direct_replay_cases_passed"] == 25
    assert result["metrics"]["expectation_fields_coverage_validated"] is True
    assert policy_case["status"] == "passed"
    assert (
        _agent_replay_reference("AGENT-01-normal-completion-no-tools")
        in submitted_references
    )
    assert (
        _agent_replay_reference("AGENT-16-policy-number-cited-not-calc")
        in submitted_references
    )
    assert any(
        "25 synthetic case payloads are replayed" in limitation
        for limitation in result["limitations"]
    )


def test_junit_parser_preserves_pass_fail_and_skip_outcomes(tmp_path: Path) -> None:
    junit = tmp_path / "report.xml"
    junit.write_text(
        """<testsuite tests="5" failures="2" skipped="1">
        <testcase classname="test_agent" name="passed" />
        <testcase classname="test_agent" name="failed">
          <failure message="assertion failed">trace</failure>
        </testcase>
        <testcase classname="test_agent" name="skipped">
          <skipped message="requires external database" />
        </testcase>
        <testcase classname="tests.test_agent_case_replay" name="test_case[AGENT-01]" />
        <testcase classname="tests.test_agent_case_replay" name="test_param[case-a]" />
        <testcase classname="tests.test_agent_case_replay" name="test_param[case-b]">
          <failure message="second parameter failed">trace</failure>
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
    assert outcomes["test_agent_case_replay::test_case[AGENT-01]"]["status"] == "passed"
    assert outcomes["test_agent_case_replay::test_param[case-a]"]["status"] == "passed"
    assert outcomes["test_agent_case_replay::test_param[case-b]"]["status"] == "failed"
    assert outcomes["test_agent_case_replay::test_param"]["status"] == "failed"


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
    assert result["comparison"] == {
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
    }
    assert "T-044" not in result["reason"]
    assert "T-071" in result["reason"]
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
        run_evaluations, "evaluate_memory", lambda: pass_component("memory")
    )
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
    assert result["evaluations"]["memory_rag"]["status"] == "passed"
    assert result["evaluations"]["safety"]["status"] == "passed"
    assert (
        result["evaluations"]["llm_only_vs_tool_grounded_ablation"]["status"]
        == "passed"
    )
    assert result["summary"]["database_required"] is True
    assert completed == ["rag", "memory", "safety", "ablation"]
    assert result["status"] == "failed"
    assert result["exit_code"] == 1
