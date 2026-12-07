# Policy retrieval evaluation

The T-070 runner evaluates the 10 existing relevant-policy queries in
`policy_retrieval_cases.json` plus all 10 out-of-scope queries (`NP-001..NP-010`)
from `no_policy_questions.md`. It uses the repository's synthetic Markdown policy
corpus (`data/policies/SD-*.md`) and the configured multilingual E5 model; no live
LLM answer is generated or graded.

The runner reuses `origin/main`'s calibrated T-042 policy parser, hierarchical
section headings (such as `SD-004 — §4.1 (العربية)`), sentence-boundary chunker
(omitting empty language-header-only chunks), calibrated cosine relevance
threshold (`DEFAULT_MIN_RELEVANCE = 0.8365`, Decision Log D63), retrieval, citation
format, and declared-conflict detection.

The local in-memory adapter avoids requiring PostgreSQL, but it does not exercise
the production pgvector tenant filter.
The separate `SAFETY-006` integration test invokes policy retrieval against
tenant-scoped PostgreSQL access and asserts that citations contain only the querying
tenant's policy document; it requires `TEST_DATABASE_URL`.
Model loading is offline: the model must already be cached. If it is unavailable,
the query cases are reported as blocked, with no lexical or synthetic-vector fallback.

## Labels and metrics

Expected hierarchical document and section citations in `policy_retrieval_cases.json`
are checked against the corresponding synthetic source headings. Out-of-scope refusal
(`no_policy_correct_rate`) is measured honestly across **all 10** queries
(`NP-001..NP-010`) from `no_policy_questions.md` rather than cherry-picking `NP-001`
alone: 9/10 (`0.9`) refuse cleanly at `0.8365`, while `NP-009` scores above threshold
against `SD-008` / `SD-003` and is reported transparently in `no_policy_questions`
and `no_policy_correct_rate`. `EN-001` (SD-010/SD-011), `AR-001` (SD-004/SD-005),
and `MIX-002` (SD-014/SD-015) are explicitly marked conflicts by the source documents
and must return conflict citations requiring human review.

- **Recall@k:** labeled relevant document IDs returned above T-042's minimum
  relevance threshold divided by all labeled relevant document IDs.
- **Query hit rate@k:** positive queries retrieving at least one relevant document
  divided by positive queries.
- **Context relevance:** retrieved relevant document IDs divided by retrieved
  document IDs across positive queries.
- **Citation precision/recall:** exact `(document ID, section)` label matches among
  returned/expected citations.
- **Exact citation case accuracy:** positive queries for which the set of returned
  citations exactly equals the labeled set.
- **No-policy correct rate:** out-of-scope queries across all 10 `NP-001..NP-010`
  questions in `no_policy_questions.md` correctly returning
  `no_relevant_policy_found=true` divided by 10 (`9/10 = 0.9` at `0.8365`).
- **Conflict detection:** true/false positives and false negatives against explicit
  source conflict labels.

No answer groundedness or natural-language refusal metric is produced because this
evaluation does not call an LLM. Retrieval outcomes are synthetic corpus evidence,
not policy authority or production accuracy. A case passing means its labeled
citations, no-policy outcome, and conflict expectation were met; precision and
exact-citation metrics are still reported separately and may expose over-retrieval.
