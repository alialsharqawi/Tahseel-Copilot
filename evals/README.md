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

The 25 existing agent cases are all preserved and linked to focused backend tests
for T-043 behavior. These scripted/deterministic contracts are not measured
production accuracy. See [`agent/README.md`](./agent/README.md).

The suite includes five documented safety cases. A missing T-049 approval gate is
reported as blocked rather than treated as a successful send-approval test.
The LLM-only ablation is also reported as blocked until the external-model call and
the tool-grounded production-agent dependencies are explicitly available. See
[`safety/README.md`](./safety/README.md) and
[`ablation/README.md`](./ablation/README.md).

Generated result files are local evaluation evidence, not checked-in example data.
Targets in the Technical Strength document are goals, not measured outcomes.
