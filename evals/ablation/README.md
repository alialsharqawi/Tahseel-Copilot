# LLM-only versus tool-grounded ablation

The required comparison is defined in PRD §26 and FR-36: use the same questions
and synthetic source data for an LLM given raw CSV content and for the
tool-grounded Tahseel system, then independently check numeric claims against
deterministic expected values.

The unified runner records this evaluation as **blocked** on this branch. It does
not make paid or external model calls, and T-044 production calculation tools are
not implemented. Therefore it cannot produce an honest apples-to-apples comparison.
The result uses `null` for unmeasured numeric metrics; no skipped baseline is counted
as a pass or as zero errors.

To complete this evaluation, implement and review the T-044 tool-grounded path,
select the approved synthetic CSV/questions and independently verify expected
figures, then explicitly authorize the configured `LLMClient` baseline. Do not
send real customer data or secrets to a provider. The full evaluation protocol and
any measured results belong here only after those prerequisites are met.
