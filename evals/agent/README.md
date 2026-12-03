# Agent evaluation (T-043 semantics)

`cases.json` contains 25 preserved synthetic T-043 cases (FR-19, FR-21, FR-22,
FR-27, D13, D48). Run them with
[`python evals/run_evaluations.py`](../README.md). The unified runner maps each
case to one or more focused backend regression tests and reports each case,
its test evidence, and any blocker. No production model is called.

The runner does **not** replay the JSON `question`, `synthetic_tool_results`, or
`scripted_model_outputs`, and does not compare values in each `expect` object.
Its per-case status means only that the mapped backend regression tests passed.
This is not yet a direct execution harness for the declarative case payloads; the
result records `case_payloads_replayed: false` and `expect_values_compared: false`.

This is a deterministic contract evaluation, not a live agent accuracy score.
The cases cover normal completion, registered and unknown tools, invocation caps,
numeric provenance and repair, units, dates and identifiers, audit privacy,
metering, and injection handling. All fixtures are synthetic.

`AGENT-16-policy-number-cited-not-calc` is currently blocked: T-042 retrieval is
not registered with the T-043 orchestrator, and T-044 production calculation tools
are not implemented. The runner does not claim that this integration has been
tested.
