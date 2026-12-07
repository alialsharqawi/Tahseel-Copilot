# LLM-only versus tool-grounded ablation

The required comparison is defined in PRD §26 and FR-36: use the same questions
and synthetic source data for an LLM given raw CSV content and for the
tool-grounded Tahseel system, then independently check numeric claims against
deterministic expected values.

The unified runner records this evaluation as **blocked** on `T-070`. Production
calculation and tool-grounded copilot paths (`T-044` `register_domain_tools`,
`T-042` `register_policy_tool`, and `/copilot/ask`) are implemented on `main`, so
only **`T-071`** (live baseline execution with an authorized `OPENROUTER_API_KEY`)
remains before measuring the comparison for `T-071` and `T-092`. The runner does
not make paid or external model calls automatically and populates structured `null`
comparison placeholders (`comparison.llm_only` and `comparison.tool_grounded`) until
measured by `T-071`; no skipped baseline is counted as a pass or as zero errors.

To complete this evaluation in `T-071`, select the approved synthetic
CSV/questions and independently verify expected deterministic figures, then run
with an explicitly authorized `OPENROUTER_API_KEY` (`LLMClient` baseline vs
tool-grounded `run_agent` / `/copilot/ask`). Do not send real customer data or
secrets to a provider. The full evaluation protocol and measured results belong here
only after `T-071` executes.
