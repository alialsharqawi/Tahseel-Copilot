from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from evals.agent.replay import (
    expectation_mismatches,
    observe_case_expectations,
    run_agent_case,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BLOCKED_CASE_IDS = {"AGENT-16-policy-number-cited-not-calc"}
_DATASET = json.loads(
    (REPOSITORY_ROOT / "evals/agent/cases.json").read_text(encoding="utf-8")
)
_EXECUTABLE_CASES = [
    case for case in _DATASET["cases"] if case["id"] not in BLOCKED_CASE_IDS
]


@pytest.mark.parametrize(
    "case",
    _EXECUTABLE_CASES,
    ids=lambda case: case["id"],
)
def test_agent_case_payload_replay(case: dict[str, Any]) -> None:
    replay = run_agent_case(case)
    observed = observe_case_expectations(case, replay)

    mismatches = expectation_mismatches(case["expect"], observed)

    assert not mismatches, f"{case['id']} expectation mismatches: {mismatches}"


def test_agent_replay_rejects_expectations_without_an_observer() -> None:
    with pytest.raises(ValueError, match="Unobserved expectation fields"):
        expectation_mismatches(
            {"not_yet_measured": True},
            {},
        )


def test_agent_replay_rejects_exhausted_scripted_outputs() -> None:
    case = {
        "id": "AGENT-REPLAY-EMPTY-SCRIPT",
        "question": "What is outstanding?",
        "synthetic_tool_results": [],
        "scripted_model_outputs": [],
        "expect": {},
    }

    with pytest.raises(RuntimeError, match="exhausted scripted_model_outputs"):
        run_agent_case(case)
