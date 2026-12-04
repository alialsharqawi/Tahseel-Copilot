# Evaluation

Run the basic T-070 evaluation suite from the repository root, using the project's
Python 3.11 environment and installed backend dependencies:

```bash
python evals/run_evaluations.py
```

The command runs deterministic agent-contract and safety tests, attempts the
policy-retrieval evaluation using the configured multilingual E5 model, records the
LLM-only versus tool-grounded ablation as blocked when its prerequisites are absent,
and writes a new JSON result under `evals/results/`. It never overwrites an earlier
result. Exit code `0` means all evaluations passed; `1` means at least one measured
failure; `2` means one or more evaluations were blocked or skipped. Independent sets
continue after another set fails.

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

The evaluator uses synthetic policy documents and the T-042 parser, chunker,
embeddings, relevance threshold, citations, and conflict marker handling. See
[`rag/README.md`](./rag/README.md) for metric definitions and limitations.

The 25 existing agent cases are all preserved. Twenty-four executable synthetic
case payloads are replayed through the real T-043 orchestrator with scripted model
outputs and read-only fake tools; each declared `expect` value is compared to an
observed result. Mapped backend regression tests run independently. These
deterministic contracts are not measured production accuracy. See
[`agent/README.md`](./agent/README.md).

The suite includes six documented safety cases. SAFETY-003 exercises T-049's
approval guard; it does not claim that a send or execution endpoint exists. The
PostgreSQL tenant-isolation case requires `TEST_DATABASE_URL`. The LLM-only ablation
is also reported as blocked until the external-model call and the tool-grounded
production-agent dependencies are explicitly available. See
[`safety/README.md`](./safety/README.md) and
[`ablation/README.md`](./ablation/README.md).

T-070 remains incomplete: AGENT-16's T-042/T-044 integration is blocked, the basic
ablation cannot run until T-044's production calculation tools and an authorized
LLM configuration are available, and answer groundedness is unmeasured. SAFETY-006
exercises pgvector tenant isolation when `TEST_DATABASE_URL` is configured; local
runs without it report that case as skipped. The measured local RAG adapter does not
prove pgvector tenant isolation. Agent replays and RAG results are synthetic
evidence, not live-model accuracy or answer-groundedness measurements.

Blocked/skipped outcomes are not passes. CI treats exit code 2 as an expected
incomplete-evaluation warning while still failing on measured failures (exit code 1);
the JSON artifact preserves each case status and the overall blocked result.
Generated result files are not checked in; retrieve the CI artifact for a durable,
commit- and model-revision-specific result. Targets in the Technical Strength
document are goals, not measured outcomes.
