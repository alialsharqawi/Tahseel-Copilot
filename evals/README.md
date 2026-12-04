# Evaluation

Run the basic T-070 evaluation suite from the repository root, using the project's
Python environment:

```text
python evals\run_evaluations.py
```

The command runs deterministic agent-contract and safety tests, attempts the
policy-retrieval evaluation using the configured multilingual E5 model, records the
LLM-only versus tool-grounded ablation as blocked when its prerequisites are absent,
and writes a new JSON result under `evals/results/`. It never overwrites an earlier
result. Exit code `0` means all evaluations passed; `1` means at least one measured
failure; `2` means one or more evaluations were blocked or skipped. Independent sets
continue after another set fails.

The runner makes no live LLM requests and does not download embedding weights. The
retrieval evaluation needs the configured model already cached locally. It uses
synthetic policy documents and the T-042 parser, chunker, embeddings, relevance
threshold, citations, and conflict marker handling. See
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

T-070 remains incomplete: AGENT-16's T-042/T-044 integration is blocked, the
PostgreSQL tenant-retrieval test requires `TEST_DATABASE_URL`, and the basic
ablation cannot run until T-044's production calculation tools and an authorized
LLM configuration are available. The measured local RAG adapter does not prove
pgvector tenant isolation. Agent replays and RAG results are synthetic evidence,
not live-model accuracy or answer-groundedness measurements.

Generated result files are local evaluation evidence, not checked-in example data.
Targets in the Technical Strength document are goals, not measured outcomes.
