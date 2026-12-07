# Evaluation

Run the basic T-070 evaluation suite from the repository root, using the project's
Python 3.11 environment and installed backend dependencies:

```bash
python evals/run_evaluations.py
```

The command runs deterministic agent-contract and safety tests, attempts the
policy-retrieval and customer-memory recall evaluations using the configured
multilingual E5 model (`0.8365` policy / `0.83` memory thresholds), records the
LLM-only versus tool-grounded ablation as blocked until `T-071` runs against an
authorized `OPENROUTER_API_KEY`, and writes a new JSON result under
`evals/results/`. It never overwrites an earlier result. Exit code `0` means all
evaluations passed; `1` means at least one measured failure; `2` means one or
more evaluations were blocked or skipped. Independent sets continue after another
set fails.

The runner makes no live LLM requests and does not download embedding weights. The
retrieval evaluation needs the configured model already cached locally. CI caches
`intfloat/multilingual-e5-small` at immutable revision
`614241f622f53c4eeff9890bdc4f31cfecc418b3` before running the harness; its revision
and source commit are recorded in the result JSON. CI uploads that JSON as the
`t070-evaluation-<run-id>-<run-attempt>` workflow artifact, so generated results
remain available even though `evals/results/` is gitignored. To reproduce CI
retrieval results locally, set `EMBEDDING_MODEL_REVISION` to the same revision and
pre-cache that exact model revision before running the offline harness:

```bash
python - <<'PY'
from huggingface_hub import snapshot_download

snapshot_download(
    repo_id="intfloat/multilingual-e5-small",
    revision="614241f622f53c4eeff9890bdc4f31cfecc418b3",
    allow_patterns=[
        "1_Pooling/config.json",
        "config.json",
        "model.safetensors",
        "modules.json",
        "sentence_bert_config.json",
        "sentencepiece.bpe.model",
        "special_tokens_map.json",
        "tokenizer.json",
        "tokenizer_config.json",
    ],
)
PY
```

The policy evaluator uses synthetic policy documents and `origin/main`'s calibrated
T-042 parser, hierarchical section headings, chunker, embeddings (`0.8365`
minimum cosine relevance), citation format, and declared-conflict detection, plus
all 10 out-of-scope queries (`NP-001..NP-010`) from `rag/no_policy_questions.md`
for honest refusal reporting. The memory evaluator exercises the curated 3-case
synthetic recall suite (`0.83` threshold). See [`rag/README.md`](./rag/README.md)
and [`memory/README.md`](./memory/README.md) for metric definitions and limitations.

All **25/25** synthetic agent cases are preserved and executable. Every payload
replays through the real T-043 orchestrator (`AGENT-16` directly wires
`register_policy_tool` and `register_domain_tools` alongside `fake_lookup` cases)
and every declared `expect` value is compared to an observed result. Mapped backend
regression tests (including `test_mission3_copilot_and_rag`) run independently.
These deterministic replays are synthetic contract evidence, not measured
production accuracy. See [`agent/README.md`](./agent/README.md).

The suite includes **7** documented safety cases covering FR-22 prompt injection
(EN/AR fixtures through ingestion, retrieval, `/agent/ask`, and `/copilot/ask`),
cross-tenant isolation across records, Copilot threads, tasks, and audit logs,
T-049/T-050 `POST /api/v1/tasks` approval enforcement, read-only tool boundaries,
`pgvector` tenant-scoped retrieval, and Mission 4 / T-051 FR-24 compliance,
dispute, and reminder-cap guardrails. PostgreSQL-backed checks in `SAFETY-001`,
`SAFETY-002`, `SAFETY-004`, `SAFETY-005`, and `SAFETY-006` require `TEST_DATABASE_URL` (and
`TAHSEEL_APP_DB_PASSWORD` for migration `0009`). The LLM-only vs tool-grounded
ablation (`T-071`) stays reported as blocked with `null` comparison metrics until
explicitly run with an authorized `OPENROUTER_API_KEY`. See
[`safety/README.md`](./safety/README.md) and
[`ablation/README.md`](./ablation/README.md).

Remaining limitations: `T-071` live ablation (`OPENROUTER_API_KEY`) and answer
groundedness are not measured by this offline runner. PostgreSQL safety checks are
skipped when `TEST_DATABASE_URL` is unset, and the in-memory RAG/memory adapters do
not replace PostgreSQL `pgvector` tenant isolation checks (`SAFETY-006`). Agent
replays, RAG, memory, and safety suites are synthetic evidence, not live-model
accuracy or production-safety certification.

Blocked/skipped outcomes are not passes. CI treats exit code 2 as an expected
incomplete-evaluation warning while still failing on measured failures (exit code 1);
the JSON artifact preserves each case status and the overall blocked result.
Generated result files are not checked in; retrieve the CI artifact for a durable,
commit- and model-revision-specific result. Targets in the Technical Strength
document are goals, not measured outcomes.
