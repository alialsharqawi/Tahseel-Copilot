# Tahseel-Copilot

> **Every morning, Tahseel tells a distributor's collection team which customers to chase, why, and exactly what to say.**

DEPI graduation project (LMS assignment: "DEPI GradProject"). Team of five.

---

## In plain language

Egyptian distributors sell to other businesses on credit. Their finance teams track unpaid invoices in Excel, ERP exports, and WhatsApp, with little support in deciding who to call each day.

Tahseel reads the receivables data, scores each customer's risk and explains the score, finds the relevant rule and clause in the company's own credit policy, remembers past notes and promises, recommends the next action, and drafts an Arabic message. A human approves everything. Nothing is sent automatically.

---

## Status

As of **12 December 2026**, the core platform, security/evaluation foundation, product rename (`Tahseel-Copilot`, PR `#138`), and data/calculation/pipeline/database hardening (`0010_integrity_checks_indexes`, PR `#139`) are built on top of merged PRs `#111–#138`, with PR `#130` (`T-070` evaluation harness) reconciled and closing `#51`. **Only 4 defense-week tasks remain open** (`#57` / `T-071` live ablation, `#59` / `T-073` 12-step demo rehearsal, `#8` / `T-092` presentation slides PDF, and `#60` / `T-093` recorded demo video) ahead of the final defense on **Tuesday, 15 December 2026** (Decision Log, D40). All demo data is synthetic; no real customers or live external sending exist (D27). For detailed verification counts and task tracking, see [`PROJECT_STATUS.md`](./PROJECT_STATUS.md).

## What Is Built (Implemented Platform)

- **Bilingual EN/AR (RTL) Mobile-Responsive Web App (9 top-level routes + customer sub-routes):**
  - Modernized **Sign In** (`/`) with show/hide password toggle, HttpOnly-cookie BFF session auth, CSRF protection, and role-based landing routes.
  - **Executive Dashboard** (`/dashboard`, Owner & Finance Manager) with report-date/period filters, SVG Aging & Expected Cash (`7d`/`30d`) charts, live High-Risk Exposure (`HIGH` + `CRITICAL`), Risk Distribution, ADBT/DSO, Top Overdue Accounts, and Receivables Health Report (`GET /api/v1/receivables/health-report`).
  - **Collection Queue** (`/queue`) ranking overdue non-disputed accounts with urgency multipliers, localized reasons, suggested actions, and display-only `credit_balance` visibility.
  - **Customers Directory & Profile** (`/customers`, `/customers/[customerId]`, `/customers/recall`) with unified multi-turn **Customer Copilot** chat, **AI Recommendation & Arabic Draft** generation/approve/edit/reject panel (with 60s/90s BFF timeouts and 120s pending-recommendation deduplication), live explainable risk scoring (`is_live=True` fallback), collector notes/promises/call outcomes, invoice dispute toggling, per-invoice/customer `credit_balance` display, audited customer profile editing, and cited semantic note recall.
  - **Disputed Invoices** (`/disputed-invoices`), **4-Step CSV/Excel Import** (`/import`, optional separate payments file, Egyptian & Arabic orthographic customer-name normalization, server-side staging with PII-purging replay protection, audited `data_import.confirm`, opt-in LLM-assisted column mapping), **Policies & Rules** (`/policies`, upload & list policy docs + manager-confirmed rules), **Settings & Owner User Management** (`/settings`), and **Live Audit Log** (`/audit`, backed by `GET /api/v1/audit-logs` with `action`/`entity_type`/`limit` filters and resolved actor names).
- **Deterministic Engines, Execution Gate & Guardrails:**
  - Exact `Decimal` receivables, aging, ADBT/DSO (exact `period_start - 1` Opening AR across API and agent tools), explainable risk (`0–100`), priority queue, cash forecast (`Over 90` cohort fallback with `"low"` confidence cap; `financial_loader.py` shared single source of truth), optional IANA `tenant_settings.timezone` (`UTC` default), sequential non-double-counted multi-promise derivation, and display-only `credit_balance` visibility.
  - Reschedulable payment promises (`0008_promise_pending_unique`), `POST /api/v1/tasks` approval-gated task creation (`require_approved_recommendation`, `GET`/`PATCH /api/v1/tasks`), database-enforced append-only `audit_logs` via the least-privilege `tahseel_app` role (`0009_audit_append_only`), and database-level financial integrity constraints + composite tenant indexes (`0010_integrity_checks_indexes`: customer-match 3-column FKs on `payments`/`promises_to_pay`, 6 numeric/date `CHECK` constraints, and 14 composite B-tree indexes).
  - **FR-24** deterministic EN/AR prohibited-phrase compliance scanner, approval-time dispute guard, and **FR-29** `reminder_cap` enforcement with audited Manager/Owner-only `OVERRIDE_REMINDER_CAP`.
- **AI, Bilingual RAG & Safety Boundaries:**
  - Calibrated `intfloat/multilingual-e5-small` embeddings (defaults `0.8365` policy / `0.83` memory, overridable via `POLICY_MIN_RELEVANCE` and `MEMORY_MIN_RELEVANCE`), 20 synthetic bilingual policy documents (`data/policies/`), `GET/POST /api/v1/documents`, hierarchical `source_section` rule matching, and `retrieve_policy_with_conflict_check`.
  - **8 read-only Copilot tools** (`6` domain calculation/history tools + `retrieve_policy` + `recall_memory`), **FR-19** numeric provenance post-check with single text-only repair, **FR-17** multi-turn `Conversation`/`Message` compaction excluded from FR-19 provenance and customer memory, **70+ `T-072` safety tests**, and the **T-070** offline evaluation harness (`evals/run_evaluations.py`).

## Testing, Migrations & Evaluation

- **Backend lint & tests** (with disposable `TEST_DATABASE_URL` pointing to `tahseel_test` and `TAHSEEL_APP_DB_PASSWORD` set for `0009_audit_append_only`):
  ```bash
  ruff check backend evals && ruff format --check backend evals
  cd backend && python -m pytest
  ```
- **Frontend lint, types, tests & build** (Node.js `24.15+`):
  ```bash
  cd frontend && npm run lint && npm test && npx tsc --noEmit && npm run build
  ```
- **T-070 Evaluation harness** (offline cached E5-small `614241f622f53c4eeff9890bdc4f31cfecc418b3`; set `TEST_DATABASE_URL` and `TAHSEEL_APP_DB_PASSWORD` to include PostgreSQL `pgvector` safety checks):
  ```bash
  HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 EMBEDDING_MODEL_REVISION=614241f622f53c4eeff9890bdc4f31cfecc418b3 python evals/run_evaluations.py
  ```
- **Repository tooling & corpus tests:**
  ```bash
  python -m pytest tools/test_team_tools.py tools/test_policy_corpus.py -q
  ```
- **Database migrations & demo seeding** (Alembic & CLI seeders use owner `DATABASE_URL`; app runtime uses least-privilege `APP_DATABASE_URL`):
  ```bash
  docker compose exec backend alembic upgrade head
  docker compose exec backend python -m scripts.seed_demo
  ```

---

## Where each file lives

```text
Tahseel-Copilot/
├── README.md, LICENSE, CONTRIBUTING.md, CLAUDE.md, LMS_Requirements.md, TEAM.md, PROJECT_STATUS.md, GLOSSARY.md
├── USER_GUIDE.md                              user-facing guide to dashboard figures and prototype limits
├── Tahseel_Project_Documentation_v1.pdf       LMS documentation PDF
├── docs/
│   ├── foundation/
│   │   └── Tahseel_AI_Final_Concept.md          scope, tiers, demo flow, architecture, roadmap
│   ├── governance/
│   │   ├── Tahseel_AI_Decision_Log.md           every decision: chosen, not chosen, why
│   │   └── Tahseel_AI_Consistency_Ledger.md     findings from the consolidation review and their status
│   ├── technical/
│   │   ├── Tahseel_AI_PRD.md                    detailed specification: formulas, schema, API, acceptance criteria
│   │   └── Tahseel_AI_Technical_Strength.md     trust design, memory, evaluation plan, security
│   ├── architecture/
│   │   └── Tahseel_AI_Adaptability_Strategy.md  serving many sectors: canonical schema, adapters, configuration
│   ├── business/
│   │   └── Tahseel_AI_Business_Strength.md      evidence, stakeholders, competitors, ROI, validation plan
│   ├── presentation/
│   │   └── Tahseel_AI_Final_Pitch.md            pitch, slide skeleton, demo script, Q&A
│   ├── team/                                    backlog, skills matrix, assignment plan, onboarding, team brief, AI guide
│   ├── lms/parts/                               the six parts of the documentation submitted to the LMS (01 to 06)
│   ├── diagrams/                                ERD, architecture, wireframes (dot, mmd, png, svg)
│   └── archive/                                 superseded raw material, kept for history; not requirements
├── backend/                                     FastAPI service, health endpoint, tests, and Docker configuration
├── frontend/                                    Next.js bilingual interface and tests
├── data/                                        Synthetic policy documents and future seed datasets
├── database/init/                               PostgreSQL initialization scripts
├── evals/                                       Agent, policy RAG, memory recall, safety, and ablation evaluation harness
├── deploy/                                      Docker Compose deployment documentation
├── compose.yaml                                 local backend, frontend, and PostgreSQL/pgvector stack
├── .github/                                     task form, pull request template, label script, SECURITY.md
├── tools/                                       team_tools.py: skills-based assignment and issue creation
└── _private/                                    git-ignored: screenshots and personal references
```

`CLAUDE.md` is for AI assistants working in this repository.

---

## Start here: reading order (about 25 minutes)

| Order | File | Why read it |
|---:|---|---|
| 1 | `README.md` (this file) | The big picture and the 12 key facts below |
| 2 | `PROJECT_STATUS.md` | Current merged work, open tasks, blockers, phase gates, and next steps |
| 3 | `LMS_Requirements.md` | What we must submit and how we are graded |
| 4 | `docs/foundation/Tahseel_AI_Final_Concept.md` | Exact scope: what we build, in which tier, what we do not, the demo flow |
| 5 | `docs/governance/Tahseel_AI_Decision_Log.md` | Every major choice: what we chose, what we rejected, and why |
| 6 | `docs/technical/Tahseel_AI_Technical_Strength.md` | How the design earns trust; memory design; evaluation plan, and security |
| 7 | `docs/business/Tahseel_AI_Business_Strength.md` | Evidence for the problem, stakeholders, competitors, value model, and validation plan |
| 8 | `docs/technical/Tahseel_AI_PRD.md` | Detailed formulas, data model, API, acceptance criteria, and implementation requirements |
| 9 | `docs/architecture/Tahseel_AI_Adaptability_Strategy.md` | How one platform serves sectors through configuration and adapters |
| 10 | `docs/presentation/Tahseel_AI_Final_Pitch.md` | Pitch, slide skeleton, demo script, measured-result placeholders, and likely questions |
| Anytime | `USER_GUIDE.md` | Understand dashboard figures, unavailable metrics, and prototype limits |
| Anytime | `GLOSSARY.md`, `TEAM.md` | Shared terms and team roles |
| New to the team | `docs/team/ONBOARDING.md`, then `CONTRIBUTING.md` | How to get started and how we work |

When two documents disagree, the higher one in the hierarchy wins: Decision Log, then Final Concept, then PRD, then the strength documents, then the pitch (Decision Log, D35).

---

## The 12 things everyone on the team must know

1. **Problem:** collection decisions are made from spreadsheets and memory. We turn receivables data into a ranked daily action list.
2. **Users:** the Collector uses it daily, the Finance Manager approves and oversees, the Owner sees the summary.
3. **Numbers come from tested code, never from the LLM.** The LLM explains, drafts messages, and answers questions by calling tools.
4. **The Collection Queue is a pipeline. The agent is for investigation** and open questions.
5. **Risk is a transparent weighted-rules score, not machine learning.** Every score lists its reasons.
6. **Policy is two layers:** structured rules evaluated by code, and cited document passages for explanation. If no relevant policy exists, the system says so.
7. **Customer memory stores only human-authored or rule-derived events** (notes, promises, decisions). Conversation memory is short-term context and never a source of facts.
8. **A human approves before anything consequential happens,** enforced at the API level.
9. **We use synthetic data and never claim real customers, pilots, or interviews.** Every business claim carries an evidence label.
10. **Stack:** Next.js, FastAPI, PostgreSQL with pgvector, OpenRouter for LLM access, Docker.
11. **The UI is fully Arabic (RTL) and fully English,** with a language toggle.
12. **We aim for production quality** (HTTPS, CI, logging, tests), but only after the core demo flow works.

One framing to keep in mind: **Tahseel does not prevent lateness. It is designed to shorten it and reduce forgetting** (a hypothesis we will test).

---

## Not doing (non-goals for the capstone)

Payments or wallets, automatic credit blocking, automatic WhatsApp or email sending, legal advice, a trained ML risk model, ERP or CRM integrations (only the CSV/Excel adapter is built), credit-limit recommendations. Cheque tracking and other later ideas are on the roadmap in `Final_Concept`, section 12.

---

## Working principles

- **Honesty first.** If we did not do or measure it, we do not claim it. Label assumptions as assumptions.
- **Decisions go in the Decision Log.** If you change a decision, add or edit its entry.
- **Update `PROJECT_STATUS.md`** when something is finished, blocked, or newly decided.
- **Everyone commits under their own GitHub account.** Team collaboration is graded on the repository history.
- **If a document contradicts the Decision Log, flag it** and resolve it in the log rather than leaving both.
- **Each topic has one owner file;** other files link to it instead of repeating it (D35).
- **Work through issues and pull requests,** with a reviewer, as described in `CONTRIBUTING.md` (D37).

---

## Quick start

### Prerequisites

- Git
- Docker Engine or Docker Desktop with Docker Compose v2

You do not need a separate Python or Node.js installation for the Docker Compose stack.

### 1. Clone the repository

```bash
git clone https://github.com/alialsharqawi/Tahseel-Copilot.git
cd Tahseel-Copilot
```

### 2. Create local environment settings

Copy `.env.example` to the Git-ignored `.env` file:

**PowerShell**

```powershell
Copy-Item .env.example .env
```

**macOS/Linux**

```bash
cp .env.example .env
```

Open `.env` and set a unique local value for `POSTGRES_PASSWORD` (at least 16 characters)
and a different `TAHSEEL_APP_DB_PASSWORD` for the least-privilege runtime role.
These are required by Docker Compose. Do not use a production credential or commit `.env`;
it is ignored by Git and should be mode `0600` on macOS/Linux (`chmod 600 .env`).
Compose gives exported shell variables precedence over `.env`. To make `.env` the single
source of local values, remove exported database overrides before running Compose:

**macOS/Linux**

```bash
unset POSTGRES_PASSWORD TAHSEEL_APP_DB_PASSWORD APP_DATABASE_URL POSTGRES_USER POSTGRES_DB POSTGRES_PORT DATABASE_URL
```

**PowerShell**

```powershell
'POSTGRES_PASSWORD','TAHSEEL_APP_DB_PASSWORD','APP_DATABASE_URL','POSTGRES_USER','POSTGRES_DB','POSTGRES_PORT','DATABASE_URL' | ForEach-Object {
  Remove-Item "Env:$_" -ErrorAction SilentlyContinue
}
```

Local Compose and sign-in settings:

| Setting | Required value |
|---|---|
| `POSTGRES_PASSWORD` | Required to start the database; choose a unique local password |
| `TAHSEEL_APP_DB_PASSWORD` | Required to start the backend; password for the non-owner `tahseel_app` runtime role |
| `APP_SECRET_KEY` | Required for authenticated API use and demo sign-in; at least 32 bytes. Health-only startup does not use it. |

The other database settings are optional. Their defaults are:

| Setting | Default |
|---|---|
| `POSTGRES_DB` | `tahseel` |
| `POSTGRES_USER` | `tahseel` |
| `POSTGRES_PORT` | `5433` (host port; container port stays 5432) |

Set `DOMAIN=localhost` for local use. For a public deployment, replace it with the
public DNS name.
`ALLOWED_ORIGINS` is the comma-separated list of browser origins accepted by the
frontend BFF. The local defaults allow `http://localhost:3000` and `https://localhost`;
Compose also adds `https://${DOMAIN}` for the configured proxy hostname.

OpenRouter (`OPENROUTER_API_KEY`, `OPENROUTER_BASE_URL`, `OPENROUTER_MODEL`,
`OPENROUTER_FALLBACK_MODEL`, and optional per-task overrides
`OPENROUTER_MODEL_AGENT`, `OPENROUTER_MODEL_DRAFT`, and
`OPENROUTER_MODEL_COLUMN_MAPPING`) and `EMBEDDING_MODEL` (default
`intfloat/multilingual-e5-small`) are active runtime variables forwarded to the
backend in `compose.yaml`. They power the AI Copilot, Arabic draft generation,
recommendation generation, policy RAG, customer-note recall, and opt-in assisted
column mapping. They are not required to boot the stack or use deterministic
receivables, risk, queue, forecast, and import workflows without live LLM calls.

Generate a local signing key without putting it in shell history:

```bash
openssl rand -hex 32
```

Copy the generated value into `APP_SECRET_KEY` in `.env`, and use separate synthetic
demo passwords for the Owner, Finance Manager, and Collector accounts before seeding.

If `5433` is also in use, change `POSTGRES_PORT` in `.env` to an available local port.
Keep the chosen port in `.env` for the team member's local machine; it does not affect
the database container or other services. Compose binds database, backend, and frontend
ports to loopback.

### 3. Start the stack

From the repository root:

```bash
docker compose up --build -d
docker compose ps
```

Compose starts PostgreSQL with pgvector, the FastAPI backend, the Next.js frontend, and
the Caddy reverse proxy. The PostgreSQL volume persists across restarts. If
`POSTGRES_PASSWORD` changes after the volume has been initialized, recreate only the DB
container so it receives the new local environment, synchronize the existing role, then
recreate the backend. The named database volume remains attached. From bash, run:

```bash
docker compose up -d --force-recreate db
docker compose exec -T db sh -c \
  'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -v new_password="$POSTGRES_PASSWORD"' \
  <<'SQL'
ALTER ROLE tahseel WITH PASSWORD :'new_password';
SQL
docker compose up -d --force-recreate backend
```

The command reads the updated value from the recreated DB container environment and does
not place it in the command text. If `POSTGRES_USER` was customized, replace `tahseel` in
the SQL statement with that role. This is a local-only credential sync; never delete
`postgres_data` to resolve a password mismatch.
To apply database migrations and seed optional synthetic demo data for local testing:

1. In `.env`, set `APP_SECRET_KEY` (at least 32 bytes) and the demo login password variables
   (`DEMO_OWNER_PASSWORD`, `DEMO_FINANCE_MANAGER_PASSWORD`, and `DEMO_COLLECTOR_PASSWORD`,
   or `DEMO_USER_PASSWORD`; each at least 8 characters with no leading/trailing spaces).
   Email overrides (`DEMO_OWNER_EMAIL`, `DEMO_FINANCE_MANAGER_EMAIL`,
   `DEMO_COLLECTOR_1_EMAIL`..`DEMO_COLLECTOR_3_EMAIL`) are optional and default to
   `@example.synthetic` addresses.
2. Recreate the backend service if `.env` changed, run migrations, and run the repeatable
   seed script (it is never executed automatically on app startup):

```bash
docker compose up -d --build backend
docker compose exec backend alembic upgrade head
docker compose exec backend python -m scripts.seed_demo
```

Migration `0009` (`0009_audit_append_only`) creates the non-owner `tahseel_app` login using
`TAHSEEL_APP_DB_PASSWORD` and grants it only `SELECT` and `INSERT` on `audit_logs`.
Migration `0010` (`0010_integrity_checks_indexes`) adds database-level customer-match FKs
on `payments` and `promises_to_pay`, six numeric/date `CHECK` constraints, and 14 composite
tenant indexes. The backend uses `APP_DATABASE_URL` (wired by Compose); Alembic keeps using
the owner `DATABASE_URL`.

See `backend/README.md` for full options and non-destructive repeat-run details.
The Caddy reverse proxy exposes HTTP and HTTPS on ports 80 and 443. Locally, use
`https://localhost` (Caddy's local certificate may not be trusted automatically).
Public deployment prerequisites and routing are documented in `deploy/README.md`.

### 4. Verify the services

In `docker compose ps`, the `db`, `backend`, `frontend`, and `proxy` services should
become `healthy`.

Then open:

- Frontend: https://localhost
- Frontend health: http://127.0.0.1:3000/api/health
- Backend health: http://127.0.0.1:8000/health
- PostgreSQL: `127.0.0.1:5433` by default (container port 5432)

The frontend and backend health URLs should return `{"status":"ok"}`. The public
backend health check is https://localhost/api/health. These endpoints verify service
liveness only, not end-to-end collection, policy, memory, or agent workflows.

If a port is already in use, set `POSTGRES_PORT` in `.env` to another available host port.

### 5. Stop the stack

From the repository root:

```bash
docker compose down
```

This stops and removes the Compose containers while preserving the named PostgreSQL
volume. Do not add `-v` or manually remove/prune Docker volumes unless you intend to
permanently delete the database and Caddy state after verifying a backup.

More deployment details are in `deploy/README.md`. The frontend and backend can also be
run separately using `frontend/README.md` and `backend/README.md`.

### 6. Update after a merge to `main`

Do not delete containers or volumes just because `main` changed. First update the
repository and rebuild only when the application files or Docker dependencies changed:

```bash
git switch main
git pull --ff-only origin main
docker compose up -d --build
docker compose ps
```

If a pull request contains an Alembic migration, apply it after the backend is running:

```bash
docker compose exec backend alembic upgrade head
```

Do not run downgrade or reset commands against a shared database. Check the migration
PR and back up PostgreSQL first when a migration changes existing data.
`docker compose up -d --build` recreates only containers whose configuration or image
changed. It leaves the named database, policy-document, Caddy, and embedding volumes
attached. A normal rebuild does not require `docker compose down`.

### 7. Disk and build cleanup

Containers use little writable disk; Docker images and build cache usually use the most
space. Inspect usage before cleanup:

```bash
docker system df
docker ps --size
docker volume ls
```

For routine cleanup, remove only unused build cache and dangling images:

```bash
docker builder prune -f
docker image prune -f
```

These commands do not remove running containers or named volumes. Do not use
`docker system prune --volumes`, `docker volume rm`, or `docker compose down -v`
unless the data-loss impact has been reviewed and the database backup is verified.
Use `docker compose down` only to stop and remove the Compose containers while keeping
all named volumes.

### Database backup and restore

Create a PostgreSQL custom-format backup from the running database. Keep backups
outside version control, encrypt them at rest, and copy them to protected off-host
storage:

```bash
mkdir -p backups
docker compose exec -T db sh -c \
  'pg_dump -Fc --no-owner -U "$POSTGRES_USER" "$POSTGRES_DB"' \
  > "backups/tahseel-$(date -u +%Y%m%dT%H%M%SZ).dump"
```

For a full restore, restore into a new, empty database rather than over the live
database. `pg_restore --clean --if-exists` only removes objects present in the archive;
objects created after the backup but absent from it can remain. The following example
uses `tahseel_restore`. Choose a name that does not already exist; `createdb` will fail
rather than overwrite an existing database.

```bash
docker compose stop backend
docker compose exec -T db sh -c \
  'createdb -U "$POSTGRES_USER" tahseel_restore'
docker compose exec -T db sh -c \
  'pg_restore --no-owner --exit-on-error -U "$POSTGRES_USER" -d tahseel_restore' \
  < backups/tahseel-YYYYMMDDTHHMMSSZ.dump
```

Replace the example dump filename with the backup to restore. Verify the restored
database, then set `POSTGRES_DB=tahseel_restore` in `.env` and run
`docker compose up -d --force-recreate db backend` to point the application at it.
The existing database and PostgreSQL volume are left in place. Test restores against a
non-production database regularly; do not treat a successful backup command as proof
that a backup is restorable.

## Repository code layout

```text
backend/  FastAPI service, health endpoint, tests, and Docker configuration
frontend/ Next.js bilingual interface and tests
data/      Synthetic policy corpus and future seed datasets
evals/     RAG, agent, recommendation, and safety evaluation assets
deploy/    Docker Compose deployment documentation
database/  PostgreSQL initialization scripts
```
