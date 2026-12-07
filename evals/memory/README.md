# Customer memory recall evaluation

Run `python evals/memory/evaluate_memory_retrieval.py` from the repository root
(or `python evals/run_evaluations.py`, which reports it under `memory_rag`)
with the backend requirements installed and the configured multilingual E5 model
available locally (`DEFAULT_MIN_RELEVANCE = 0.83`). Cases and notes are synthetic.
The current set covers English, Arabic, and mixed Arabic/English questions about
prior agreements; results are a small curated baseline, not a production-quality claim.

The recall service always includes up to three recent notes in normal operation.
This evaluation sets `recent_count=0` so Recall@3 measures semantic retrieval
rather than recent-note inclusion.
