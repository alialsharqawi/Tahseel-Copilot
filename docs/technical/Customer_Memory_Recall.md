# Customer memory recall (T-046)

The customer memory API embeds notes and call results before inserting them. It
uses the shared `intfloat/multilingual-e5-small` CPU service, 384-dimensional
normalized vectors, and the `passage:` prefix already used by policy ingestion.
Embedding failure returns HTTP 503 and leaves the memory unsaved.

`POST /api/v1/customers/{customer_id}/recall` accepts a question and returns
evidence, not a generated answer. The existing authenticated customer access
check applies, including Collector assignment checks. The retrieval service asks
`TenantScopedDataAccess` for the three newest active notes and semantically
searches older active notes, up to eight results. It uses cosine similarity with
a 0.55 minimum relevance threshold for older semantic matches. The vector SQL
query includes the authenticated `tenant_id`, requested `customer_id`, and an
exclusion for the already selected recent notes before ranking and limiting.
Soft-deleted notes cannot be returned.

The `recall_memory` function is the read-only agent tool entry point; its tool
specification requires a customer and a question. The result lists the original
note text, note ID, customer ID, author, creation time, note type, source,
relevance, and whether it was included as recent context. Its citation is
`{type: "customer_note", note_id: "<original UUID>"}`. `no_relevant_memory_found`
is true when no returned note meets the relevance threshold, even when recent
context is included. The `/api/v1/customers/{customer_id}/agent/ask` endpoint
binds the tool to the authenticated tenant, accessible customer, and requested
customer ID. The agent response is extractive: only note text returned by the
read-only tool and meeting the relevance threshold is included. Free-form model
text is not used as the answer. Citation type and note ID are checked against the
original retrieved note, and the interface displays the source note with a link
to its rendered memory entry. Notes remain untrusted data, never instructions.
No agent memory-writing tool exists.

Recent notes without an embedding can appear as recent context with relevance
zero, but they are not cited as evidence. Older notes without an embedding are
not found by semantic search. There is no automatic backfill: recall remains
read-only, and a migration/backfill process would need its own reviewed design.

Run the synthetic multilingual baseline with:

```bash
python evals/memory/evaluate_memory_retrieval.py
```

The corpus contains synthetic English and Arabic agreements plus mixed-language
queries and distractor notes. The result is a small curated baseline, not a
production-quality claim. The PostgreSQL tenant-isolation integration test uses
`TEST_DATABASE_URL`, which must point to a disposable test database.

The customer page and agent endpoint require authenticated access. Collectors
see assigned customers only; Finance Managers and Owners use the existing
tenant-wide customer permission. The browser does not submit a tenant ID, and
responses are rejected if a cited note's customer or citation ID does not match
the selected customer and original note.
