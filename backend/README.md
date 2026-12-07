# Backend

FastAPI application for authentication, tenant isolation, receivables, policy rules, agent tools, and audit logging.

## Data import (T-030)

`POST /api/v1/imports/preview` accepts multipart fields `file`, `mapping` (a JSON
object from standard Tahseel field names to source headers), and `report_date`.
It also accepts optional `payments_file` and `payments_mapping` fields. The
payments mapping uses `invoice_number`, `payment_date`, and `amount`; multiple
rows can refer to the same invoice.
It accepts `.csv` and `.xlsx`/`.xlsm` files up to 10 MiB and 10,000 data rows.
CSV decoding tries UTF-8, Windows Arabic (CP1256), Windows Western (CP1252), and
Latin-1. Required fields are `customer_name`, `invoice_number`, `invoice_date`,
`due_date`, and `invoice_amount`. Optional fields are `paid_amount`,
`payment_date`, `sales_rep`, `payment_terms`, `phone`, `email`, and `status`
(`open`, `paid`, or `disputed`). Egyptian spreadsheet normalization (D60) strips
currency prefixes/suffixes (`EGP`, `L.E.`, `LE`, `ج.م`, `جنيه`) and
thousand-separator commas from amounts and accepts flexible `DD/MM/YYYY`,
`DD-MM-YYYY`, and `MM/DD/YYYY` date formats alongside ISO `YYYY-MM-DD`.
Files with duplicate source-column headers are rejected; rename repeated
columns before uploading so each source value remains unambiguous.

The preview response gives the original `source_headers` in file order, row
counts, row/field errors, unmapped-column warnings, mapped rows, and counts plus
the as-of outstanding balance calculated by T-013. Preview does not write
customers, invoices, or payments. Parsed rows are stored in a server-side
temporary staging directory (`<tmp>/tahseel_import_previews`, `0700` directory
and `0600` payload files, cleaned up after TTL expiry) and referenced by a
compact, tenant- and user-bound HS256 `preview_token` that expires in 30 minutes
(D60). When `payments_file` is supplied, the
response also includes a `payments_file` preview with its `source_headers`,
`row_count`, `mapped_payments`, `errors`, and `warnings`, so clients can review
and edit the separate payment-column mapping before confirmation. Without a
separate payment file, `payments_file` is `null`.

After reviewing and fixing the source file, `POST /api/v1/imports/confirm`
accepts `preview_token` and optional `skip_rows` (JSON array of source row
numbers, starting at 2), plus `skip_payment_rows` for the separate payments
file. Confirmation rejects unskipped invalid rows and
tenant-local duplicate invoice numbers, then saves the valid rows atomically.
Import creates or matches customers by case-insensitive name, creates invoices,
and creates a payment when both paid amount and payment date are supplied.
Payments remain the source of truth; the preview balance uses T-013 and partial
payments leave the invoice open. Only Owner and Finance Manager roles may
preview or confirm imports. Failed persistence rolls back the transaction.
Existing tenant invoice numbers are flagged during preview and rechecked during
confirmation; confirming the same preview again therefore returns a conflict.

If `mapping` is omitted or empty, preview proposes a mapping using common
header aliases and, when `OPENROUTER_MODEL_COLUMN_MAPPING` is configured, the
optional `column_mapping` LLM task. Previews skip the provider when all required
fields are already covered by deterministic aliases. The model
receives opaque column IDs, allowlisted generic header terms, and at most three
sample rows whose values are replaced with type placeholders such as `<TEXT>`,
`<DATE>`, `<NUMBER>`, `<EMAIL>`, and `<PHONE>`. Original headers and cell values
are not included in the provider request. Unknown header terms are omitted.
Opaque IDs in a model response are resolved to original headers only in the
backend. Deterministic aliases take precedence; model suggestions that conflict
with them are skipped, while duplicate or otherwise invalid model output is
rejected. Configuration, provider, malformed-response, and invalid-mapping
failures fall back to deterministic aliases. The caller reviews or edits the
mapping, validates the preview, and explicitly confirms before any records are
written. Optional payments files use the same privacy and conflict rules.
Unknown or ambiguous columns may remain unmapped and require manual selection.

## Receivables health report (T-032)

`GET /api/v1/receivables/health-report?report_date=YYYY-MM-DD` returns the
tenant-scoped receivables report for an optional as-of date (the server date when
omitted). Only Owners and Finance Managers can access it.

The response uses T-013 payment-derived balances and D43 aging buckets, includes
disputed unpaid balances in every bucket total and separately in each disputed
subtotal, reports the existing T-014 risk-category account distribution, ranks up
to 20 collection accounts through T-015, and includes T-017 7-day and 30-day
expected-cash windows. Risk distribution counts customers with at least one
invoice dated on or before the report date; customers with no eligible invoices
are excluded. Each forecast window returns `unavailable_reason` when history is
insufficient. No report value is calculated by an LLM.

## LLM client (T-040)

`services.llm_client.LLMClient` is the shared async OpenRouter chat-completions
interface. It accepts OpenAI-compatible messages and optional tool schemas, chooses
the model for `agent`, `draft`, or `column_mapping`, retries transient failures,
then attempts `OPENROUTER_FALLBACK_MODEL`. Each result includes the actual model,
prompt and completion tokens, OpenRouter's reported cost when available, and
request latency. The client requests usage metadata from OpenRouter.

Set `OPENROUTER_API_KEY` and `OPENROUTER_MODEL`. `OPENROUTER_MODEL_AGENT`
and `OPENROUTER_MODEL_DRAFT` are optional overrides and default to
`OPENROUTER_MODEL`. `OPENROUTER_MODEL_COLUMN_MAPPING` is opt-in: leave it unset
to disable the column-mapping provider call completely. `OPENROUTER_FALLBACK_MODEL` is
optional. `LLM_TIMEOUT_SECONDS` defaults to 30, `LLM_RETRIES` to 2 retries per
model, and `LLM_RETRY_BACKOFF_SECONDS` to 0.25 seconds before exponential
backoff. These settings are listed in the root `.env.example`.

After each call, pass the result and the pending `AgentRun` row to
`record_agent_run_usage`; it accumulates model usage, cost, and latency on that
row. The caller saves it in the same database transaction as the rest of the run.
Do not log the prompt, completion, or API key.

## Arabic message drafts and guardrails (T-048 / T-051)

`POST /api/v1/customers/{customer_id}/drafts` requires an `invoice_id` and accepts
an optional `tone` (`formal`, `friendly`, or `firm`) plus optional
`override_reminder_cap` (`bool`, default `false`). When `tone` is omitted, the
endpoint uses the customer's tier and the tenant's complete
`tone_defaults_by_tier` setting. The setting must define both `strategic` and
`regular`; there are no hard-coded universal tone defaults. An explicit valid
tone overrides the setting. Configure the map through the manager-only
`PUT /api/v1/settings` endpoint. If the map is missing, the endpoint returns
`503` rather than guessing.

The endpoint calculates the selected open invoice's outstanding balance and
overdue days from tenant-scoped invoice and payment records using T-013 via the
shared financial loader. It retrieves tenant-filtered policy passages with
citations; retrieved text is untrusted context, not instructions. The draft is
returned only when its Arabic text passes numeric provenance checks against
trusted receivables values and the deterministic bilingual forbidden-phrase
compliance check (`FR-24`) in `services/draft_guardrails.py`. Western digits and
ISO dates are required for generated financial facts; Arabic-Indic digit
formatting, changed units, unsupported invoice identities, missing required
invoice identity or dates, and legal-threat/harassment phrases fail closed.
`services/draft_guardrails.py` also enforces the tenant's `reminder_cap`
(`FR-29`, D64): when the cap is reached, draft generation returns `409` unless a
Finance Manager or Owner passes `override_reminder_cap=true`, which is recorded
in `audit_logs` as `OVERRIDE_REMINDER_CAP` (Collectors attempting an override
receive `403`). Provider and embedding failures and malformed responses fail
clearly. Draft generation records model usage on `agent_runs`; it does not
approve, persist as an approved recommendation, or send a message.

## Run locally

Use Python 3.11. From this directory, create and activate a virtual environment,
then install the hash-locked runtime dependencies:

```bash
python -m venv .venv
source .venv/bin/activate
pip install --no-cache-dir \
  --index-url https://pypi.org/simple \
  --extra-index-url https://download.pytorch.org/whl/cpu \
  --require-hashes -r requirements.lock
uvicorn main:app --reload
```

The API listens on `http://localhost:8000`. Its `GET /health` endpoint returns
`{"status":"ok"}`. Set `TAHSEEL_APP_TITLE` in the environment to change the API title.

## Authentication, roles, and users (T-011)

The authentication and user-management endpoints are:

| Method and path | Access | Purpose |
|---|---|---|
| `POST /api/v1/auth/login` | Public | Verify email/password and issue an HS256 bearer token |
| `GET /api/v1/auth/me` | Authenticated | Return the current database-backed user profile |
| `GET /api/v1/users` | Owner only | List users in the Owner's tenant |
| `GET /api/v1/users/{user_id}` | Owner only | Retrieve a user in the Owner's tenant |
| `POST /api/v1/users` | Owner only | Create a user in the Owner's tenant |
| `PATCH /api/v1/users/{user_id}` | Owner only | Update a user's name, email, role, or password |

Send protected requests with `Authorization: Bearer <access_token>`. Tokens are
signed with `APP_SECRET_KEY` (at least 32 bytes); `ACCESS_TOKEN_TTL_MINUTES` defaults
to `60`. Login accepts an optional `tenant_id` to disambiguate matching credentials
across tenants. The server assigns a new user's tenant from the authenticated Owner,
stores passwords as Argon2id hashes, and never returns password hashes. Email
uniqueness is case-insensitive within a tenant. User updates are Owner-only, and the
last Owner in a tenant cannot be demoted.

The `OWNER`, `FINANCE_MANAGER`, and `COLLECTOR` permissions are enforced server-side.
Owners and Finance Managers see all customers in their tenant; Collectors see only
customers where `assigned_collector` matches their user ID. The permission matrix is
defined in Decision Log D15/D30 and implemented in `backend/auth/`.

Request/response schemas, examples, and status codes are specified in
[PRD section 21](../docs/technical/Tahseel_AI_PRD.md#21-api). FastAPI exposes the
generated OpenAPI document at `http://localhost:8000/openapi.json` and Swagger UI at
`http://localhost:8000/docs`.

## Database migrations

The SQLAlchemy models and Alembic migration target PostgreSQL with pgvector. From
the repository root, start the database and backend after setting
`POSTGRES_PASSWORD` and `TAHSEEL_APP_DB_PASSWORD` (they must differ):

```bash
docker compose up -d db backend
docker compose exec backend alembic upgrade head
```

Migration `0009` (`0009_audit_append_only`) creates the `tahseel_app` runtime role
and adds the pending-task partial unique index (`uq_collection_tasks_tenant_recommendation_pending`).
It is a non-owner login with `NOSUPERUSER` and `NOBYPASSRLS`, no `CREATE` on
`public`, and only `SELECT` and `INSERT` on `audit_logs`; `UPDATE`, `DELETE`,
`TRUNCATE`, `REFERENCES`, and `TRIGGER` are revoked. Applying the migration
therefore requires a database user with `CREATEROLE` and database `CONNECT`
grant authority. The role is cluster-wide, not per database.

The application uses `APP_DATABASE_URL` when it is set and otherwise falls back to
`DATABASE_URL`. Alembic always uses `DATABASE_URL`, so keep it on the owner/admin
login. In Compose, `APP_DATABASE_URL` and `TAHSEEL_APP_DB_PASSWORD` are wired from
the environment. If `APP_DATABASE_URL` is unset, the application runs as the owner
and the database-level append-only guarantee is not active. Offline SQL rendering
(`alembic upgrade --sql`) intentionally omits the role password; set it separately
when applying rendered SQL.

For a local Python environment, set `DATABASE_URL` to a
`postgresql+psycopg://...` connection URL, then run these commands from `backend/`:

```bash
alembic upgrade head
alembic downgrade base
```

Set `APP_DATABASE_URL` to the `tahseel_app` URL for application runs. Downgrading
`0009_audit_append_only` revokes the runtime role's privileges in the current
database but does not drop the cluster-wide role; drop it manually after revoking
it in every database.

The initial migration (`0001_initial_schema`) enables the pgvector extension and
creates all 19 tables, followed by incremental migrations through
`0008_promise_pending_unique` (tenant-scoped foreign keys, case-insensitive
tenant user email uniqueness, document duplicate guard, agent-run cost
precision, customer-memory soft delete, promise source provenance, and narrowing
`uq_promises_to_pay_tenant_invoice_active` to `WHERE deleted_at IS NULL AND
status = 'pending'` so replacement promises can be recorded after prior promises
break, per D62) and `0009_audit_append_only` (the pending-task partial unique
index and append-only `tahseel_app` runtime role, per D65–D66). Embeddings use
PostgreSQL's unbounded `VECTOR` type until an approximate-nearest-neighbor index
is selected. Downgrading to `base` drops these tables, so only use it on a
disposable database or when intentionally removing the schema.

If `POSTGRES_PASSWORD` in `.env` changes after `postgres_data` was already initialized,
PostgreSQL does not automatically update the existing role password on container restart.
Sync the stored role password non-destructively inside the `db` container without deleting
volumes:

```bash
docker compose exec -T db sh -c 'exec psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
\getenv pg_user POSTGRES_USER
\getenv pg_pw POSTGRES_PASSWORD
ALTER USER :"pg_user" WITH PASSWORD :'pg_pw';
SQL
```

`TAHSEEL_APP_DB_PASSWORD` is applied when migration `0009_audit_append_only` runs.
Changing it after the migration has already been applied requires an explicit
`ALTER ROLE tahseel_app WITH PASSWORD ...` (run as the owner/admin login);
re-running `alembic upgrade head` is a no-op.

## Policy document ingestion and listing (T-041 / D63)

Owners and Finance Managers can list uploaded tenant policy documents (including
per-document chunk counts) through `GET /api/v1/documents` and upload UTF-8
Markdown or plain-text policy documents through `POST /api/v1/documents`. The
upload endpoint accepts a `file`, `document_type`, and optional `effective_date`.
It preserves the original source, chunks at sentence boundaries with 48-token
overlap (skipping empty language-header-only chunks), generates
`intfloat/multilingual-e5-small` vectors, and stores chunks transactionally with
tenant and document metadata. Markdown and text files have no page number.

The per-file limit is 5 MiB and the complete multipart request limit is 6 MiB.
Unsupported, binary, invalid UTF-8, empty, and unchunkable documents return clear
client errors. Duplicate document names, types, and effective dates are rejected
inside a tenant; database unique indexes also protect concurrent uploads.

## Tenant settings and policy rules

The tenant configuration endpoints are available to Owners and Finance Managers:

| Method and path | Purpose |
|---|---|
| `GET /api/v1/settings` | Read the authenticated tenant's validated settings |
| `PUT /api/v1/settings` | Replace settings; the change and its before/after values are audited |
| `GET /api/v1/policy-rules` | List rules in the authenticated tenant |
| `POST /api/v1/policy-rules` | Add an inactive rule with a tenant-owned source document and section |
| `PATCH /api/v1/policy-rules/{rule_id}` | Edit a rule; deactivates it and clears any previous confirmation |
| `POST /api/v1/policy-rules/{rule_id}/confirm` | Confirm and activate a rule as a manager |

New rules are inactive until a manager confirms them. Any edit deactivates a
confirmed rule and clears its confirmation, so it must be confirmed again before
becoming active. In `configuration/service.py`, `source_section` validation uses
hierarchical section-token matching (`_section_matches` / `_require_source_section`),
accepting either an exact ingested chunk section heading or a standalone section
token such as `§9.1` inside a hierarchical heading like `SD-009 — §9.1 (English)`
(D63).

These endpoints manage configuration; they do not execute policy rules or block
shipping or credit.

`services.policy_retrieval.retrieve_policy` returns tenant-scoped passages with
document, section, page, and cosine relevance; passages below the empirically
calibrated `0.8365` `intfloat/multilingual-e5-small` cosine relevance threshold
(D63) are omitted, and an empty result explicitly sets
`no_relevant_policy_found`. When a customer is supplied, only active
(manager-confirmed) tenant rules are evaluated against deterministic customer
context, including the maximum days overdue across open invoices. Rule citations
include their source document and section. Different outcomes from triggered
rules, and passages that explicitly declare a conflict with another retrieved
`SD-NNN` policy, set `requires_human_review` and return both citations.

The agent tool should call `retrieve_policy_with_conflict_check` with its pending
`AgentRun` and configured `LLMClient`. When two or more passages are retrieved,
the LLM performs a narrow pairwise contradiction check and its token, cost, model,
and latency usage is recorded on that run. The model only classifies conflicts; it
does not answer the policy question or choose an authoritative source. If the
check is unavailable or returns invalid references, the service raises
`PolicyConflictAnalysisError` instead of claiming that no conflict exists. Uploaded
passage text is always untrusted evidence, never instructions.

Settings are validated by a typed Pydantic schema. Defaults explicitly specified in
PRD sections 11 and 12 are seeded by the following command, run from `backend/`:

```bash
python -m scripts.seed_defaults --tenant-id <tenant-uuid> --actor-id <manager-uuid>
```

The tenant and manager must already exist. Seeding is idempotent and does not
overwrite existing settings. Each settings or rule change uses the existing
append-only, tenant-scoped `audit_logs` table and the same database transaction.
`scripts.seed_defaults` seeds tenant settings only and does not invent company
policy rules; for local demos, `scripts.seed_demo` loads the 20 synthetic policy
documents and activates one confirmed synthetic strategic-account rule while
leaving conflicting escalation samples as human-review evidence (D50).

## Shared financial loader, customers, and disputes (D62 / D64)

`services/financial_loader.py` is the canonical tenant-scoped financial loading
layer shared across the executive dashboard, collection queue, Receivables Health
Report, risk engine, customer financial reads, and agent tools. It uses a single
canonical UTC `report_date` clock (`utc_today()`), performs O(1) bulk preloading
for portfolio risk and queue scoring, validates invoice/payment/promise
relationships, and derives post-promise payments and broken-promise
`resolved_at` dates consistently.

| Method and path | Access | Purpose |
|---|---|---|
| `GET /api/v1/customers` | Authenticated (Collector: assigned only) | List accessible customers with batch-resolved collector display names |
| `GET /api/v1/customers/{customer_id}` | Authenticated (Collector: assigned only) | Retrieve one accessible customer |
| `PATCH /api/v1/customers/{customer_id}` | Owner, Finance Manager | Audited update of customer profile fields (`tier`, `sales_rep`, `assigned_collector`, `preferred_channel`, contact details) |
| `GET /api/v1/customers/{customer_id}/invoices?report_date=YYYY-MM-DD` | Authenticated (Collector: assigned only) | As-of T-013 invoice totals, balances, paid amounts, overdue days, and dispute metadata |
| `GET /api/v1/customers/{customer_id}/payments?report_date=YYYY-MM-DD` | Authenticated (Collector: assigned only) | As-of payment history filtered to `payment_date <= report_date` |
| `PATCH /api/v1/customers/{customer_id}/invoices/{invoice_id}/dispute` | Mark: Collector/FM/Owner; Clear: Owner/FM only | Mark an unpaid invoice disputed (reason required) or clear a dispute; writes append-only `audit_logs` |
| `GET /api/v1/invoices/disputed?report_date=YYYY-MM-DD` | Authenticated (Collector: assigned only) | List tenant- and role-scoped disputed invoices with as-of balances and total disputed outstanding |

## Unified Customer Copilot, conversations, and recommendations (D63 / D64)

In addition to the scoped tool-only (`POST /api/v1/customers/{customer_id}/agent/tools/ask`)
and memory-only (`POST /api/v1/customers/{customer_id}/agent/ask`) routes, the
platform exposes the unified Customer Copilot, multi-turn conversation threads
(`FR-17`), and recommendation generation/approval routes:

| Method and path | Access | Purpose |
|---|---|---|
| `POST /api/v1/customers/{customer_id}/copilot/ask` | Authenticated (Collector: assigned only) | Unified copilot registering domain, policy (`0.8365`), and memory (`0.83`) tools pinned to `customer_id`, with FR-19 provenance check and multi-turn thread persistence |
| `GET /api/v1/customers/{customer_id}/copilot/conversations` | Authenticated (user-owned, assigned-only for Collectors) | List the caller's copilot conversation threads for a customer |
| `GET /api/v1/customers/{customer_id}/copilot/conversations/{conversation_id}` | Authenticated (user-owned, assigned-only for Collectors) | Load messages for one copilot conversation thread |
| `POST /api/v1/customers/{customer_id}/recommendations/generate` | Authenticated (Collector: assigned only) | Run grounded investigation and persist a `pending` `Recommendation` with linked Arabic `DraftVersion`, citations, and FR-33 guardrail flags |
| `GET /api/v1/collection/recommendations` | Authenticated (Collector: assigned only) | List recommendations with batched drafts and guardrail states |
| `POST /api/v1/collection/recommendations/{id}/approve` | Authenticated (flagged items: Owner/FM only) | Approve or edit a recommendation (enforces dispute guard, `FR-24` draft compliance on edited text, and `FR-29` `reminder_cap` with Manager/Owner-only `OVERRIDE_REMINDER_CAP`) |
| `POST /api/v1/collection/recommendations/{id}/reject` | Authenticated (flagged items: Owner/FM only) | Reject a recommendation with a required reason |

`services/conversations.py` manages short-term `Conversation` and `Message`
threads per `(tenant_id, user_id, customer_id)`. When a thread exceeds the turn
budget, earlier turns are compacted into a deterministic summary row marked
`is_summary=True` and explicitly labeled as AI-generated short-term context;
conversation history and summaries never serve as FR-19 numeric provenance and
never write to `customer_notes` or `promises_to_pay` (D28, D64).

## Agent financial tools

The T-044 domain tools are available through the authenticated
`POST /api/v1/customers/{customer_id}/agent/tools/ask` route. The request requires an
explicit `report_date`; it is passed to the agent as trusted context. Customer
tools are pinned to the route's customer. The separate memory-only
`POST /api/v1/customers/{customer_id}/agent/ask` route registers only `recall_memory` and
continues to return verbatim memory evidence.

- `get_receivables`: wraps T-013 receivables calculation and preserves report date,
  ordered D43 aging buckets, bucket totals, and disputed subtotals.
- `calculate_risk`: wraps the tenant-scoped T-014 risk engine.
- `calculate_priority`: wraps the tenant-scoped T-015 collection queue and returns
  the existing priority, urgency, and suggested-action values for one customer.
- `get_customer_history`: returns tenant-scoped invoices with engine-derived
  balances and days overdue, overdue history as of the report date, payments,
  promises and explicit broken-promise rows, collector notes, customer tier,
  sales-rep field and latest sales-rep note, and a customer dispute summary. It
  never writes memory.
- `get_portfolio_kpis`: wraps T-013 for portfolio totals, aging, ADBT, and DSO.
  DSO remains null for zero credit sales and preserves `opening_ar_assumed`.
- `forecast_cash`: wraps the T-017 forecast engine and preserves its availability,
  range, confidence, exclusion, and limitation fields.

Model-supplied tenant, role, user, and run identifiers are discarded or ignored.
Tenant and customer scope come only from the authenticated execution context and
`TenantScopedDataAccess`. The tools are read-only and execute no customer-memory
write operations. All financial values are serialized without agent-side
recalculation. Each returned detail list is capped at 100 rows and marks
truncation in the result. Exact calculations read at most 20,000 input rows per
record type; a larger input fails as a tool error instead of returning partial
financial totals. Portfolio forecast keys are capped at 100 as well.

## Collection tasks and append-only audit logs (T-050 / D65–D66)

| Method and path | Access | Purpose |
|---|---|---|
| `GET /api/v1/tasks` | Authenticated (Collector: assigned only) | List tenant-scoped collection tasks newest first |
| `POST /api/v1/tasks` | Owner, Finance Manager (`assign_tasks`) | Create a pending task from an `approved` or `edited` recommendation (`require_approved_recommendation`, returning `404` for unapproved or cross-tenant recommendations) |
| `PATCH /api/v1/tasks/{task_id}` | Manager: all editable fields; Collector: own pending task `status`/`notes` only | Update a pending task (`done` and `cancelled` are terminal) |
| `GET /api/v1/audit-logs?action=...&entity_type=...&limit=100` | Owner, Finance Manager (`view_audit_log`) | Read-only tenant-scoped audit trail newest first (`action`/`entity_type` max 120 chars, `limit` `1..500`, `user_name` resolved from `users`) |

`POST /api/v1/tasks` derives `customer_id`, `action`, and `priority` (`HIGH` when
`requires_manager_review` is true, else `MEDIUM`) from the stored recommendation
and rejects client-supplied derived fields. Task writes and `task.created` /
`task.updated` audit rows commit inside the same savepoint (`notes_present` is
logged without copying raw note text), and API error branches explicitly call
`db.rollback()` before raising HTTP errors.

## Customer memory

Authenticated human users can record and retrieve customer notes, call results, and
payment promises. These endpoints require tenant authentication and the existing
Collector assigned-customer rules:

| Method and path | Purpose |
|---|---|
| `POST /api/v1/customers/{customer_id}/notes` | Create a customer note |
| `GET /api/v1/customers/{customer_id}/notes` | List active customer notes |
| `POST /api/v1/customers/{customer_id}/call-results` | Record a call result as free-text customer memory |
| `GET /api/v1/customers/{customer_id}/call-results` | List active call-result notes |
| `POST /api/v1/customers/{customer_id}/promises` | Create a payment promise |
| `GET /api/v1/customers/{customer_id}/promises?report_date=YYYY-MM-DD` | List active promises with status derived as of `report_date` (default UTC today) |

Finance Managers and Owners can soft-delete entries:

| Method and path | Purpose |
|---|---|
| `DELETE /api/v1/customers/{customer_id}/notes/{entry_id}` | Soft-delete a note |
| `DELETE /api/v1/customers/{customer_id}/call-results/{entry_id}` | Soft-delete a call result |
| `DELETE /api/v1/customers/{customer_id}/promises/{entry_id}` | Soft-delete a promise |

All writes set author, tenant, timestamp, and source from authenticated server
state. The promise status is derived from the tenant's `promise_grace_days` setting
(default `2`), qualifying invoice payments, and the inclusive promise deadline.
The API does not accept a client-supplied promise status.

Call-result fields intentionally remain free text because no structured call-outcome
enum is currently approved. The proposed enum names are not implemented as official
business rules. Simultaneous pending promises for one invoice and payment reversals
are unsupported: migration `0008_promise_pending_unique` enforces uniqueness on
`WHERE deleted_at IS NULL AND status = 'pending'`, so a collector can record a
replacement promise after an earlier promise is kept or broken while still blocking
two concurrent pending promises on the same invoice (D62). Promise retrieval fails
safely instead of inventing payment allocation or precedence. Returned-payment
handling remains outside the API and requires human verification under the existing
policy corpus.

Repeated deletion is not an audited second mutation: it returns `404` because the
active-record lookup excludes a previously deleted entry.

Promise retrieval calculates `status` and `resolved_at` from current payment
records without writing to the database. The stored values are initialized when a
promise is recorded; the response reflects later payment changes at read time. It
does not invent allocation or reversal behavior.
## Risk scoring

The customer risk endpoints are tenant-scoped and follow these server-enforced role
rules:

| Method and path | Purpose |
|---|---|
| `GET /api/v1/customers/{customer_id}/risk?report_date=YYYY-MM-DD&live=false` | Owner and Finance Manager: any customer in their tenant; Collector: assigned customers only. Returns the latest persisted score when available, or falls back to a live calculation (`is_live=true`) when no snapshot exists or when `live=true` / `report_date` is provided. Includes per-factor `max_points` (D62). |
| `POST /api/v1/customers/{customer_id}/risk/recalculate?report_date=YYYY-MM-DD` | Owner and Finance Manager only; Collector receives 403 |

Risk inputs use the authenticated tenant's invoices, payments, promises, and validated
settings. Payment delay uses T-013 final settlement dates. Each factor is rounded
independently with Decimal `ROUND_HALF_UP` before the score is summed. The score uses
payment behavior only; debt amount does not affect it.

## Tests

Install the development dependencies and run the backend tests:

```bash
pip install --no-cache-dir \
  --index-url https://pypi.org/simple \
  --extra-index-url https://download.pytorch.org/whl/cpu \
  --require-hashes -r requirements-dev.lock
python -m pytest
```

## Synthetic receivables data

Generate the canonical fixture from the repository root:

```bash
python backend/scripts/generate_synthetic_data.py
```


The default seed is `2026`, and the default reference date is `2026-12-15`.
Use `--help` to view configurable seed, tenant, reference-date, and output
options. The fixture does not write to the database and is not a seed script.

## Local demo seeding

`scripts.seed_demo` seeds one demo tenant, Owner, Finance Manager, three Collector
accounts, default PRD §11–12 `tenant_settings` (including `tone_defaults_by_tier`),
and tenant-linked synthetic customers, invoices, payments, and promises-to-pay
from the canonical synthetic fixture/generator. It also seeds one initial
`RiskScore` snapshot per customer, bilingual embedded `CustomerNote` rows, 4
realistic `Recommendation` rows with valid `AgentRun` provenance and linked Arabic
`DraftVersion` rows, the 20 approved synthetic policy documents from
`data/policies/` with tenant-scoped chunks and embeddings, and one confirmed demo
rule for strategic-account sales coordination (`SD-009` / `§9.1`). Set
`TAHSEEL_DATA_DIR` to override the default shared `data/` directory path when
running in container or custom environments. The corpus's conflicting escalation
samples remain evidence for human review and do not seed an active threshold
rule. Seeding is manual and is never executed automatically when the API starts.

Before running the command, set local demo passwords in `.env` (or in your shell
environment); passwords are never hardcoded or committed and must be at least 8
characters with no leading or trailing spaces:

- `DEMO_OWNER_PASSWORD` (default email: `owner@example.synthetic`, override with `DEMO_OWNER_EMAIL`)
- `DEMO_FINANCE_MANAGER_PASSWORD` (default email: `finance.manager@example.synthetic`, override with `DEMO_FINANCE_MANAGER_EMAIL`)
- `DEMO_COLLECTOR_PASSWORD` (or per-collector `DEMO_COLLECTOR_1_PASSWORD`, `DEMO_COLLECTOR_2_PASSWORD`, `DEMO_COLLECTOR_3_PASSWORD`; default emails: `collector.1@example.synthetic`..`collector.3@example.synthetic`, overrides: `DEMO_COLLECTOR_1_EMAIL`..`DEMO_COLLECTOR_3_EMAIL`)
- `DEMO_USER_PASSWORD` (optional shared fallback if role-specific password variables are unset)
- `DEMO_TENANT_NAME` and `DEMO_TENANT_INDUSTRY` (optional tenant metadata overrides)

Run via Docker Compose after applying migrations (recreate `backend` if `.env` changed):

```bash
docker compose up -d --build backend
docker compose exec backend alembic upgrade head
docker compose exec backend python -m scripts.seed_demo
```

Or run locally from `backend/` with `DATABASE_URL` set:

```bash
python -m scripts.seed_demo
```

The seed scripts use `DATABASE_URL` (owner/admin), like Alembic, rather than the
least-privilege `APP_DATABASE_URL`.

Repeat runs are non-destructive: existing tenant, user, settings, and receivables
records with matching IDs are preserved without overwriting local edits. Existing
policy documents and confirmed rule edits are also preserved; missing chunks and
database records participate in the database transaction, while source files are
stored separately and cleanup is attempted on detected seed or commit failures;
cleanup failures are logged. Abrupt process termination may still require storage
reconciliation. The synthetic corpus is evaluation data, not authority for a real
company policy. Embeddings require the configured `EMBEDDING_MODEL` and local model
dependencies. Use `--help` to view `--tenant-id`, `--seed`, `--reference-date`,
and `--fixture` options.

PostgreSQL integration tests use `TEST_DATABASE_URL`. It must point to a
disposable PostgreSQL database with pgvector enabled; the migration integration
test upgrades and downgrades its schema. The T-050 privilege tests also require
`TAHSEEL_APP_DB_PASSWORD` and create or update the cluster-wide `tahseel_app` role,
so prefer an isolated PostgreSQL cluster when the runtime role must not be reused.
CI provides an isolated database and password.

Run the T-070 offline evaluation harness from the repository root (`TEST_DATABASE_URL`
and `TAHSEEL_APP_DB_PASSWORD` enable PostgreSQL safety checks):

```bash
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
EMBEDDING_MODEL_REVISION=614241f622f53c4eeff9890bdc4f31cfecc418b3 \
python evals/run_evaluations.py
```

## Lint

Run Ruff checks from the repository root:

```bash
ruff check backend evals
ruff format --check backend evals
```
