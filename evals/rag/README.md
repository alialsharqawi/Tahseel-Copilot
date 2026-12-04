# Policy retrieval evaluation

The T-070 runner evaluates the 10 existing relevant-policy queries plus one
no-policy query. It uses the repository's synthetic Markdown policy corpus and the
configured multilingual E5 model; no live LLM answer is generated or graded.

The runner reuses T-042's policy parsing, chunking, cosine relevance threshold,
citation format, and declared-conflict detection. Its local in-memory adapter avoids
requiring PostgreSQL, but it does not exercise the production pgvector tenant filter.
The separate `SAFETY-006` integration test invokes policy retrieval against
tenant-scoped PostgreSQL access and asserts that citations contain only the querying
tenant's policy document; it requires `TEST_DATABASE_URL`.
Model loading is offline: the model must already be cached. If it is unavailable,
the query cases are reported as blocked, with no lexical or synthetic-vector fallback.

## Labels and metrics

Expected document and section citations in `policy_retrieval_cases.json` are checked
against the corresponding synthetic source headings. `NP-001` is taken from
`no_policy_questions.md`; its expectation is no relevant policy and no citation.
`EN-001` (SD-010/SD-011) and `MIX-002` (SD-014/SD-015) are explicitly marked
conflicts by the source documents and must return conflict citations requiring
human review.

- **Recall@k:** labeled relevant document IDs returned above T-042's minimum
  relevance threshold divided by all labeled relevant document IDs.
- **Query hit rate@k:** positive queries retrieving at least one relevant document
  divided by positive queries.
- **Citation precision/recall:** exact `(document ID, section)` label matches among
  returned/expected citations.
- **Exact citation case accuracy:** positive queries for which the set of returned
  citations exactly equals the labeled set.
- **No-policy correct rate:** no-policy queries correctly returning no relevant
  policy divided by no-policy queries.
- **Conflict detection:** true/false positives and false negatives against explicit
  source conflict labels.

No answer groundedness or natural-language refusal metric is produced because this
evaluation does not call an LLM. Retrieval outcomes are synthetic corpus evidence,
not policy authority or production accuracy.
