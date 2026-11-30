# Backend

FastAPI application for authentication, tenant isolation, receivables, policy rules, agent tools, and audit logging.

## Run locally

Use Python 3.11 or newer. From this directory, create and activate a virtual environment,
then install the runtime dependencies:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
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
`POSTGRES_PASSWORD`:

```bash
docker compose up -d db backend
docker compose exec backend alembic upgrade head
```

For a local Python environment, set `DATABASE_URL` to a
`postgresql+psycopg://...` connection URL, then run these commands from `backend/`:

```bash
alembic upgrade head
alembic downgrade base
```

The initial migration enables the pgvector extension and creates all 19 tables.
Embeddings use PostgreSQL's unbounded `VECTOR` type until the embedding model and
dimension are selected. No approximate-nearest-neighbor index is created.
Downgrading to `base` drops these tables, so only use it on a disposable database
or when intentionally removing the schema.

## Policy document ingestion (T-041)

Owners and Finance Managers can upload UTF-8 Markdown or plain-text policy
documents through `POST /api/v1/documents`. The endpoint accepts a `file`,
`document_type`, and optional `effective_date`. It preserves the original source,
chunks at sentence boundaries with 48-token overlap, generates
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
becoming active.

These endpoints manage configuration; they do not execute policy rules or block
shipping or credit.

Settings are validated by a typed Pydantic schema. Defaults explicitly specified in
PRD sections 11 and 12 are seeded by the following command, run from `backend/`:

```bash
python -m scripts.seed_defaults --tenant-id <tenant-uuid> --actor-id <manager-uuid>
```

The tenant and manager must already exist. Seeding is idempotent and does not
overwrite existing settings. Each settings or rule change uses the existing
append-only, tenant-scoped `audit_logs` table and the same database transaction.
Policy-rule default seeding is intentionally deferred until T-021 supplies approved
tenant policy sources: the current synthetic policy corpus contains deliberate
conflicts and is not authority for default tenant rules. No default rule values are
seeded from those fixtures.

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
| `GET /api/v1/customers/{customer_id}/promises` | List active promises and refresh their derived status |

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
business rules. Multiple active promises for one invoice and payment reversals are
unsupported: creation of a second active promise for an invoice is rejected, and
promise retrieval fails safely instead of inventing payment allocation or precedence.
Returned-payment handling remains outside the API and requires human verification
under the existing policy corpus.

Repeated deletion is not an audited second mutation: it returns `404` because the
active-record lookup excludes a previously deleted entry.

Promise retrieval recalculates and persists `status` and `resolved_at` as a
rule-derived maintenance operation. It does not invent allocation or reversal
behavior. A read can therefore update a promise after an associated payment record
changes, and it commits that derived status change in the request transaction.

## Tests

Install the development dependencies and run the backend tests:

```bash
pip install -r requirements-dev.txt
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

PostgreSQL integration tests use `TEST_DATABASE_URL`. It must point to a
disposable PostgreSQL database with pgvector enabled; the migration integration
test upgrades and downgrades its schema. CI provides an isolated database.

## Lint

Run Ruff checks from the repository root:

```bash
ruff check backend
ruff format --check backend
```
