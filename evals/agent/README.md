# Agent evaluation (T-043 semantics)

`cases.json` preserves all 25 synthetic T-043 cases (FR-19, FR-21, FR-22, FR-27,
D13, D48, D63). The unified runner executes mapped backend regression tests and
replays all **25/25** case payloads through the real `run_agent` orchestrator.
Cases `AGENT-01`–`AGENT-15` and `AGENT-17`–`AGENT-25` use deterministic fake LLM
responses and schema-validated read-only tools (`AGENT-07` tests ambiguous
European-style `1.234,56` restated canonically as `1234.56`), while `AGENT-16`
directly registers `origin/main`'s real `register_policy_tool` / `retrieve_policy`
and `register_domain_tools` to verify that cited policy numbers require citations
and cannot substitute for a missing calculation tool. Every field in the case's
`expect` object is compared with an observation from the run; an expectation
without an observer fails closed.

The replays and mapped regressions are synthetic contract evidence, not live-model
accuracy or production-answer measurements. No provider calls are made. Audit
inspection is in memory only; raw fixture values are not written to evaluation
results.
