# Agent evaluation (T-043 semantics)

`cases.json` preserves 25 synthetic T-043 cases (FR-19, FR-21, FR-22, FR-27,
D13, D48). The unified runner executes mapped backend regression tests and
replays each executable case payload through the real `run_agent` orchestrator.
The replay uses each case's question, synthetic tool fixtures, and scripted model
outputs, with deterministic fake LLM responses and schema-validated read-only
tools. Every field in the case's `expect` object is compared with an observation
from the run; an expectation without an observer fails closed.

AGENT-16 remains blocked because T-042 retrieval is not registered with the T-043
orchestrator and T-044 production calculation tools are not implemented. It is
not counted as a replay pass.

The replays and mapped regressions are synthetic contract evidence, not live-model
accuracy or production-answer measurements. No provider calls are made. Audit
inspection is in memory only; raw fixture values are not written to evaluation
results.
