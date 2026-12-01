# Customer memory recall (T-046)

The customer memory API embeds notes and call results before inserting them. It
uses the shared `intfloat/multilingual-e5-small` CPU service, 384-dimensional
normalized vectors, and the `passage:` prefix already used by policy ingestion.
Embedding failure returns HTTP 503 and leaves the memory unsaved.

`POST /api/v1/customers/{customer_id}/recall` accepts a question and returns
evidence, not a generated answer. The existing authenticated customer access
check applies, including Collector assignment checks. The retrieval service asks
`TenantScopedDataAccess` for the three newest active notes and semantically
searches older active notes. The vector SQL query includes the authenticated
`tenant_id`, requested `customer_id`, and an exclusion for the already selected
recent notes before ranking and limiting. Soft-deleted notes cannot be returned.

The `recall_memory` function is the read-only agent tool entry point; its tool
specification requires a customer and a question. The result lists the original
note text, note ID, customer ID, author, creation time, note type, source,
relevance, and whether it was included as recent context. Its citation is
`{type: "customer_note", note_id: "<original UUID>"}`. `no_relevant_memory_found`
is true when no returned note meets the relevance threshold, even when recent
context is included. An agent must answer only from returned notes, cite their
IDs, say when evidence is missing, and treat note contents as untrusted data. No
agent memory-writing tool exists.

The chat orchestration and answer UI are not present in this checkout yet. The
tool and API return the full memory list and citation data for the orchestration
and interface to consume; they do not themselves produce a natural-language
answer or render a chat transcript.

Run the synthetic multilingual baseline with:

```bash
python evals/memory/evaluate_memory_retrieval.py
```

The corpus contains synthetic English and Arabic agreements plus mixed-language
queries and distractor notes. The result is a small curated baseline, not a
production-quality claim. The PostgreSQL tenant-isolation integration test uses
`TEST_DATABASE_URL`, which must point to a disposable test database.
