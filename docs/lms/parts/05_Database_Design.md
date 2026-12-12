# Database Design

This part describes the PostgreSQL schema of Tahseel-Copilot. It is generated from the data model in the product specification (`docs/technical/Tahseel_AI_PRD.md`, section 19), so the two always agree.

## 1. Design principles

- **One database, tenant-scoped.** Every table except `tenants` carries `tenant_id`. Tenant-owned reads and writes are provided through a centralized tenant-scoped layer, and vector queries apply tenant filtering inside the query. Cross-tenant isolation tests are implemented; PostgreSQL integration results must be verified in CI.
- **Tenant-safe relationships.** Foreign keys between business records include `tenant_id`, so a record cannot reference another tenant's customer, user, document, or other related row.
- **Payments are the source of truth.** An invoice's `paid_amount` is a cached total that the engine recomputes from `payments`. "Overdue" is computed from the due date, never stored.
- **Humans write customer memory.** Notes, call outcomes, and promises are written by people; promise status is derived by rule. The agent has no way to write them.
- **Append-only audit.** The application's database role has no update or delete permission on `audit_logs`. Deleting a memory entry is a soft delete (`deleted_at`) and is itself audited.
- **Vectors beside the data.** Embeddings live in pgvector columns (`customer_notes.embedding`, `document_chunks.embedding`), so the tenant filter and the relational filters run in one query.
- **Configuration, not code.** Weights, thresholds, and rules live in `tenant_settings` and `policy_rules`.

## 2. Entity-relationship diagram

![Entity-relationship diagram](../../diagrams/erd.png)

*Every table except `tenants` also has `tenant_id` referencing `tenants`; those edges are not drawn. The diagram shows keys and enumerated fields; the full field list is in section 4. A dashed line is an optional relationship. References from other tables to `users` (author, approver, creator) are listed in section 3 and not drawn.*

## 3. Relationships

| Child table | Field | References | Required |
|---|---|---|---|
| `users` | `tenant_id` | `tenants` | yes |
| `customers` | `tenant_id` | `tenants` | yes |
| `customers` | `assigned_collector` | `users` | no |
| `invoices` | `tenant_id` | `tenants` | yes |
| `invoices` | `customer_id` | `customers` | yes |
| `invoices` | `disputed_by` | `users` | no |
| `payments` | `tenant_id` | `tenants` | yes |
| `payments` | `customer_id` | `customers` | yes |
| `payments` | `invoice_id` | `invoices` | yes |
| `promises_to_pay` | `tenant_id` | `tenants` | yes |
| `promises_to_pay` | `customer_id` | `customers` | yes |
| `promises_to_pay` | `invoice_id` | `invoices` | yes |
| `promises_to_pay` | `recorded_by` | `users` | yes |
| `customer_notes` | `tenant_id` | `tenants` | yes |
| `customer_notes` | `customer_id` | `customers` | yes |
| `customer_notes` | `author_id` | `users` | yes |
| `recommendations` | `tenant_id` | `tenants` | yes |
| `recommendations` | `customer_id` | `customers` | yes |
| `recommendations` | `agent_run_id` | `agent_runs` | yes |
| `recommendations` | `decided_by` | `users` | no |
| `draft_versions` | `tenant_id` | `tenants` | yes |
| `draft_versions` | `recommendation_id` | `recommendations` | yes |
| `draft_versions` | `created_by` | `users` | yes |
| `collection_tasks` | `tenant_id` | `tenants` | yes |
| `collection_tasks` | `customer_id` | `customers` | yes |
| `collection_tasks` | `recommendation_id` | `recommendations` | yes |
| `collection_tasks` | `assigned_to` | `users` | yes |
| `collection_tasks` | `created_by` | `users` | yes |
| `conversations` | `tenant_id` | `tenants` | yes |
| `conversations` | `user_id` | `users` | yes |
| `conversations` | `customer_id` | `customers` | no |
| `messages` | `tenant_id` | `tenants` | yes |
| `messages` | `conversation_id` | `conversations` | yes |
| `documents` | `tenant_id` | `tenants` | yes |
| `documents` | `uploaded_by` | `users` | yes |
| `document_chunks` | `tenant_id` | `tenants` | yes |
| `document_chunks` | `document_id` | `documents` | yes |
| `document_chunks` | `customer_id` | `customers` | no |
| `policy_rules` | `tenant_id` | `tenants` | yes |
| `policy_rules` | `source_document_id` | `documents` | yes |
| `policy_rules` | `confirmed_by` | `users` | no |
| `tenant_settings` | `tenant_id` | `tenants` | yes |
| `tenant_settings` | `updated_by` | `users` | no |
| `risk_scores` | `tenant_id` | `tenants` | yes |
| `risk_scores` | `customer_id` | `customers` | yes |
| `agent_runs` | `tenant_id` | `tenants` | yes |
| `agent_runs` | `user_id` | `users` | yes |
| `audit_logs` | `tenant_id` | `tenants` | yes |
| `audit_logs` | `user_id` | `users` | yes |

## 4. Data dictionary

The types in this dictionary are implemented by the SQLAlchemy models (`backend/db/models.py`) and
Alembic migrations `0001` through `0010` (19 tables total: `tenants` plus 18 tenant-scoped tables).
UUID keys and `timestamptz` for moments are used. Vector columns use dimensionless SQL `VECTOR`
populated by `intfloat/multilingual-e5-small` (384 dimensions) and queried with `cosine_distance` (`<=>`).
Fields with a fixed set of values are stored as `text` with a `CHECK` constraint.

### tenants

One customer company on the platform. Every other table points to it.

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `name` | text |  |  |
| `industry` | text |  |  |
| `created_at` | timestamptz |  |  |

### users

People who sign in. Each has one of three roles.

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `tenant_id` | uuid | FK |  |
| `name` | text |  |  |
| `email` | text |  |  |
| `password_hash` | text |  |  |
| `role` | text |  | values: OWNER / FINANCE_MANAGER / COLLECTOR |
| `created_at` | timestamptz |  |  |

### customers

The distributor's credit customers, with tier, sales rep, assigned collector, and contact preferences.

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `tenant_id` | uuid | FK |  |
| `name` | text |  |  |
| `phone` | text |  |  |
| `email` | text |  |  |
| `credit_limit` | numeric(14,2) |  | stored as data; recommending limits is out of scope |
| `payment_terms` | text |  |  |
| `tier` | text |  | values: strategic / regular |
| `sales_rep` | text |  |  |
| `assigned_collector` | uuid | FK? | user id; makes "assigned only" enforceable |
| `preferred_channel` | text |  | values: call / whatsapp / email; set by a human |
| `contact_person` | text |  | set by a human |
| `status` | text |  | values: active / inactive |
| `created_at` | timestamptz |  |  |

### invoices

Invoices issued to customers. Overdue is computed from the due date and never stored.

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `tenant_id` | uuid | FK |  |
| `customer_id` | uuid | FK |  |
| `invoice_number` | text |  |  |
| `invoice_date` | date |  |  |
| `due_date` | date |  |  |
| `amount` | numeric(14,2) |  |  |
| `paid_amount` | numeric(14,2) |  | cache, recomputed from payments |
| `status` | text |  | values: open / paid / disputed |
| `dispute_reason` | text |  |  |
| `disputed_by` | uuid | FK? |  |
| `disputed_at` | timestamptz |  |  |
| `created_at` | timestamptz |  |  |

### payments

Payments received. The source of truth for what has been paid.

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `tenant_id` | uuid | FK |  |
| `customer_id` | uuid | FK |  |
| `invoice_id` | uuid | FK |  |
| `amount` | numeric(14,2) |  |  |
| `payment_date` | date |  |  |
| `method` | text |  |  |
| `created_at` | timestamptz |  |  |

### promises_to_pay

Promises recorded by a person. Their status is derived by rule from payments.

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `tenant_id` | uuid | FK |  |
| `customer_id` | uuid | FK |  |
| `invoice_id` | uuid | FK |  |
| `promised_amount` | numeric(14,2) |  |  |
| `promise_date` | date |  |  |
| `status` | text |  | values: pending / kept / broken |
| `source` | text |  | values: ui / import (nullable; added in `0007`) |
| `recorded_by` | uuid | FK |  |
| `created_at` | timestamptz |  |  |
| `resolved_at` | timestamptz |  |  |
| `deleted_at` | timestamptz |  | soft deletion (added in `0006`) |

Promise status is derived by the backend (`derive_invoice_promises_as_of`) from
`promise_grace_days` and payments linked to the promise's invoice, consuming payment
amounts sequentially in chronological order so the same payment is not double-counted
across multiple promises on one invoice. `kept` requires payment by the inclusive grace
deadline, `pending` applies while the deadline has not passed, and `broken` applies
after the deadline if the amount was not reached. Partial unique index
`uq_promises_to_pay_tenant_invoice_active` (`WHERE deleted_at IS NULL AND status = 'pending'`,
migrations `0006`/`0008`) guarantees at most one active `pending` promise per invoice
per tenant while permitting new promises once prior ones are resolved or soft-deleted.
Deletion is a soft delete through `deleted_at`; the promise row and financial
records remain intact. Repeated deletion returns `404`.

### customer_notes

Customer memory: notes, sales rep notes, and call outcomes, written by humans, with an embedding for recall.

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `tenant_id` | uuid | FK |  |
| `customer_id` | uuid | FK |  |
| `note_type` | text |  | values: collector / sales_rep / call_outcome |
| `text` | text |  |  |
| `embedding` | vector |  | pgvector dimensionless `VECTOR` (384-dim `intfloat/multilingual-e5-small`) |
| `author_id` | uuid | FK |  |
| `source` | text |  | values: ui / import |
| `created_at` | timestamptz |  |  |
| `deleted_at` | timestamptz |  | soft delete; see the audit log |

### recommendations

What the agent recommended and what a human decided (approved, edited, rejected).

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `tenant_id` | uuid | FK |  |
| `customer_id` | uuid | FK |  |
| `agent_run_id` | uuid | FK |  |
| `action` | text |  | values: CALL / WHATSAPP / EMAIL / WAIT / ESCALATE_TO_MANAGER / TALK_TO_SALES_REP |
| `reasons` | jsonb |  | list of reasons |
| `citations` | jsonb |  | triggered rules and retrieved passages |
| `requires_manager_review` | boolean |  |  |
| `status` | text |  | values: pending / approved / edited / rejected |
| `decided_by` | uuid | FK? |  |
| `decided_at` | timestamptz |  |  |
| `decision_reason` | text |  |  |
| `created_at` | timestamptz |  |  |

### draft_versions

The original and edited text of each message draft, with the reason and the draft-check result.

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `tenant_id` | uuid | FK |  |
| `recommendation_id` | uuid | FK |  |
| `tone` | text |  | values: formal / friendly / firm |
| `original_text` | text |  |  |
| `edited_text` | text |  |  |
| `edit_reason` | text |  |  |
| `check_result` | jsonb |  | output of the rule-based draft check |
| `created_by` | uuid | FK |  |
| `created_at` | timestamptz |  |  |

### collection_tasks

Follow-up tasks created from approved recommendations.

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `tenant_id` | uuid | FK |  |
| `customer_id` | uuid | FK |  |
| `recommendation_id` | uuid | FK |  |
| `assigned_to` | uuid | FK |  |
| `priority` | text |  | values: HIGH / MEDIUM / LOW |
| `action` | text |  | values: CALL / WHATSAPP / EMAIL / WAIT / ESCALATE_TO_MANAGER / TALK_TO_SALES_REP |
| `due_at` | timestamptz |  |  |
| `status` | text |  | values: pending / done / cancelled |
| `notes` | text |  |  |
| `created_by` | uuid | FK |  |
| `created_at` | timestamptz |  |  |

### conversations

Chat threads between a user and the agent (conversation memory).

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `tenant_id` | uuid | FK |  |
| `user_id` | uuid | FK |  |
| `customer_id` | uuid | FK? | optional |
| `created_at` | timestamptz |  |  |

### messages

Turns of a thread; an LLM-written summary is marked and never treated as fact.

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `tenant_id` | uuid | FK |  |
| `conversation_id` | uuid | FK |  |
| `role` | text |  | values: user / assistant / tool |
| `content` | text |  |  |
| `tool_calls` | jsonb |  |  |
| `is_summary` | boolean |  | true for an LLM-written running summary, labeled AI-generated |
| `created_at` | timestamptz |  |  |

### documents

Uploaded policy, contract, template, and terms documents.

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `tenant_id` | uuid | FK |  |
| `name` | text |  |  |
| `type` | text |  | values: credit_policy / collection_policy / payment_terms / template / contract / other |
| `storage_path` | text |  |  |
| `uploaded_by` | uuid | FK |  |
| `effective_date` | date |  |  |
| `created_at` | timestamptz |  |  |

### document_chunks

Searchable passages of documents with an embedding, for cited retrieval.

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `tenant_id` | uuid | FK |  |
| `document_id` | uuid | FK |  |
| `customer_id` | uuid | FK? | optional |
| `policy_type` | text |  |  |
| `section` | text |  |  |
| `page` | integer |  |  |
| `effective_date` | date |  |  |
| `text` | text |  |  |
| `embedding` | vector |  | pgvector dimensionless `VECTOR` (384-dim `intfloat/multilingual-e5-small`) |
| `created_at` | timestamptz |  |  |

### policy_rules

Structured rules evaluated by code, each with its source document and section.

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `tenant_id` | uuid | FK |  |
| `name` | text |  |  |
| `rule_type` | text |  | values: escalation / grace_period / limit / review_required |
| `condition` | jsonb |  |  |
| `outcome` | jsonb |  | for example requires_manager_review, or a suggested action |
| `source_document_id` | uuid | FK |  |
| `source_section` | text |  |  |
| `confirmed_by` | uuid | FK? |  |
| `confirmed_at` | timestamptz |  |  |
| `active` | boolean |  |  |

### tenant_settings

Per-tenant configuration: weights, caps, grace periods, triggers, optional IANA `timezone` (default `"UTC"`), reminder cap, and tone defaults.

| Field | Type | Key | Notes |
|---|---|---|---|
| `tenant_id` | uuid | PK FK |  |
| `settings` | jsonb |  | validated by a typed schema |
| `updated_by` | uuid | FK? |  |
| `updated_at` | timestamptz |  |  |

### risk_scores

The latest and past risk scores with the points of every factor.

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `tenant_id` | uuid | FK |  |
| `customer_id` | uuid | FK |  |
| `score` | smallint |  |  |
| `level` | text |  | values: LOW / MEDIUM / HIGH / CRITICAL |
| `factors` | jsonb |  | factor, points, detail |
| `calculated_at` | timestamptz |  |  |

### agent_runs

One row per agent run, with model, tools used, tokens, cost, and latency.

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `tenant_id` | uuid | FK |  |
| `user_id` | uuid | FK |  |
| `run_type` | text |  |  |
| `input` | jsonb |  |  |
| `output` | jsonb |  |  |
| `tools_used` | jsonb |  |  |
| `status` | text |  |  |
| `model` | text |  |  |
| `prompt_tokens` | integer |  |  |
| `completion_tokens` | integer |  |  |
| `cost_estimate` | numeric(12,8) |  |  |
| `latency_ms` | integer |  |  |
| `created_at` | timestamptz |  |  |

### audit_logs

Append-only record of every recommendation, approval, edit, rejection, tool call, and memory change.

| Field | Type | Key | Notes |
|---|---|---|---|
| `id` | uuid | PK |  |
| `tenant_id` | uuid | FK |  |
| `user_id` | uuid | FK |  |
| `action` | text |  |  |
| `entity_type` | text |  |  |
| `entity_id` | text |  |  |
| `before` | jsonb |  |  |
| `after` | jsonb |  |  |
| `created_at` | timestamptz |  |  |

## 5. Indexes and constraints (implemented, migrations `0001`–`0010`)

| Where | What | Why |
|---|---|---|
| `users` | unique functional index `uq_users_tenant_lower_email` on `(tenant_id, lower(email))` (`0003`) | Case-insensitive email uniqueness per tenant |
| `customers` | index `ix_customers_tenant_assigned_collector` on `(tenant_id, assigned_collector)` (`0010`) | Fast collector-scoped customer queries |
| `invoices` | unique `uq_invoices_tenant_invoice_number` on `(tenant_id, invoice_number)` (`0001`) | The same invoice number cannot be imported twice by one tenant |
| `invoices` | unique `uq_invoices_tenant_customer_id` on `(tenant_id, customer_id, id)` (`0010`) | Target for 3-column customer-match FKs from `payments` and `promises_to_pay` |
| `invoices` | index `ix_invoices_tenant_customer_due` on `(tenant_id, customer_id, due_date)` (`0001`) | Fast overdue queries per customer |
| `payments` | indexes `ix_payments_tenant_invoice` (`0001`) and `ix_payments_tenant_customer_date` on `(tenant_id, customer_id, payment_date)` (`0010`) | Recompute `paid_amount` and load customer payment histories quickly |
| `promises_to_pay` | index `ix_promises_to_pay_tenant_customer_deleted` on `(tenant_id, customer_id, deleted_at)` (`0006`) | Fast active-promise lookups per customer |
| `promises_to_pay` | partial unique index `uq_promises_to_pay_tenant_invoice_active` on `(tenant_id, invoice_id) WHERE deleted_at IS NULL AND status = 'pending'` (`0006`, refined in `0008`) | At most one live `pending` promise per invoice while keeping resolved/deleted history |
| `risk_scores` | index `ix_risk_scores_tenant_customer_calculated` on `(tenant_id, customer_id, calculated_at)` (`0010`) | Fast latest-risk lookup per customer |
| `customer_notes` | indexes `ix_customer_notes_tenant_id` (`0001`) and `ix_customer_notes_tenant_customer_deleted_created` (`0010`) | Fast tenant + active recent-note lookups |
| `recommendations`, `draft_versions` | indexes `ix_recommendations_tenant_customer_created` and `ix_draft_versions_tenant_recommendation_created` (`0010`) | Fast customer recommendation history, dedup, and draft lookups |
| `collection_tasks` | partial unique index `uq_collection_tasks_tenant_recommendation_pending` (`0009`), plus `ix_collection_tasks_tenant_created` and `ix_collection_tasks_tenant_assigned_created` (`0010`) | At most one open `pending` task per recommendation + fast manager/collector task lists |
| `conversations`, `messages` | indexes `ix_conversations_tenant_user_customer_created` and `ix_messages_tenant_conversation_created` (`0010`) | Fast chat thread listing and chronological turn loading |
| `documents` | paired partial unique indexes `uq_documents_tenant_name_type_effective_date` (`WHERE effective_date IS NOT NULL`) and `uq_documents_tenant_name_type_null_effective_date` (`WHERE effective_date IS NULL`) (`0004`) | Prevents duplicate policy documents with or without an `effective_date` |
| `document_chunks`, `policy_rules` | indexes `ix_document_chunks_tenant_id` (`0001`), `ix_document_chunks_tenant_document` (`0010`), and `ix_policy_rules_tenant_active` (`0010`) | Tenant filtering, chunk counts, and active-rule evaluation; pgvector ANN index deferred |
| `audit_logs`, `agent_runs` | indexes `ix_audit_logs_tenant_created` and `ix_agent_runs_tenant_created` (`0010`), plus least-privilege role `tahseel_app` (`SELECT, INSERT` only on `audit_logs`, `0009`) | Fast chronological audit/run queries and DB-enforced append-only audit history |
| `tenant_settings` | risk weights total 100 and `timezone` is a valid IANA name (checked by `TenantSettingsSchema`) | Keeps score arithmetic and calendar-date normalization valid |
| Tenant-scoped & invoice-customer relationships | 7 `uq_<table>_tenant_id` + 31 composite `(tenant_id, related_id)` FKs (`0002`), plus 3-column FKs `(tenant_id, customer_id, invoice_id) -> invoices(tenant_id, customer_id, id)` on `payments` and `promises_to_pay` (`0010`) | Prevents cross-tenant references AND prevents linking a payment or promise to another customer's invoice at the database layer |
| Enumerated & numeric/date fields | Enum `CHECK` constraints (`0001`, `0007`) + 6 numeric/date `CHECK` constraints (`invoices.amount > 0`, `invoices.paid_amount >= 0`, `invoices.due_date >= invoice_date`, `payments.amount > 0`, `promises_to_pay.promised_amount > 0`, `risk_scores.score BETWEEN 0 AND 100`, `0010`) | Invalid statuses, negative/zero amounts, inverted dates, and out-of-range scores are rejected by PostgreSQL |

## 6. Open points

- Dedicated pgvector ANN indexes (HNSW/IVFFlat) on `customer_notes.embedding` and `document_chunks.embedding` are not yet added; current queries use tenant-scoped exact cosine distance (`<=>`).
- Invoice line items, cancelled/voided invoice statuses, and negative credit notes are not modeled; the MVP works at positive invoice level (see Decision Log D45/D52 and the Adaptability Strategy).

## 7. Implementation choices (`0001`–`0010`)

The schema uses `gen_random_uuid()` for UUID primary-key defaults and
`now()` for `created_at`, `updated_at`, and `calculated_at` timestamps. The
`tenant_settings.tenant_id` is its primary key and has no separate `id`.
No other column receives a database default; status, boolean, JSONB, and
financial values must be supplied by the caller.

The implementation treats identity, required relationships, core record content,
and state as required, and allows `NULL` for values that are inherently
optional or unavailable before a workflow completes:

- `customers`: `phone`, `email`, `credit_limit`, `sales_rep`,
  `assigned_collector`, `preferred_channel`, and `contact_person`.
- `invoices`: `dispute_reason`, `disputed_by`, and `disputed_at`.
- `promises_to_pay`: `source`, `resolved_at`, and `deleted_at`.
- `customer_notes`: `embedding` and `deleted_at`.
- `agent_runs`: `output`, `model`, `prompt_tokens`, `completion_tokens`,
  `cost_estimate` (`NUMERIC(12,8)` since `0005`), and `latency_ms`.
- `recommendations`: `decided_by`, `decided_at`, and `decision_reason`.
- `draft_versions`: `edited_text` and `edit_reason`.
- `collection_tasks`: `notes`.
- `conversations`: `customer_id`.
- `messages`: `tool_calls`.
- `documents`: `effective_date`.
- `document_chunks`: `customer_id`, `section`, `page`, `effective_date`, and
  `embedding`.
- `tenant_settings`: `updated_by`.
- `policy_rules`: `confirmed_by` and `confirmed_at`.
- `audit_logs`: `before` and `after`.

All documented unique constraints, partial unique indexes, 3-column invoice-customer FKs,
numeric/date `CHECK` constraints, and composite tenant B-tree indexes are implemented across
migrations `0001`–`0010`. Embeddings use
`intfloat/multilingual-e5-small` (384 dimensions) and `cosine_distance` (`<=>`) in
`TenantScopedDataAccess.search_vectors()`; SQL columns remain dimensionless `VECTOR`
(for test compatibility with 2D unit vectors in `test_tenant_access.py`) and no ANN vector
index is created yet. Foreign
keys do not cascade deletes (`ON DELETE NO ACTION`). Migration `0009_audit_append_only`
creates/hardens the non-owner runtime role `tahseel_app` (used via `APP_DATABASE_URL`),
revoking all privileges on `alembic_version` and granting only `SELECT, INSERT` on
`audit_logs` so append-only history is enforced by PostgreSQL itself.

`TenantScopedDataAccess` (`backend/db/tenant_access.py`) provides the single entry point
for tenant-owned reads and writes using a server-verified `TenantContext` established by
JWT authentication (`backend/auth/dependencies.py`). Every read, write, soft delete, and
vector search scopes to `tenant_id` in SQL, automatically filters `deleted_at IS NULL`
for both `CustomerNote` and `PromiseToPay`, rejects updates/deletes on `AuditLog` and
`CustomerNote`, and provides idempotent soft deletion for `CustomerNote` and
`PromiseToPay`.
