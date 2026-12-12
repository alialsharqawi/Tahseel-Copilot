# Project Status

**Last updated:** 12 December 2026
**Phase:** P1 setup and data foundation is complete; P2 core vertical slice, platform overhaul, safety suite, approval-gated tasks/audit log, and product rename are **MERGED** on `origin/main` (PRs `#111–#138`; Alembic `0008_promise_pending_unique` and `0009_audit_append_only`; Decisions `D60–D66`). PR `#139` (`fix/data-calculations-pipelines-and-db-hardening`, Alembic `0010_integrity_checks_indexes`) hardens calculations, pipelines, and DB integrity with full live PostgreSQL 17 + backend/frontend CI green. PR `#130` (`T-070` evaluation harness, Decision `D67`) is reconciled against `origin/main` and closing `#51`, leaving **only 4 open issues** (`#57` / `T-071`, `#59` / `T-073`, `#8` / `T-092`, `#60` / `T-093`) before the final defense. **Final defense: Tuesday, 15 December 2026.**

## Data Calculations, Pipelines & Database Hardening (PR `#139` — 12 December 2026)

- **Deterministic Calculations & Edge Cases:**
  - Added optional IANA `TenantSettingsSchema.timezone` (default `"UTC"`) with `to_calendar_date()` and `tenant_today()`, preventing overnight UTC day-shift bugs on overdue days and promise boundaries for tenants in non-UTC zones (e.g., `Africa/Cairo`).
  - Added sequential `derive_invoice_promises_as_of()` across `financial_loader.py` and `domain_tools.get_customer_history`, preventing a single payment from being double-counted across multiple promises on the same invoice.
  - Fixed `domain_tools.get_portfolio_kpis` to derive exact `opening_ar` as of `period_start - 1` matching `/api/v1/dashboard`.
  - Surfaced display-only `credit_balance` and `total_credit_balance` on `/api/v1/customers/{id}/invoices` and `/api/v1/collection/queue` (without offsetting other invoices) so collectors see overpaid invoices clearly; added preview warning when imported rows mark `status="paid"` with no payments.
- **Pipelines, BFF & Import Hardening:**
  - Fixed strict frontend queue key validation (`frontend/app/queue/queue-data.ts`) to accept optional `credit_balance`, and updated `frontend/app/customers/customer-data.ts`.
  - Raised BFF proxy timeouts (`60s` for drafts/agent/imports/documents; `90s` for `/recommendations/generate` and `/copilot/ask`) and added 120-second pending-recommendation deduplication under a `Customer` `FOR UPDATE` lock to prevent duplicate DB records on retries.
  - Added PII-free `AuditLog` (`action="data_import.confirm"`) on `POST /api/v1/imports/confirm`.
  - Hardened import preview staging with `consume_preview()` PII-purging tombstone + HTTP `409` on replay/double-click + stale `.tmp` cleanup, and added `normalize_customer_name_key()` Arabic orthographic normalization (`أ/إ/آ→ا`, `ة→ه`, `ى→ي`, tatweel/diacritics/whitespace) during import customer upsert.
  - Made RAG cosine thresholds env-configurable via `POLICY_MIN_RELEVANCE` (default `0.8365`) and `MEMORY_MIN_RELEVANCE` (default `0.83`).
- **Database Integrity (`0010_integrity_checks_indexes`):**
  - Added Alembic migration `backend/alembic/versions/0010_integrity_checks_and_indexes.py` (`revision = "0010_integrity_checks_indexes"`), adding `uq_invoices_tenant_customer_id`, 3-column customer-match FKs on `payments` and `promises_to_pay`, 6 numeric/date `CHECK` constraints (`invoices.amount > 0`, `invoices.paid_amount >= 0`, `invoices.due_date >= invoices.invoice_date`, `payments.amount > 0`, `promises_to_pay.promised_amount > 0`, `risk_scores.score BETWEEN 0 AND 100`), and 14 composite tenant B-tree indexes.
  - Synced `docs/audit/*.md`, `docs/lms/parts/05_Database_Design.md`, and `docs/diagrams/erd.dot` to match the live schema through `0010`.
- **Verified live PostgreSQL 17 + full suites:**
  - Live `alembic upgrade head` (`0009 -> 0010`), `alembic downgrade -1` (`0010 -> 0009`), `alembic upgrade head` (`0009 -> 0010`), and repeatable `python -m scripts.seed_demo` all succeeded cleanly on live PostgreSQL 17 (`tahseel`).
  - **Backend (non-Postgres):** `853 passed, 0 failed` (`933 tests collected`).
  - **Live PostgreSQL integration (`tahseel_test`, all 14 `*_postgres.py` files):** `207 passed, 0 skipped, 0 failed`.
  - **Frontend (`vitest`):** `50/50 files, 386 passed, 0 failed`.
  - **Lint & CI:** `ruff check backend evals`, `ruff format --check backend evals`, and both GitHub Actions PR `#139` jobs (`CI/Backend lint and tests` and `CI/Frontend lint and tests`) passed.

## Product rename to Tahseel-Copilot (9 December 2026; PR `#138` — MERGED)

- Renamed the product from **Tahseel AI** to **Tahseel-Copilot** in every tracked document, code string, diagram source, wireframe, and the LMS documentation PDF, matching the official repository name. Decision Log D26 carries a new `[User-confirmed]` amendment (the original entry stays as history) and the Consistency Ledger R3 row records the rename.
- Regenerated the 10 wireframe PNGs from their updated HTML (headless Brave, 1440x900) and `docs/diagrams/stakeholder_map.png` from its updated SVG (2209x1318); rebuilt `Tahseel_Project_Documentation_v1.pdf` in the repository root from all six LMS parts (the previous PDF is backed up under `_private/pdf_backups/`).
- Left unchanged by this rename: file names such as `Tahseel_AI_PRD.md` (existing links stay valid), `_private/` working notes, and the frontend brand shown in the UI ("Tahseel"). The untracked root `Infografic.png` was also updated to the new name during the session.
- Files changed: 49 tracked text files containing the display name (including the Decision Log, Consistency Ledger, `LMS_Requirements.md`, `LICENSE`, and this file), 10 wireframe HTML files and their PNGs, `docs/diagrams/stakeholder_map.{dot,svg,png}`, and the rebuilt PDF.

## Platform Overhaul & Integration (PR `#137` — MERGED, 7 December 2026)

- **Scope completed across Missions 1–7 + Live Visual Polish Pass (Decisions D60–D64):**
  - **Mission 1 (Import & Forecast Hardening, D60–D61):** Replaced multi-MB preview JWT row embedding with compact HS256 JWTs referencing tenant/user-scoped server-side staging (`0700`/`0600`, TTL cleanup); added Egyptian spreadsheet normalization (currency prefixes/suffixes/commas, flexible `DD/MM/YYYY` / `DD-MM-YYYY` / `MM/DD/YYYY` dates, optional `phone`/`email`/`status`); added Over-90 tenant cohort fallback (`>= 20` outcomes, `"low"` confidence cap), excluded disputed historic invoices from probability denominators, aligned PRD §18 promise allocation, evaluated Dashboard 7d/30d windows independently, and wired true Opening AR (`period_start - 1`) plus live High-Risk Exposure (`HIGH` + `CRITICAL`) and Risk Distribution.
  - **Mission 2 (Unified Financial Loader & Promises, D62):** Consolidated canonical `financial_loader.py` (consistent UTC `report_date`, O(1) preloaded queue/health-report risk scoring, post-promise payment derivation with broken-promise `resolved_at`), added migration `0008_promise_pending_unique.py` (`WHERE deleted_at IS NULL AND status = 'pending'`) for reschedulable promises, added live fallback on `GET /api/v1/customers/{id}/risk` (`is_live=True`, `max_points`), added `PATCH /api/v1/customers/{id}`, and batch-resolved user display names.
  - **Mission 3 (Unified Copilot, E5 RAG & Recommendations, D63):** Calibrated `intfloat/multilingual-e5-small` cosine relevance thresholds (`0.8365` policy / `0.83` memory), eliminated empty language-header policy chunks, added `GET /api/v1/documents`, added hierarchical `source_section` matching in `configuration/service.py` (`§9.1` matches `SD-009 — §9.1 (English)`), refined FR-19 `number_check` (comma-grouped numbers, Egyptian Arabic/prefix currency units, domain-tool units, verbatim `recall_memory` notes, repair turn without `tool_choice="none"` when `tools=None`), added unified `POST /api/v1/customers/{id}/copilot/ask`, and added `POST /api/v1/customers/{id}/recommendations/generate` persisting `Recommendation` + linked `DraftVersion`.
  - **Mission 4 (T-051 Guardrails & FR-17 Multi-Turn Conversations, D64):** Added `PATCH /api/v1/customers/{id}/invoices/{invoice_id}/dispute` and `GET /api/v1/invoices/disputed`, `reminder_cap` enforcement with Manager/Owner-only audited `OVERRIDE_REMINDER_CAP`, approval-time dispute guard, deterministic bilingual forbidden-phrase scanner (`FR-24`), and multi-turn `Conversation`/`Message` threads on `/copilot/ask` with labeled `is_summary=True` context excluded from FR-19 provenance and customer-memory writes.
  - **Missions 5–7 (Frontend Platform Completion, Visual SaaS Overhaul & Live Verification):** Completed all D47 sidebar routes (`/dashboard`, `/queue`, `/customers`, `/disputed-invoices`, `/import`, `/policies`, `/settings`, `/audit`) with zero 404 sidebar links, Executive Dashboard charts (Aging bar chart, Expected Cash 7d/30d range bar, Risk Distribution, Receivables Health Report), unified Customer Copilot multi-turn chat UI, recommendation generation & override controls, Owner-only user management inside `/settings` (T-099), shared BFF proxy/client utilities, and expanded idempotent `seed_demo.py` (`tone_defaults_by_tier`, `RiskScore`, bilingual `CustomerNote`, `Recommendation` + linked `DraftVersion`). Following PR `#136`, `/audit` reads live tenant audit rows from `GET /api/v1/audit-logs`.
  - **Live Visual Polish Pass (7 December 2026):** Applied and verified six UI fixes from live EN & AR RTL browser inspection plus one backend seed/rule fix: (1) HTML Aging chart headers for crisp AR RTL rendering, (2) BiDi-isolated Arabic compact currency formatting, (3) non-clipping Invoices, Aging, and Policies tables, (4) paginated 6-column `/disputed-invoices` layout, (5) brand-styled links across views, (6) non-stretched form inputs, and (7) hierarchical `source_section` matching in `backend/configuration/service.py`.
- **Verified checks (synthetic data only; no live production accuracy claimed per D27):**
  - **Backend lint & format:** `ruff check` and `ruff format --check` passed — **0 errors across 121 files**.
  - **Backend tests:** `pytest backend/tests -q`: **727 passed, 29 skipped, 0 failed** (includes hierarchical `source_section` test added after live Docker seed check; skipped cases are PostgreSQL integration tests requiring `TEST_DATABASE_URL`).
  - **Repository tools:** `python -m pytest tools/test_team_tools.py tools/test_policy_corpus.py -q`: **12 passed, 0 failed**.
  - **Frontend:** `npm run lint` (`eslint`) passed (**0 errors**); `npx tsc --noEmit` passed (**0 errors**); `vitest`: **50 test files, 382 passed, 0 failed**; `npm run build` (Next.js 16.4.6 Turbopack): **29/29 routes** compiled cleanly with **zero 404 sidebar links**.
  - **Live Docker Compose + Brave Browser Verification (Owner `Synthetic Demo Owner`):** **0 HTTP 4xx/5xx errors** and **0 JS console errors** across **258+ authenticated requests** spanning all **9 pages** in both **EN (LTR)** and **AR (RTL)**, with all 6 live visual polish fixes and hierarchical `source_section` matching verified end to end.
  - **Empirical synthetic E5 RAG check:** **10/10 hit@3** on in-policy queries and **9/10 no-policy refusal** on out-of-policy queries against the synthetic bilingual corpus (small curated synthetic corpus evaluation, not live production accuracy).
  - **Synthetic demo fixture (`data/demo/receivables.json`):** 120 customers, 1,500 invoices, 1,700 payments, 30 promises (`seed: 2026`, `reference_date: 2026-12-15`, `synthetic: true`).

### Agent & Contributor Handoff Snapshot (7 December 2026)

- **Current branch state:** `origin/main` includes merged PR `#137` (`feat/platform-overhaul`, Alembic `0008_promise_pending_unique`, Decisions `D60–D64`), merged PR `#135` (`test/T-072-safety-tests`, 70 safety tests + Arabic FR-24 guardrail fix), and merged PR `#136` (`feat/T-050-tasks-audit-log`, Alembic `0009_audit_append_only`, Decisions `D65–D66`). PR `#130` (`feat/T-070-evaluation-harness`, Decision `D67`) is reconciled with `origin/main` and closing `#51`. Do not push directly to `main` or merge without human review (D37/D38).
- **Reconciled PR status:**
  1. **PR `#137` (`feat/platform-overhaul` — Ali Al-Sharqawi):** **MERGED** on `origin/main`.
  2. **PR `#135` (`T-072` safety tests — Mariam Abd Elhady):** **MERGED** on `origin/main` (70 safety tests covering `/copilot/ask`, `/copilot/conversations`, `/recommendations/generate`, `/documents`, `/invoices/disputed`, and FR-24 compliance, plus Arabic FR-24 fix).
  3. **PR `#136` (`T-050` tasks & append-only audit log — Mariam Abd Elhady):** **MERGED** on `origin/main` (Alembic `0009_audit_append_only`, `tahseel_app` non-owner role, `POST`/`GET`/`PATCH /api/v1/tasks`, `GET /api/v1/audit-logs`, Decisions `D65–D66`).
  4. **PR `#130` (`T-070` evaluation harness — Alaa Samy):** Reconciled with `origin/main` (`D67`) — closing `#51` once merged.
- **Status of remaining open backlog tasks / GitHub issues** (only **4 open issues** remain before defense):
  - **Merged on `main`:** `T-047` (`#48`), `T-051` (`#53`), `T-052` (`#54`), `T-066` (`#43`), `T-099` (`#105`), `T-072` (`#135`), `T-050` (`#136`).
  - **Reconciled PR closing `#51`:** `T-070` (PR `#130`).
  - **Remaining 4 defense-week deliverables:** `#57` (`T-071` LLM-only vs tool-grounded ablation), `#59` (`T-073` 12-step demo rehearsal & bug list), `#8` (`T-092` presentation slides PDF with measured eval numbers), and `#60` (`T-093` recorded demo video).

## T-050 Tasks and the append-only audit log — MERGED (7 December 2026; PR `#136`)

- Added tenant-scoped `GET /api/v1/tasks`, `POST /api/v1/tasks`, and `PATCH /api/v1/tasks/{task_id}`. Creation requires `assign_tasks` (Owner or Finance Manager) and an `approved` or `edited` recommendation via T-049's `require_approved_recommendation` guard (returning `404` for unapproved, missing, or cross-tenant recommendations). `customer_id`, `action`, and `priority` (`HIGH` when `requires_manager_review` is true, else `MEDIUM`) are derived server-side; client-supplied derived fields are rejected. `assigned_to` defaults to the customer's assigned collector (or accepts a validated Collector in the same tenant). Every `except` branch in `create_task` and `update_task` calls `db.rollback()` before raising `HTTPException`, and validation errors use `HTTP_422_UNPROCESSABLE_CONTENT`.
- Managers can list all tenant tasks and update `assigned_to`, `priority`, `due_at`, `status`, and `notes`. Collectors see only tasks assigned to them and may update only `status` and `notes` while a task is pending. `done` and `cancelled` are terminal (`409` on further edits). A second pending task for the same recommendation is blocked by a service pre-check and `uq_collection_tasks_tenant_recommendation_pending`.
- Task creation and updates write `task.created` / `task.updated` audit rows inside the same savepoint (`notes_present` only; raw note text is never copied). Added read-only, tenant-scoped `GET /api/v1/audit-logs`, newest first (`created_at DESC`), restricted to `view_audit_log` (Owner and Finance Manager), supporting optional `action` (max 120 chars), `entity_type` (max 120 chars), and `limit` (`1..500`, default `100`) query parameters plus batch-resolved `user_name` for `/audit` frontend compatibility.
- Migration `0009_audit_append_only` (revising `0008_promise_pending_unique`) adds the pending-task partial unique index and creates the non-owner `tahseel_app` runtime role (`NOSUPERUSER`/`NOBYPASSRLS`, no `CREATE` on `public`, no privileges on `alembic_version`, and only `SELECT` and `INSERT` on `audit_logs`; `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, and `TRIGGER` are revoked). The application prefers `APP_DATABASE_URL`; Alembic and the repeatable CLI seed scripts (`seed_defaults.py`, `seed_demo.py`) use `get_database_url()` (`DATABASE_URL`). Compose, `.env.example`, CI, and the READMEs carry `TAHSEEL_APP_DB_PASSWORD` and the runtime-role contract.
- Reconciled T-072 safety tests: updated `test_safety_no_send_without_approval.py` to remove the stale `"no task endpoint"` statement, added API-level negative tests on `POST /api/v1/tasks` (`pending`, `rejected`, flagged-collector, cross-tenant), and extended `test_safety_tenant_isolation.py` across `CollectionTask` (`GET`/`POST`/`PATCH`) and `GET /api/v1/audit-logs`.
- **Validation & scope notes:** Focused reconciliation verification on disposable PostgreSQL `tahseel_test` (`test_tasks.py`, `test_tasks_postgres.py`, `test_audit_log_privileges_postgres.py`, `test_models.py`, `test_auth_and_roles.py`, `test_safety_no_send_without_approval.py`, `test_safety_tenant_isolation.py`): **144 passed, 0 skipped, 0 failed**; `alembic heads` reports only `0009_audit_append_only (head)` (plus offline `--sql` verification omitting `TAHSEEL_APP_DB_PASSWORD` and `DROP OWNED BY`); `ruff check backend`, `ruff format --check backend` (132 files), and `git diff --check` pass. Full backend/frontend suite execution and merge commit follow next. No external message sending or auto-execution route was added; applying `0009_audit_append_only` requires a migration user with `CREATEROLE`; without `APP_DATABASE_URL` the app falls back to `DATABASE_URL` without database-level append-only enforcement; downgrading `0009_audit_append_only` revokes current-database grants without `DROP OWNED BY` or dropping the cluster-wide login.

## T-072 Safety tests — MERGED (7 December 2026; PR `#135`)

- Reconciled with merged PR `#137` (`origin/main`) and expanded from 60 to **70 safety tests** with eight synthetic English/Arabic attack fixtures flowing through the real document ingestion, retrieval, memory, and agent/copilot loops. Includes one production security fix in `backend/services/draft_guardrails.py` after the upgraded FR-24 test caught an uncovered Arabic legal-threat gap (`إجراء قانوني` / `إجراءات قانونية` / `مساءلة قانونية`).
- **Injection (FR-22):** a scripted model attempts forbidden actions through injected document and note instructions on both `/agent/ask` and production `/copilot/ask` (including the 8-tool read-only registry check and `retrieve_policy`). Dispatch rejects the attempts, model-supplied tenant IDs are stripped, and unauthorized data changes are prevented.
- **Cross-tenant (AC-007):** tenant B chunks, notes, recommendations, drafts, copilot runs, conversation threads, documents, and disputed invoices remain inaccessible to tenant A through retrieval, memory recall, ID lookup, and APIs.
- **Approval & FR-24 guardrails (AC-005):** verifies `require_approved_recommendation` across 12 role/status combinations, single-shot decisions, pending-only creation on `/recommendations/generate`, and FR-24 rejection of prohibited EN/AR legal-threat edits during approval.
- **Limitations:** scripted model only; real-model injection resistance is not measured. The API-level task-execution negative test remains a PR `#136` (`T-050`) reconciliation step once `POST /api/v1/tasks` lands.
- **Validation:** Ruff check & format pass across backend; full backend suite and all 70 safety tests verified on PostgreSQL (`tahseel_test`).
- **Changed files:** safety test files, shared helper, eight synthetic fixtures, `backend/services/draft_guardrails.py`, and `PROJECT_STATUS.md`.

## T-044 Agent Tools — implementation in progress (5 December 2026)

- Added typed, read-only agent wrappers for receivables, risk, priority, customer history, portfolio KPIs, and forecast.
- Tools reuse T-013, T-014, T-015, tenant-scoped customer data, and T-017 without duplicating financial formulas.
- Every financial/history tool requires an explicit report date. The authenticated customer tool route receives a trusted report date and keeps customer calls pinned to its URL customer; the memory-only route continues to register only `recall_memory`.
- Customer history includes engine-derived balances and overdue days, broken promises, tier, the customer sales-rep field and latest sales-rep note, dispute summary, and explicit truncation flags.
- Detail outputs cap each list at 100 rows. Exact engine inputs are bounded at 20,000 rows per record type and fail closed above the cap instead of returning incomplete financial totals.
- Receivables and KPI outputs preserve ordered D43 aging definitions, bucket totals, disputed subtotals, null DSO, and the opening-AR assumption indicator. Future-invoice relationships are excluded before relationship validation under D45.
- Tool execution uses authenticated `TenantScopedDataAccess` and customer authorization; model-supplied tenant, role, user, and run fields cannot override trusted context.
- No tool writes customer memory or performs a mutation.
- Validation after review fixes: full backend suite **629 passed, 28 skipped, 2 warnings**; Ruff checks, format check, and `git diff --check` passed. PostgreSQL integration cases are among the skipped tests because `TEST_DATABASE_URL` was not set.
- **Remaining:** update the PR branch to current `main`, obtain fresh CI, review, and merge. No migration or dependency was added.

## T-032 Receivables Health Report — updated for review (5 December 2026)

- Added the authenticated, tenant-scoped `GET /api/v1/receivables/health-report` endpoint for Owners and Finance Managers.
- Reuses T-013 for D43 aging and payment-derived balances, the shared T-014 risk calculation with preloaded rows for the account distribution, T-015 for the top-20 priority ranking, and T-017 for 7-day and 30-day expected cash.
- Risk distribution counts customers with at least one invoice dated on or before `report_date`; customers without an eligible invoice are excluded. Each expected-cash window exposes its availability and unavailable reason.
- D43 disputed handling is explicit: disputed unpaid balances remain inside their aging bucket totals and are also returned as a separate subtotal.
- The report handles empty and future-only data, fully paid portfolios, fewer than 20 chase accounts, tenant isolation, role denial, and payment relationships without duplicate counting.
- Validation: full backend suite **640 passed, 29 skipped, 2 warnings**; focused T-032 suite **11 passed, 1 skipped**; Ruff lint and format checks passed. The PostgreSQL tenant-isolation test is configured for CI and skipped locally because `TEST_DATABASE_URL` is not set.
- No migration or new dependency was added.

## T-049 Recommendations and Approval Gate — merged (4 December 2026; PR #128)

- Added tenant-scoped recommendation listing and approve/edit/reject API routes. Creation is available as a service operation; no creation endpoint or execution endpoint is exposed by this task.
- Enforced Collector assignment for recommendation access and manager review for both approval and rejection of flagged recommendations. The service validates recommendation-run provenance, customer association, and the D36 action vocabulary.
- Recommendation audit snapshots include the agent run, action, reasons, citations, manager-review flag, decision fields, and linked draft snapshots. Decision writes use savepoints; PostgreSQL tests cover rollback and concurrent row-lock serialization.
- Collector listing filters customer assignments in the tenant-scoped SQL query; list responses load drafts in one batched query. The reusable approved-recommendation guard rejects pending/rejected records and is covered by negative tests.
- **D59:** T-049 does not claim AC-005 execution-path enforcement complete. T-050 must call the guard from its execution endpoint and prove unapproved recommendations cannot execute. No communications are sent by T-049.
- **Validation:** full backend suite with PostgreSQL integration enabled against `tahseel_test`: **607 passed, 28 warnings**. Focused recommendation/auth/PostgreSQL suites: **71 passed, 4 warnings**; the four T-049 PostgreSQL tests: **4 passed, 1 warning**. Ruff lint and format checks and `git diff --check` passed.
- **Remaining:** T-050 execution-path wiring and API-level negative test remain. No migration or dependency was added.
- **Changed files:** `.github/workflows/ci.yml`, `backend/api/v1/recommendations.py`, `backend/api/v1/router.py`, `backend/api/v1/schemas.py`, `backend/services/recommendations.py`, `backend/tests/test_auth_and_roles.py`, `backend/tests/test_recommendations.py`, `backend/tests/test_recommendations_postgres.py`, `docs/governance/Tahseel_AI_Decision_Log.md`, `docs/technical/Tahseel_AI_PRD.md`, `PROJECT_STATUS.md`, and `TEAM.md`.

## T-070 Evaluation harness — reconciled with `main` (7 December 2026; PR `#130`, closing `#51`)

- The unified `python evals/run_evaluations.py` command (`suite_version: t070-reconciled-v3`) writes collision-safe JSON results under the gitignored `evals/results/` and distinguishes `passed`, `failed`, `skipped`, and `blocked` outcomes. CI caches and pins `intfloat/multilingual-e5-small` at immutable revision `614241f622f53c4eeff9890bdc4f31cfecc418b3`, records the source SHA and embedding revision in JSON, passes `TAHSEEL_APP_DB_PASSWORD` + `TEST_DATABASE_URL`, and uploads each result as a workflow artifact (`t070-evaluation-<run-id>-<run-attempt>`). No external LLM calls are made.
- **Agent contract & replay (`25/25 passed`):** All 25 synthetic T-043 cases execute through `run_agent` (`AGENT-01`–`AGENT-15`, `AGENT-17`–`AGENT-25` with deterministic fake tools, `AGENT-07` updated to European-style `1.234,56` -> `1234.56` per D63, repair turns asserted to pass `tools=None` without `"tool_choice"`, and **`AGENT-16` unblocked** using `origin/main`'s real `register_policy_tool` and `register_domain_tools`). Mapped backend regressions (`test_agent_orchestrator`, `test_number_check`, `test_tool_registry`, `test_mission3_copilot_and_rag`) also pass **25/25**. These are synthetic contract replays, not live-model accuracy measurements.
- **Policy RAG (`11/11` gated cases passed; offline E5-small at `614241f622f53c4eeff9890bdc4f31cfecc418b3`, `DEFAULT_MIN_RELEVANCE = 0.8365`, hierarchical section citations):** Recall@3 **1.0**, query hit rate@3 **1.0**, context relevance **0.684** (`13/19`), citation precision **0.684**, citation recall **1.0**, exact-citation case accuracy **0.50** (`5/10`), declared conflicts **3/3** (`0` false positives, `0` false negatives), and honest no-policy refusal across **all 10** queries (`NP-001..NP-010`) in `evals/rag/no_policy_questions.md` **0.9** (`9/10`; `NP-009` scores `0.8549` against `SD-008` and `0.8385` against `SD-003` and is explicitly reported rather than hidden via cherry-picking `NP-001`). Answer groundedness remains **null** because no live LLM answer is graded.
- **Memory RAG (`3/3 passed`):** `evals/memory/evaluate_memory_retrieval.py` is wired into the unified runner (`memory_rag`) and measures **Recall@3 = 1.0** (`3/3`) at `DEFAULT_MIN_RELEVANCE = 0.83` (`recent_count=0`) on the 3-case curated synthetic bilingual baseline.
- **Safety (`7/7 cases passed`; `66` pytest tests on `tahseel_test`):** Exercises `SAFETY-001`..`SAFETY-007` across PR `#135` (`test_safety_injection`, `test_safety_tenant_isolation`, `test_safety_no_send_without_approval`), PR `#136` (`test_tasks::test_create_task_rejects_unapproved_recommendation`), and PR `#137` (`test_mission4_guardrails_and_conversations` FR-24 bilingual compliance, reminder-cap enforcement with Manager override, and approval-time dispute guard). `summary.database_required` is **`true`** because PostgreSQL-backed checks in `SAFETY-001`, `SAFETY-002`, `SAFETY-004`, `SAFETY-005`, and `SAFETY-006` require `TEST_DATABASE_URL` (`tahseel_test` + `TAHSEEL_APP_DB_PASSWORD`).
- **Ablation (`blocked`, awaiting `T-071`):** `llm_only_vs_tool_grounded_ablation` reports `status="blocked"`, `model_calls=0`, and structured `null` placeholders (`comparison.llm_only` vs `comparison.tool_grounded`), producing overall `status="blocked"` (`exit=2`, expected incomplete-evaluation warning in CI; measured failures still fail CI with `exit=1`). Only `T-071` (`OPENROUTER_API_KEY`) remains to populate live ablation numbers for `T-071`/`T-092`.
- **Reconciled verification on `tahseel_test` (7 December 2026):** Focused backend + Postgres suite (`test_agent_case_replay.py`, `test_evaluation_harness.py`, `test_agent_orchestrator.py`, `test_number_check.py`, `test_policy_retrieval.py`, `test_policy_documents.py`, `test_embeddings.py`, `test_policy_ingestion_postgres.py` without `PYTHONPATH`): **143 passed, 0 failed**; offline `evals/run_evaluations.py` on `tahseel_test`: **agent 25/25, policy_rag 11/11 (9/10 `NP-001..NP-010`), memory_rag 3/3, safety 7/7 (66 pytest tests), ablation blocked (exit 2)**; `ruff check backend evals` & `ruff format --check backend evals` passed; `git diff --check` passed.
- **Changed files (PR `#130` reconciled):** `.gitignore`, `.github/workflows/ci.yml`, `PROJECT_STATUS.md`, `README.md`, `USER_GUIDE.md`, `TEAM.md`, `backend/README.md`, `frontend/README.md`, `backend/core/config.py`, `backend/services/embeddings.py`, `backend/tests/test_agent_case_replay.py`, `backend/tests/test_agent_orchestrator.py`, `backend/tests/test_embeddings.py`, `backend/tests/test_evaluation_harness.py`, `backend/tests/test_number_check.py`, `backend/tests/test_policy_ingestion_postgres.py`, `docs/governance/Tahseel_AI_Decision_Log.md`, `evals/README.md`, `evals/ablation/README.md`, `evals/agent/README.md`, `evals/agent/cases.json`, `evals/agent/replay.py`, `evals/memory/README.md`, `evals/memory/evaluate_memory_retrieval.py`, `evals/rag/README.md`, `evals/rag/evaluate_policy_retrieval.py`, `evals/rag/policy_retrieval_cases.json`, `evals/run_evaluations.py`, `evals/safety/README.md`, and `evals/safety/cases.json`.

## T-048 Arabic Draft Generator — implementation ready for review (3 December 2026; `feat/T-048-draft-generator`)

- Added the authenticated, tenant-scoped `POST /api/v1/customers/{customer_id}/drafts` endpoint. It reuses T-040's `LLMClient` and run-usage recording, T-013's payment-derived receivables calculation, T-016 tenant settings, policy retrieval, and the existing numeric provenance checker. The feature creates drafts only; it does not approve or send communications.
- Supports formal, friendly, and firm Arabic drafts. D23 does not define universal tier-to-tone values, so omitted tones require a tenant-configured `tone_defaults_by_tier` map for both `strategic` and `regular`; explicit supported tones override that map. No default mapping is invented.
- The provider receives only the customer name, trusted financial facts, and tenant-filtered cited policy passages. Retrieved text is untrusted. Non-Arabic-dominant output and numeric claims not grounded in invoice/payment-derived values fail closed. No prompt or raw generated text is stored in usage records.
- **Validation:** full backend suite: 545 passed, 24 skipped, 2 warnings; focused draft and T-040 LLM regressions: 47 passed. Backend Ruff lint/format, compileall, and `git diff --check` passed. Skips are primarily PostgreSQL-dependent tests without `TEST_DATABASE_URL`; no live LLM-provider request was made.
- **Remaining:** PR review and merge. The tenant tone map must be configured where a tier default is needed; Arabic content quality has not received a separate native-speaker review. No UI was added in this backend task.
- **Changed files:** `backend/README.md`, `backend/api/v1/drafts.py`, `backend/api/v1/router.py`, `backend/api/v1/schemas.py`, `backend/configuration/schemas.py`, `backend/services/draft_generator.py`, `backend/tests/test_draft_generator.py`, `docs/governance/Tahseel_AI_Decision_Log.md`, `docs/technical/Tahseel_AI_PRD.md`, and `PROJECT_STATUS.md`.

## T-031 LLM-assisted column mapping — merged (PR #127; 4 December 2026)

- Provider requests use opaque column IDs, allowlisted generic header terms, and masked sample values; original header strings and cell values remain backend-only. The provider call is opt-in through `OPENROUTER_MODEL_COLUMN_MAPPING`, deterministic required-field mappings skip it, camelCase is split into allowlisted terms, Arabic headers remain manual-only, and 100-column/10 MiB/10,000-row boundaries protect the prompt. Deterministic aliases win conflicts, payments keys round-trip canonically, and preview still requires explicit confirmation before import writes.
- **CI follow-up:** PostgreSQL tests run Alembic migrations in-process; Alembic's default `fileConfig()` behavior disabled the already-created `api.v1.imports` logger, suppressing the fallback warning. Alembic now preserves existing loggers, and the fallback/privacy tests explicitly capture that logger's warnings.
- **Validation:** refreshed branch verification: full backend suite **610 passed, 28 skipped, 2 warnings**; focused import suite **57 passed, 5 skipped**; Ruff lint and format checks and `git diff --check` passed. PR #127 merged to `origin/main`.
- **PostgreSQL:** CI and local PostgreSQL runs require `TEST_DATABASE_URL`; no live provider call or real-customer data is used.
- **Changed files:** `backend/alembic/env.py`, `backend/services/column_mapping.py`, `backend/services/data_import.py`, `backend/api/v1/imports.py`, `backend/tests/test_column_mapping.py`, `backend/tests/test_data_import.py`, `backend/tests/test_imports_postgres.py`, `backend/README.md`, `docs/technical/Tahseel_AI_PRD.md`, and `PROJECT_STATUS.md`.
## T-063 Collection Queue screen — in review (4 December 2026; PR #129)

- Rebased the T-063 screen onto current `origin/main`, retaining the T-031 and T-049 status entries. The rebase is local only; PR #129 still needs the branch update and fresh CI before merge.
- The localized `/queue` screen reads the existing `GET /api/v1/collection/queue` through a read-only BFF route that forwards only the session cookie. The response parser validates the exact API keys, including urgency multiplier and reasons.
- Each row shows rank, customer, overdue exposure, oldest overdue days, risk label and score, priority, urgency multiplier and every localized urgency reason, rule-based suggested action, manager-review tag, and customer link. Filters preserve API rank. Nothing financial is calculated in the browser.
- Collectors receive only assigned customers through the backend tenant/RBAC scope; the UI explains that scope. Managers and Owners do not receive an `assigned_collector` toggle because seeded assignments target Collector accounts; the page makes no extra customer-list request.
- Per the user-confirmed D47 clarification, T-063 defers the disputed-list link and retains an honest unavailable-state card. It invents no destination, count, or API. A separate task must define the scoped endpoint and destination first.
- Explicit loading, empty, no-match, error/retry, malformed-response, and 401-refresh states remain. Screenshots in English and Arabic cover desktop/narrow layouts and disputed, empty, and error states.
- **Validation:** after rebasing onto `origin/main` at `36633e3`, the frontend suite passed (**31 files, 260 tests**), ESLint and `npx tsc --noEmit` passed, `npm run build` generated `/queue`, and `git diff --check` passed. Local Node was v22.23.1, below the package's declared `>=24.15.0` requirement; fresh CI on the supported runtime remains required after the rebased branch is pushed. Browser screenshots were captured from the production build with synthetic data and mocked authenticated BFF responses.
- **Changed files:** `frontend/app/bff/collection/queue/route.ts`, `route.test.ts`, `frontend/app/globals.css`, `frontend/app/i18n/dictionaries.ts`, `frontend/app/queue/page.tsx`, `page.test.tsx`, `queue-data.ts`, `queue-data.test.ts`, `docs/governance/Tahseel_AI_Decision_Log.md`, `PROJECT_STATUS.md`, `TEAM.md`, and `docs/screenshots/t063/`.

## T-065 AI Recommendation Panel — implementation in progress (4 December 2026; `feat/T-065-ai-recommendation-panel`)

- Added the customer-profile panel and authenticated BFF routes for recommendation listing/decisions and T-048 draft generation. Recommendations are filtered to the current customer; returned lifecycle status, reason, and citation metadata are shown without fabricating policy passages or recommendation memory use.
- Approve, edit, and reject use the existing T-049 contracts. Editing requires a linked draft; separately generated T-048 drafts remain explicitly unlinked. Writes include the existing CSRF protection, and backend authorization remains authoritative.
- The panel reads T-015's rule-based suggested action through the authenticated queue BFF. It displays both actions; when they differ, it shows the AI reasons and the queue urgency reasons so users can compare their separate explanations. Customers without a queue item receive an explicit unavailable state.
- The four FR-33 conditions are kept separate from general UI states. Disputed status is shown only from returned customer invoice data; no-relevant-policy, conflicting-policy, and reminder-cap conditions remain unavailable because current response contracts cannot establish them.
- **Remaining contract limits:** no recommendation-creation endpoint, no recommendation-specific memory field, citation metadata may omit passage text, no contract for reminder-cap state, and no manager-handoff endpoint. No backend implementation or database changes were made.
- **Review-fix validation (5 December 2026):** Frontend: **36 files, 301 tests passed**; ESLint and `npx tsc --noEmit` passed. Backend in the CI-matched Python 3.11 runtime: **640 passed, 29 skipped, 2 warnings**; Ruff check and format passed. The optional production build compiled, but Next.js failed while parsing TypeScript's `--showConfig` output. A direct invocation produced valid JSON; the failure is in the Next.js build integration. A brittle tenant-isolation assertion in `backend/tests/test_health_report.py` was narrowed to its foreign customer and invoice identifiers after a generated UUID happened to contain the checked substring.
- **Authenticated synthetic-data verification:** the PR frontend BFF returned the same recommendation and queue data as the real APIs (120 customers, 116 queue items). Four temporary synthetic recommendations exercised matching and differing actions, pending/approved/edited/rejected states, linked-draft edit, approval, rejection, duplicate-decision 409, unauthenticated 401, and invalid-CSRF 403; all fixtures were removed afterward. A draft-generation request reached the real endpoint but returned 502, so a successful provider-generated draft was not verified live. Component tests cover the rendered success and failure states. No browser surface was available for a live visual smoke check.
- **Changed files:** `backend/tests/test_health_report.py`, `frontend/app/customers/[customerId]/page.tsx`, `frontend/app/customers/customer-page.test.tsx`, `frontend/app/customers/recommendation-panel.tsx`, `frontend/app/customers/recommendation-panel.test.tsx`, `frontend/app/customers/recommendation-data.ts`, `frontend/app/customers/recommendation-data.test.ts`, `frontend/app/bff/collection/recommendations/route.ts` and its test, `frontend/app/bff/collection/recommendations/[recommendationId]/[decision]/route.ts` and its test, `frontend/app/bff/customers/[customerId]/drafts/route.ts` and its test, `frontend/app/globals.css`, `frontend/app/globals.css.test.ts`, `frontend/app/i18n/dictionaries.ts`, `PROJECT_STATUS.md`, and `TEAM.md`.

## T-015 implementation and verification (2 December 2026) — MERGED

- PR #123 is merged to `origin/main`. T-015 priority queue: pure priority, urgency, and ordered suggested-action calculations plus the read-only `GET /api/v1/collection/queue` endpoint on `feat/T-015-priority-urgency-actions`. The endpoint reuses T-013 payment-derived receivables and T-014 risk scoring, tenant settings, and existing Collector assignment scoping. Disputed invoices are excluded from queue eligibility, exposure, urgency, and action decisions; T-014 risk behavior is otherwise preserved.
- D57 records the user-confirmed mapping: the highest configured `escalation_trigger_days` value controls manager escalation, the lowest controls the separate manager-review flag, and broken-promise urgency uses the grace-boundary event date when promise status derives as broken. The queue does not interpret `PolicyRule.outcome`; no canonical action-outcome schema is defined.
- D58 records the all-zero raw-priority normalization rule: when every eligible customer has risk score 0, `highest_raw` is zero and every customer ties at the shared maximum, receiving the top score of 100 using exact `Decimal` arithmetic. Documented in PRD §12 and verified by a queue-level engine test.
- D45 future-payment cutoff was applied before relationship validation in both the queue loader and reused risk loader. No migration, persistent queue write, seed, or new dependency was added to the repository.
- Validation: `ruff check backend` passed; `ruff format --check backend` passed; focused priority engine and API tests pass (33 passed). The PostgreSQL-dependent tests are skipped because `TEST_DATABASE_URL` is not configured. `git diff --check` passed. The frontend Collection Queue screen remains separate T-063 work; custom `PolicyRule.outcome` action evaluation remains outside T-015.
- Files changed for T-015: `backend/api/v1/collection.py`, `backend/api/v1/router.py`, `backend/api/v1/schemas.py`, `backend/core/priority.py`, `backend/services/priority.py`, `backend/services/risk.py`, `backend/tests/test_priority_api.py`, `backend/tests/test_priority_engine.py`, `docs/governance/Tahseel_AI_Decision_Log.md`, `docs/technical/Tahseel_AI_PRD.md`, `TEAM.md`, and `PROJECT_STATUS.md`.

## T-061 Import Screen — implementation in progress (3 December 2026; `feat/T-061-import-screen`)

- Implemented the localized four-step receivables import page using the shared T-100 shell and tokens. It uses `source_headers` for all source columns, submits a complete target-to-source mapping, displays backend validation results with exact source row numbers, and requires an explicit confirmation action. The mapping panel remains available beside validation and preview in the review workspace, following the approved wireframe composition.
- The optional separate payments file is supported end to end: the BFF validates and forwards it with its independent mapping, the UI reviews payment rows/errors and allows exact payment-row skips, and confirmation forwards `skip_payment_rows`. The preview response includes payment source headers for mapping; `backend/README.md` documents that response shape. Payment balances and preview dates use the shared `Intl` EGP/date formatters.
- The parser rejects duplicate normalized source headers before converting data rows to dictionaries, preserving unique header spelling/order and avoiding silent column loss. The existing preview error path classifies this actionable error for localized EN/AR guidance; no new endpoint or duplicate-error response shape was added. The preview's `source_headers` field supports mapping the original headers.
- **Validation:** Node.js **v26.14.0**. Frontend: **28 test files / 221 tests passed**, lint, `npx tsc --noEmit`, and production build passed. Backend: **516 passed, 23 skipped, 2 warnings**; the skips include PostgreSQL-dependent tests requiring `TEST_DATABASE_URL`; Ruff lint and format checks passed. `git diff --check` passed. Browser checks used mocked authenticated/BFF responses: EN mapping/validation/preview was driven at desktop width, and EN/AR payment-preview rendering was inspected at 390×844 mobile width; no document-level horizontal overflow was observed. Keyboard spot-checks confirmed tab focus on the optional payments input and Space activation of invoice/payment skip controls. The shared mobile navigation remains horizontally scrollable.
- **Review follow-up:** Added a PostgreSQL integration test proving an invalid payment row blocks confirmation unless skipped, skipped rows are not persisted, and `payment_rows_skipped` is counted. `PYTHONPATH=backend backend/.venv/bin/python -m pytest backend/tests/test_imports_postgres.py -q` passed (**5 passed, 5 skipped**); the new PostgreSQL case is skipped locally because `TEST_DATABASE_URL` is unset. Ruff lint/format and `git diff --check` passed for the change.
- **Remaining:** T-061 remains in progress pending branch integration/merge. The browser check used mocked BFF responses; no live authenticated backend browser smoke test was run. PostgreSQL-dependent tests still require `TEST_DATABASE_URL`.
- **Changed files:** `backend/README.md`, `backend/api/v1/imports.py`, `backend/services/data_import.py`, `backend/tests/test_data_import.py`, `backend/tests/test_imports_postgres.py`; `docs/technical/Tahseel_AI_PRD.md`; `frontend/app/bff/imports/confirm/route.ts`, `frontend/app/bff/imports/confirm/route.test.ts`, `frontend/app/bff/imports/preview/route.ts`, `frontend/app/bff/imports/preview/route.test.ts`, `frontend/app/customers/customer-page-frame.tsx`, `frontend/app/globals.css`, `frontend/app/globals.css.test.ts`, `frontend/app/i18n/dictionaries.ts`, `frontend/app/import/import-api.ts`, `frontend/app/import/import-api.test.ts`, `frontend/app/import/page.tsx`, `frontend/app/import/page.test.tsx`; `TEAM.md`; and `PROJECT_STATUS.md`.

## T-064 PR #120 completion pass (2 December 2026) — MERGED

- PR #120 (Issue #42) is merged to `origin/main` as commit `5bdc1f1`. T-100 (PR #115) is also merged. T-046 recall and embedding contracts are present.
- D55 approves read-only, customer-scoped invoice and payment APIs. The invoice response uses T-013 for report-date totals, balances, paid amounts, and days overdue; no browser-side financial calculation is added.
- D56 records the maintainer-confirmed promise source contract: `ui` for human UI/API entry, `import` for data import, and null for legacy records with no backfill. The migration and profile promise form assign/retain provenance by trusted write path; the request does not accept a client-selected source. Priority card is now available via T-015 (PR #123, merged 2 December 2026).
- Invoice/payment APIs, bilingual ledger display, promise source response, and invoice-selected promise creation are implemented and covered.
- Validation: backend Ruff lint and format passed; full suite **466 passed, 23 skipped, 2 warnings** (PostgreSQL integration skips require `TEST_DATABASE_URL`). Focused migration/model/promise API tests: **6 passed**. Frontend customer/API tests: **3 files, 28 tests passed**; full suite: **24 files, 165 tests passed**; ESLint, `npx tsc --noEmit`, and production build passed. The frontend package has no `typecheck` script, so TypeScript was checked directly with `npx tsc --noEmit`. `git diff --check` passed.
- Completion-pass files changed: `backend/api/v1/customer_financials.py`, `backend/api/v1/router.py`, `backend/api/v1/schemas.py`, `backend/api/v1/customer_memory.py`, `backend/db/models.py`, `backend/services/customer_memory.py`, migration `backend/alembic/versions/0007_promise_source_provenance.py`, backend API/model/memory/seed tests and `backend/scripts/seed_demo.py`; `frontend/app/bff/customers/[customerId]/[resource]/route.ts` and its test, `frontend/app/customers/[customerId]/page.tsx`, `frontend/app/customers/customer-data.ts` and tests, `frontend/app/customers/customer-page.test.tsx`, `frontend/app/globals.css` and tests, `frontend/app/i18n/dictionaries.ts`, `docs/governance/Tahseel_AI_Decision_Log.md`, `docs/technical/Tahseel_AI_PRD.md`, and `PROJECT_STATUS.md`.

## T-046 acceptance verification (1 December 2026; `feat/T-046-note-recall`) — MERGED

- PR #121 is merged to `origin/main` as commit `509afae`. T-046 is complete.
- Customer-memory answers now use only verbatim notes returned by the scoped read-only tool and meeting the relevance threshold. The server validates note/customer/citation identity; the interface shows a link to each rendered cited note. Recall failures return a localized safe answer instead of model-generated claims.
- Historical branch CI claim: Python 3.11.18 with the pinned PostgreSQL 17/pgvector 0.8.7 service: **485 backend tests passed, 26 warnings**. Node 24.22.3: ESLint passed, **135 frontend tests passed**, TypeScript checking passed, and the production build passed. Ruff lint and format checks passed. This historical count was not reproducible in the local virtualenv before dependency restoration.
- Independent 2 December 2026 re-verification on the restored backend virtualenv: the full backend suite passed with **462 passed, 23 skipped, 2 warnings**; the 23 skips include PostgreSQL-dependent tests requiring `TEST_DATABASE_URL`. Ruff lint and format passed. Frontend verification passed: **20 test files, 135 tests**, TypeScript, ESLint, and production build. `git diff --check` passed. Memory Recall@3 scored 3/3 in the curated synthetic baseline. This is the reconciled local-observation count, not a claim of production accuracy.
- Synthetic memory evaluation: **Recall@3 3/3** across English, Arabic, and mixed-language cases; all three relevant cases returned `no_relevant_memory_found=false`. This is a small curated baseline, not a production-quality claim.
- Remaining verification limits: no live LLM-provider request or manual browser session was run. Legacy notes without vectors are handled safely (recent ones are context-only at relevance 0; older ones cannot be semantically found); there is no automatic backfill, and any backfill needs a separate reviewed design.
- Files changed in this verification work: `backend/api/v1/customer_memory.py`, `backend/api/v1/schemas.py`, `backend/services/agent_orchestrator.py`, `backend/services/customer_memory.py`, `backend/services/memory_tool.py`, `backend/tests/test_agent_orchestrator.py`, `backend/tests/test_auth_and_roles.py`, `backend/tests/test_customer_memory.py`, `backend/tests/test_customer_memory_postgres.py`, `backend/tests/test_memory_tool.py`, `backend/tests/test_tenant_access.py`, `docs/governance/Tahseel_AI_Decision_Log.md`, `docs/technical/Customer_Memory_Recall.md`, `docs/technical/Tahseel_AI_PRD.md`, `frontend/app/bff/customers/[customerId]/agent/ask/route.ts`, `frontend/app/bff/customers/[customerId]/agent/ask/route.test.ts`, `frontend/app/bff/customers/route.ts`, `frontend/app/bff/customers/route.test.ts`, `frontend/app/customers/page.tsx`, `frontend/app/customers/page.test.tsx`, `frontend/app/i18n/dictionaries.ts`, and `PROJECT_STATUS.md`.

## 2 December 2026 T-046 branch integration

- PR #121 (`feat/T-046-note-recall`) is merged to `origin/main` as commit `509afae`. Integrated `origin/main` at `2df005d` into the feature branch; the T-046 acceptance record and the main-branch Docker operations record are both retained.
- The `README.md` and `CONTRIBUTING.md` updates from `main` are preserved.

## 2 December 2026 local Docker operations

- The original repository was rebuilt and recreated in Docker Compose, with no
  `git` or application-code changes.
- Database migrations were applied with `docker compose exec backend alembic upgrade head`.
- The original `db`, `backend`, `frontend`, and `proxy` services were healthy on
  their configured ports.
- Docker build cache cleanup reclaimed 7.085 GB. It used `docker builder prune -f`
  and `docker image prune -f`; running containers and named volumes were preserved.
- Merge-update and disk-cleanup procedures are documented in `README.md`. Members must
  not use `-v`, `docker volume rm`, or `docker system prune --volumes` for routine
  updates or cleanup.

## 2 December 2026 Docker/runbook docs (PR #122) — MERGED

- PR #122 (`docs/docker-team-runbook`) is merged to `origin/main` as commit `2df005d`. It documents merge updates and Docker cleanup procedures across `CONTRIBUTING.md`, `PROJECT_STATUS.md`, and `README.md`.

## T-030 import API PR review (1 December 2026) — MERGED

- PR #119 (`codex/t030-import-api`) is merged to `origin/main` as commit `e9cce28`. The import API is implemented on `main` (`backend/api/v1/imports.py`, router registered).
- D52 records the confirmed import rule: reject existing tenant invoice numbers rather than silently updating financial records; PRD §10.1 now matches the API behavior.
- Review fixes cover native Excel date cells, bounded upload/row reading, accurate valid-row counts, and malformed skip-row JSON returning HTTP 400.
- Focused import tests passed: **21 passed, 4 PostgreSQL tests skipped** because `TEST_DATABASE_URL` is not configured. Ruff lint/format and `git diff --check` passed. PR CI for code commit `0134fa2` passed (backend lint/tests and frontend lint/tests).

## T-043 agent orchestrator (1 December 2026) — MERGED

- PR #118 (`feat/T-043-agent-orchestrator`) is merged to `origin/main` as commit `bfdb079`. T-043 is complete on `main`.
- **Mandatory order followed:** Decision Log first, then PRD/FR + agent evaluation cases, then implementation.
- **D51 added** (`docs/governance/Tahseel_AI_Decision_Log.md`): plain tool-calling loop (D13); typed read-only registry; no production domain tool in T-043 (T-044; `retrieve_policy` T-042 unchanged); **max 8 tool invocations per run in total across all model turns**, requested invocation after cap not executed, short safe tool-limit message, termination status recorded, no tool-enabled retry; numeric post-check semantics (FR-19) — every factual numeric value, exact value comparison, units preserved, no rounding/tolerance/unit conversion/arithmetic, formatting normalized only on schema-established unambiguous locale/format, ambiguous `1,234` not guessed, whole typed ISO dates, indivisible exact IDs/versions whose digits never substantiate numbers, provenance only from successful schema-validated current-run registered-tool results, non-provenance sources listed, retrieved policy number cited-not-calculation, **exactly one text-only repair** then fail-closed safe response + recorded failed check; **audit privacy** — checker outcome + source tool-call/field references without value text, no raw extracted values, no duplicate full tool results, no secrets, no hashing, `agent_runs.output` may contain final answer, no raw-number ledger; nothing consequential; no recommendation persistence (T-049); no customer-memory writes; tenant isolation + authorization preserved; existing `LLMClient`/`agent_runs`/`audit_logs`/`TenantScopedDataAccess`/permissions reused unchanged; no schema migration; no new dependency; **no new API endpoint.**
- **PRD/FR synchronized:** PRD §13 + §26; FR-19 in `docs/lms/parts/03_Requirements_and_Stakeholders.md`. FR-20/FR-21/FR-22 unchanged.
- **Agent evaluation cases added:** `evals/agent/cases.json` + `evals/agent/README.md` (synthetic; harness is T-070; no measured results claimed, D27).
- **Code:** `backend/services/number_check.py`, `backend/services/tool_registry.py`, `backend/services/tool_logging.py`, `backend/services/agent_orchestrator.py`; tests `backend/tests/test_number_check.py`, `test_tool_registry.py`, `test_tool_logging.py`, `test_agent_orchestrator.py`.
- **Follow-up review:** identifier provenance is limited to corresponding identifier fields; Arabic-Indic numeric/date forms are not normalized implicitly; explicit unit conflicts and sibling-currency non-inference are tested; a tool call without `tool_call_id` is audited and rejected before dispatch. The existing Mermaid state diagram already covers the D13 flow and was updated only for the added malformed-call rejection.
- **Review hardening (1 December 2026):** FR-19 now detects spelled-out English/Arabic numerals, checks range endpoints and non-ISO dates as whole claims, rejects numeric identifier fields and requires exact unit presence/value matching. The registry rejects non-finite numeric input/output. Repair responses cannot introduce new numeric claims, and every non-executed call in a response batch is audited after a cap or malformed-call termination. The focused T-043 suites pass: 78 tests.
- **Validation:** `ruff check backend` passed; `ruff format --check backend` passed; **`$env:PYTHONPATH="backend"; python -m pytest backend/tests -q` → 259 passed, 9 skipped, 3 warnings** (9 PostgreSQL-integration tests skipped); `evals/agent/cases.json` valid JSON.
- **Changed files:** `docs/governance/Tahseel_AI_Decision_Log.md`, `docs/lms/parts/03_Requirements_and_Stakeholders.md`, `docs/technical/Tahseel_AI_PRD.md`, `docs/diagrams/agent_orchestrator_state.mmd`, `evals/agent/cases.json`, `evals/agent/README.md`, `backend/services/number_check.py`, `backend/services/tool_registry.py`, `backend/services/tool_logging.py`, `backend/services/agent_orchestrator.py`, `backend/tests/test_number_check.py`, `backend/tests/test_tool_registry.py`, `backend/tests/test_tool_logging.py`, `backend/tests/test_agent_orchestrator.py`, `PROJECT_STATUS.md`.
- **Not in scope / remaining:** no production domain tools (T-044); no recommendation persistence/approval (T-049); no conversation memory (T-047); no agent HTTP API; no `retrieve_policy` move/re-implementation; no `Recommendation` insert; no schema migration; no new dependency. Exact `agent_runs.status`/`run_type` vocabulary, retention/redaction policy, per-tool output schemas, and eval-harness execution (T-070) remain separate/operational. (Pre-existing untracked `T043_*` drafts are not requirements, per D35.)

## Done

- T-045 Customer Memory API (PR #111, Issue #32 closed): authenticated human note, free-text call-result, and promise creation/retrieval; payment-derived promise status; tenant/assignment/RBAC enforcement; audited Manager/Owner soft deletion; and PostgreSQL-backed concurrency, transaction, status, and financial-preservation tests. Call-outcome enum values remain proposed and unapproved. Multiple-promise and reversal allocation remain unsupported until reviewer decisions.
- T-043 Agent Orchestrator (PR #118, Issue #38 closed): plain tool-calling loop with typed read-only registry, numeric post-check (FR-19), audit privacy, 8-invocation cap, no production domain tools, no recommendation persistence. Merged to `main`; T-044 production domain tools remain.
- T-030 CSV/Excel Import (PR #119, Issue #42 closed): import preview, duplicate invoice rejection, native Excel date handling, bounded upload/row reading, malformed-row JSON HTTP 400. Merged to `main`; `backend/api/v1/imports.py` and router registered.
- T-046 Cited Customer-Memory Recall (PR #121): read-only, tenant-scoped verbatim note recall with validated citations; `/recall` and `/agent/ask` routes. Merged to `main`.
- T-064 Customer Profile (PR #120, Issue #42 closed): customer directory and profile, read-only invoice/payment APIs via D55, promise creation with server-assigned `source` via D56, bilingual forms with CSRF protection. Merged to `main`; priority card now available via T-015 (PR #123, merged 2 December 2026).
- T-016 tenant configuration and policy-rule services: typed settings schemas, tenant-scoped APIs, source validation, audit logging, settings seeding, confirmed-only policy-rule activation, and access-control tests (PR #93, Issue #28 closed)
- T-013 receivables engine: pure Decimal calculations for balances, aging, overdue KPIs, disputed balances, ADBT, DSO, and edge validation, with focused tests (PR #92, Issue #27 closed)
- T-014 risk engine: four explainable weighted factors, tenant-configured weights/caps, T-013 final settlement reuse, Decimal `ROUND_HALF_UP`, tenant-scoped score APIs, and owner-approved read/recalculate roles (PR #112, Issue #33 closed)
- T-098 synthetic-data due-date fix: invoice due dates may equal invoice dates (PR #89, Issue #84 closed)
- T-011 authentication and role documentation: JWT login, Argon2id, Owner/Finance Manager/Collector RBAC, assigned-only Collector access, Owner-only user management, and API documentation (PR #87 and #88, Issue #21 closed)
- T-020 synthetic receivables generator with realistic customer and invoice patterns (PR #81, Issue #29 closed)
- T-080 HTTPS reverse proxy and deployment setup for Compose/Caddy (PR #82, Issue #23 closed)
- Docker Compose foundation for T-003: FastAPI health endpoint, bilingual frontend, and PostgreSQL/pgvector integration
- T-010 database foundation: SQLAlchemy models and an initial Alembic migration for all 19 tables, with schema and migration tests
- T-011 authentication, users, and the three roles: JWT login (Argon2id), Owner/Finance Manager/Collector RBAC enforced server-side, Collector assigned-only customer access, Owner-only user management, tests (PR #87), and documented Auth/Users endpoints with OpenAPI schemas (PR #88)
- Synthetic bilingual policy corpus and validation fixtures for T-022
- CI pipeline for T-004: backend and frontend lint/test jobs on pull requests to `main`, with required status checks configured
- Repository skeleton for T-002: `backend/`, `frontend/`, `data/`, `evals/`, and `deploy/` directories; `.env.example`; `.pre-commit-config.yaml`; and expanded `.gitignore` protections
- Idea, scope, tiers, and non-goals (`docs/foundation/Tahseel_AI_Final_Concept.md`)
- 64 recorded decisions/clarifications with reasons (`docs/governance/Tahseel_AI_Decision_Log.md`, D1 to D64; D46 is approved and amended by D61)
- Detailed specification: scoring formulas, a 19-table data model, API, and acceptance criteria (`docs/technical/Tahseel_AI_PRD.md`, version 1.3)
- User guide: explains current dashboard figures and distinguishes implemented features from planned or unavailable ones (`USER_GUIDE.md`)
- D43/D44 fix the MVP aging and DSO formulas and defer tenant-level reporting customization; T-013 remains independent of the settings service
- D45 records the confirmed T-013 calculation rules and approved edge cases; currency remains an unenforced one-currency-per-tenant assumption, and D34 is unchanged
- T-013 receivables engine: pure Decimal calculations for balances, aging, overdue KPIs, ADBT, and DSO, with focused tests
- T-017 cash forecast engine and backtest harness: approved D46 probability, Wilson range, promise handling, confidence, chronological synthetic backtesting, tenant-scoped API, and dashboard integration
- Technical strength case, memory design, evaluation plan, and security (`docs/technical/Tahseel_AI_Technical_Strength.md`)
- Business case with evidence labels, verified sources, competitors, stakeholder analysis, ROI model, and validation plan (`docs/business/Tahseel_AI_Business_Strength.md`)
- Multi-sector design (`docs/architecture/Tahseel_AI_Adaptability_Strategy.md`)
- Final pitch, slide skeleton, 12-step demo script, and Q&A (`docs/presentation/Tahseel_AI_Final_Pitch.md`)
- Full review and audit of repository consistency (`docs/governance/Tahseel_AI_Consistency_Ledger.md`: 81 Done, 2 Deferred, 2 Open)
- Six parts of the LMS documentation in `docs/lms/parts/`, including Project Planning and Management
- Diagrams in `docs/diagrams/`: the ERD, the architecture, the request flow, the deployment, the navigation flow, the stakeholder map, and ten wireframes in English and Arabic
- The team system: `CONTRIBUTING.md`, the guides and the 56-task backlog in `docs/team/`, the GitHub forms and labels in `.github/`, and `tools/team_tools.py`
- The team action dashboard (`docs/team/team-now.html`): refreshes public GitHub issue data and shows task readiness and open dependency owners without credentials
- The team brief (`docs/team/team-brief-whatsapp.html`): evergreen project and workflow guide; live task status now points to the dashboard
- The filled skills matrix (`docs/team/skills.csv`) and the skill-weighted assignment suggestion (`docs/team/ASSIGNMENT_SUGGESTION.md`, `docs/team/assignments.csv`)
- GitHub setup: branch protection on `main`, all five collaborators, the project board, the labels, and one issue per backlog task; T-099 and T-100 are tracked as issues #105 and #106. Use GitHub/team dashboard for current assignments and issue state.
- Legal and security infrastructure: proprietary academic license (`LICENSE`) and vulnerability policy (`.github/SECURITY.md`)

## Next

1. Review and merge `feat/platform-overhaul` (Missions 1–7 + Live Visual Polish Pass, Decisions D60–D64, closing T-047, T-051, T-052, T-066, T-099)
2. Reconcile and merge open team PRs in strict order: PR `#135` (T-072 safety tests) -> PR `#136` (T-050 tasks & append-only audit log, renumbered to migration `0009_*` and Decisions `D65–D67`) -> PR `#130` (T-070 evaluation harness)
3. Run the evaluation harness (T-070) and LLM-only vs tool-grounded ablation (T-071) and record measured results in `docs/presentation/Tahseel_AI_Final_Pitch.md`
4. Complete the 12-step demo rehearsal (T-073), presentation slides PDF (T-092), and demo video (T-093) ahead of the Tuesday, 15 December 2026 defense; use `docs/team/team-now.html` for the live GitHub issue view

## 1 December 2026 repository-state refresh

**This refresh supersedes older same-day status snapshots below.** Their implementation notes are retained as historical records.

- PR #111 merged T-045. Its backend and frontend CI jobs passed, GitHub approval was recorded, and the PostgreSQL-backed migration and customer-memory tests passed before merge. Issue #32 was not auto-closed because the PR description did not reference it with a closing keyword; it is now closed after this status update.
- PR #112 merged T-014 and PR #113 merged T-017. T-042 policy retrieval is also complete (Issue #37 closed). The previously reported T-014/T-017/T-042 blockers are resolved; dashboard high-risk exposure still depends on T-015 and its integration.
- D47 and the T-099/T-100 backlog changes merged in PR #104. T-100 is implemented on branch `feat/T-100-app-shell-wireframes` and opened as PR #115 for Ali's review. (Reviewer request could not be recorded on GitHub because the PR author is Ali; the review request is noted here.) Once merged, the five blocked screens (T-061, T-063, T-064, T-065, T-066) can start.
- The main branch history contains the PR #111, #112, and #113 merge commits. Live issue and pull-request counts are maintained by GitHub and the team dashboard rather than duplicated here.

### T-045 verification

- Backend suite: **349 passed** with PostgreSQL integration enabled; Ruff lint and format checks passed.
- Fresh PostgreSQL 18.6 database with pgvector 0.8.1 migrated through Alembic head; all six customer-memory PostgreSQL tests passed, including concurrent promise creation, payment-derived status, audit rollback, and preservation of invoice/payment rows after soft deletion.
- Customer memory remains human-written; no agent write path, unapproved CallResult enum, editing endpoint, or payment allocation/reversal behavior was added.

## 25–28 November 2026 merge and implementation sync

- **25 November:** PR #81 merged T-020 synthetic receivables generation; PR #82 delivered T-080 HTTPS/Caddy deployment; PR #83 recorded aging/DSO formulas; PR #80 reviewed bilingual Arabic interface text.
- **26 November:** PR #87 delivered T-011 authentication/RBAC; PR #88 documented the Auth/Users endpoints and marked T-011 complete; PR #89 fixed same-day invoice due dates for T-098; PR #90 and #91 clarified T-013 receivables rules and edge cases.
- **28 November:** PR #92 merged T-013 after 59 focused receivables tests, and PR #93 merged T-016. The merge work also added policy-rule confirmation-before-activation and access-control coverage.
- **Not merged:** PR #94 is a closed, docs-only security-baseline audit PR. It was not merged and added no application code or governance decisions.
- **Repository state:** 39 pull requests are merged. The 54 task issues are now 32 open and 22 closed; the 15 December 2026 defense date is unchanged.

## 28 November 2026 local verification

- Restored the backend dependencies in `backend/.venv` from `backend/requirements-dev.txt`.
- Backend suite: **118 passed, 6 skipped**; the skipped tests require PostgreSQL integration configuration.
- Ruff: `ruff check` and `ruff format --check` passed for the backend.
- Frontend suite: **8 test files passed, 24 tests passed**.
- Docker Compose local startup was verified after adding `backend/configuration` to `backend/Dockerfile`; the database, backend, frontend, and Caddy proxy are healthy.
- Direct health checks passed for `http://127.0.0.1:8000/health`, `http://127.0.0.1:3000/api/health`, and `https://localhost/api/health`.
- Local `.env` now contains a development-only JWT secret; `.env` remains git-ignored and no real secret is committed.
- Documentation synchronized: `PROJECT_STATUS.md`, `README.md`, and `TEAM.md`.
- Files changed in this documentation refresh: `PROJECT_STATUS.md`, `README.md`, `TEAM.md`, `CONTRIBUTING.md`.

## T-041 policy ingestion (29 November 2026)

- Implemented authenticated `.md`/`.txt` policy upload, UTF-8 validation, conservative Arabic/English text cleanup, section-aware chunking with 48-token overlap, 384-dimensional multilingual embeddings, tenant-scoped source storage, transactional pgvector writes, and duplicate-ingestion protection.
- Selected `intfloat/multilingual-e5-small` under D16. The 10-case synthetic retrieval baseline scored Recall@3 10/10 across Arabic, English, and mixed-language queries; this is a curated baseline, not a native-speaker or production-quality claim.
- Tenant-filtered vector search applies `tenant_id` inside the SQL query before ranking and limiting.
- PostgreSQL verification used the isolated `tahseel_t041_test` database with pgvector 0.8.7. After stabilizing the pre-existing settings timestamp test with a deterministic clock, the full backend suite passed three consecutive runs (165 passed, 0 failed, 0 skipped per run; 10 warnings).
- The timestamp-test failure was reproduced on clean `origin/main`; only its test was changed, not T-016 application code.
- Follow-up verification added a mock `IntegrityError` race test for the document unique constraint, confirming HTTP 409, rollback, and source-file cleanup.
- Middleware and chunking coverage now includes chunked and mislabeled request bodies, exact-size requests, non-POST requests, and Arabic text with prefix/special-token budgeting.
- The backend Docker image now installs CPU-only `torch` before the Python requirements. A rebuilt image ran with `torch 2.15.0+cpu`, CUDA unavailable, and no NVIDIA/CUDA/Triton distributions installed; measured image size was 439 MiB.
- Post-follow-up verification passed **171 backend tests** against disposable PostgreSQL/pgvector and the RAG baseline scored **10/10 Recall@3**.

## Receivables calculation clarifications (26 November 2026)

- Updated D45 and the PRD with confirmed calculation rules and approved edge cases; merged in PR #85.
- Synchronized T-013 in `docs/team/backlog.csv`, regenerated `docs/team/BACKLOG.md`, and updated GitHub Issue #27.
- Opened follow-up Issue #84 for allowing `due_date == invoice_date` in the synthetic-data generator.
- Changed files: `docs/governance/Tahseel_AI_Decision_Log.md`, `docs/technical/Tahseel_AI_PRD.md`, `docs/team/backlog.csv`, `docs/team/BACKLOG.md`, `PROJECT_STATUS.md`.

## T-013 receivables engine (26 November 2026)

- Implemented the pure, database-independent engine using `Decimal`, explicit `report_date`, D43 aging buckets, and D45 validation and cutoff semantics.
- Added focused tests for balances, disputed amounts, payment association, aging, ADBT, DSO, and validation.
- Validation passed: `python -m pytest tests/test_receivables_engine.py -q` (59 passed); full backend suite (98 passed in CI, including the PostgreSQL integration tests); `ruff check backend`; and `ruff format --check backend`.
- Changed files: `backend/core/receivables.py`, `backend/tests/test_receivables_engine.py`, `PROJECT_STATUS.md`.

## T-062 executive dashboard backend API (28 November 2026)

- Added the authenticated, Owner/Finance Manager-only `GET /api/v1/dashboard/executive` endpoint with required reporting dates and tenant-scoped reads.
- The endpoint maps invoices/payments into T-013 inputs, returns D43 aging with disputed subtotals, and represents unavailable risk/forecast data explicitly.
- Rejects payment records whose customer does not match the linked invoice, avoiding silently overstated receivables.
- Focused validation passed: auth/dashboard and receivables tests (77 passed, 1 skipped); Ruff check and format checks passed for changed Python files.
- Frontend API/auth wiring and wireframe changes are not part of this backend phase. Expected Cash remains dependent on T-017; high-risk exposure remains dependent on T-014/T-015.
- Changed files: `backend/api/v1/dashboard.py`, `backend/api/v1/router.py`, `backend/api/v1/schemas.py`, `backend/tests/test_auth_and_roles.py`, `docs/technical/Tahseel_AI_PRD.md`, `PROJECT_STATUS.md`.

## T-017 forecast implementation (30 November 2026)

- Implemented the approved D46 pure forecast engine and chronological synthetic backtest.
- Added the tenant-scoped `GET /api/v1/forecast` API and integrated forecast values into the executive dashboard.
- Added the offline synthetic backtest runner using `metadata.reference_date` as the explicit availability cutoff.
- Added focused engine, backtest, authentication, authorization, tenant-isolation, and validation tests. Synthetic backtest results remain pipeline evidence only.
- Files changed: `docs/governance/Tahseel_AI_Decision_Log.md`, `docs/technical/Tahseel_AI_PRD.md`, `PROJECT_STATUS.md`.

## User guide (created 30 November; updated 3 December 2026)

- Refreshed the guide against the current dashboard and verified implementation: report-date filters, dashboard figures, profile risk scoring, forecast availability, and the implemented T-015 queue API versus its still-pending UI.
- Moved the guide from `docs/` to the repository root, corrected its relative links, and updated the README and documentation inventory. Forecast behavior follows approved D46; synthetic backtest results remain pipeline evidence.
- Files changed: `USER_GUIDE.md`, `README.md`, and `PROJECT_STATUS.md`.

## T-062 frontend authentication UI (30 November 2026)

- Added bilingual login, session loading/error/retry, and authenticated account states using the existing AuthProvider and BFF routes; profile details, role-based navigation, and logout are displayed without introducing another authentication flow.
- Added responsive form/account styling and localized role labels; login and logout failures are announced accessibly.
- Updated page tests to cover mocked BFF session restoration, retry, login/logout, profile/navigation, and language switching. `npx tsc --noEmit` passed. `npm run lint` passed with one existing unused-variable warning in `frontend/app/lib/auth.test.ts`.
- Authentication UI tests remain blocked before test startup because the environment uses Node 20.17.0, while installed jsdom 31 requires Node 22.22.2 or newer and fails loading its ESM dependency. Run those tests under a supported Node version.
- Dashboard API integration is in progress; see the following T-062 update.
- Changed files: `frontend/app/page.tsx`, `frontend/app/page.test.tsx`, `frontend/app/globals.css`, `frontend/app/i18n/dictionaries.ts`, `PROJECT_STATUS.md`.

## T-062 live executive dashboard integration (30 November 2026)

- Added the authenticated dashboard BFF route, which validates the reporting dates, forwards only those dates with the session Bearer token, rejects browser-provided tenant/role values, and clears both session cookies for an expired backend token.
- Added the bilingual dashboard page with live receivables KPIs, D43 aging, disputed subtotals shown within totals, top overdue accounts, and explicit unavailable states for Expected Cash and high-risk exposure. Financial values stay as decimal strings; DSO is `N/A` when credit sales are zero.
- Updated both English and Arabic executive-dashboard wireframes and their PNGs to show a disputed subtotal inside each aging bucket, explicitly included in the total. The screenshot placeholders avoid inventing disputed values; both language layouts and RTL were visually checked.
- GitHub dependency status was verified: T-017 (#34), T-014 (#33), and T-015 (#44) remain open with no linked closed implementation PRs. Open PR #101 is documentation-only and explicitly does not implement T-017. Expected Cash and high-risk exposure therefore remain explicitly Unavailable; no dependent calculations were added.
- Validation: `npx tsc --noEmit` and `npm run build` passed; `npm run lint` passed with one pre-existing unused-variable warning in `frontend/app/lib/auth.test.ts`. Node-compatible frontend tests passed (7 files, 37 tests); the full `npm test` run could not start six jsdom-based workers because Node 20.17.0 cannot `require()` an ESM dependency used by installed jsdom 31. Backend dashboard/auth and receivables tests passed (77 passed, 1 skipped; 3 dependency deprecation warnings).
- Issue #41 remains open and incomplete. Remaining criteria: implement Expected Cash only after T-017 is completed; implement high-risk exposure only after T-014/T-015 are completed; run the blocked UI tests under a compatible Node runtime; complete CI and reviewer/PR workflow.
- Files updated in this verification pass: `docs/diagrams/wireframes/2_executive_dashboard_en.html`, `docs/diagrams/wireframes/2_executive_dashboard_en.png`, `docs/diagrams/wireframes/2_executive_dashboard_ar.html`, `docs/diagrams/wireframes/2_executive_dashboard_ar.png`, and `PROJECT_STATUS.md`.
- Changed files: `frontend/app/bff/dashboard/executive/route.ts`, `frontend/app/bff/dashboard/executive/route.test.ts`, `frontend/app/dashboard/page.tsx`, `frontend/app/dashboard/page.test.tsx`, `frontend/app/globals.css`, `frontend/app/i18n/dictionaries.ts`, `PROJECT_STATUS.md`.

## T-062 integration reconciliation with main (30 November 2026)

- Reconciled the dashboard conflicts while retaining the existing AuthProvider and cookie-backed BFF flow. Caddy preserves the `/api` prefix for backend routes and includes main's 6 MiB policy-upload limit and 413 handling.
- Kept the localized D43 aging labels; the Arabic Over-90 label now follows main's translation fix and has a focused UI test. Both 1440 × 900 wireframe PNGs were regenerated from their HTML and visually checked for the disputed subtotal note and Arabic RTL layout.
- Fixed the post-review dashboard regressions: future-dated invoices and their payments are excluded before dashboard payment consistency checks, the DSO view displays a localized opening-balance assumption notice, and available high-risk/Expected Cash values can render through the dashboard contract.
- Validation: `npx tsc --noEmit`, `npm run build`, and `git diff --check HEAD` passed. `npm run lint` passed with the existing unused-variable warning in `frontend/app/lib/auth.test.ts`. Dashboard BFF/API route tests passed (17 tests).
- Backend suite passed (164 passed, 7 skipped, 3 warnings); PostgreSQL-dependent tests were skipped in this environment. Dashboard and authentication UI tests could not start because Node 20.17.0 is incompatible with installed jsdom 31 (`ERR_REQUIRE_ESM`). Docker/Caddy runtime validation was not available.
- Review-fix validation passed: backend auth/dashboard and receivables tests (78 passed, 1 skipped); dashboard UI tests (8 passed); TypeScript and frontend lint completed.
- Changed files: `backend/api/v1/dashboard.py`, `backend/tests/test_auth_and_roles.py`, `frontend/app/dashboard/page.tsx`, `frontend/app/dashboard/page.test.tsx`, `frontend/app/i18n/dictionaries.ts`, `PROJECT_STATUS.md`.


## Demo setup and end-to-end API verification (30 November 2026)

- Diagnosed credential mismatch: Alembic must run inside the Compose container, not on the host. All four migrations (`0001`–`0004`) applied successfully; all 19 tables confirmed in the live PostgreSQL database.
- Implemented `backend/scripts/seed_demo.py`: idempotent, non-destructive demo seed that creates the fixed demo tenant, 5 users (Owner, Finance Manager, 3 Collectors), 120 synthetic customers, and 1 500 invoices using the existing generation logic.
- Demo credentials are read exclusively from environment variables (`DEMO_OWNER_PASSWORD`, `DEMO_FINANCE_MANAGER_PASSWORD`, `DEMO_COLLECTOR_PASSWORD`); no passwords are hardcoded or committed.
- Added focused seed tests in `backend/tests/test_seed_demo.py`: record counts, safe-repeat idempotency, and tenant-relationship checks. 64 backend tests passed (including seed tests), 2 skipped.
- Confirmed the BFF origin check is correct security behaviour: the 403 "Invalid request origin" only fires for non-browser callers. Real browser requests from `http://localhost:3000` are accepted without change.
- End-to-end API verification against the live Compose database:
  - `POST /api/v1/auth/login` → HTTP 200; JWT token returned; role=OWNER, tenant confirmed.
  - `GET /api/v1/dashboard/executive` → HTTP 200; full payload returned:
    - `total_receivables`: 195,378,871.86
    - `overdue_receivables`: 135,313,720.68
    - `overdue_ratio`: 69.3%
    - `disputed_outstanding`: 61,926,070.80
    - `adbt_days`: 8.4
    - `dso`: 63.8 days
    - D43 aging buckets: Current / 1-30 / 31-60 / 61-90 / Over-90 — all with disputed subtotals
    - Top overdue accounts: 5 returned (Synthetic Distributor 074 leads at 2,814,548.60)
    - `expected_cash` and `high_risk_exposure` correctly return `unavailable`; forecast depends on T-017, and dashboard high-risk exposure still needs T-014 integration and T-015.
- Frontend test suite: **15 test files, 83 tests — all passed** (run via `npm test` inside the frontend container, Node 24.22.3 / Vitest).
- Full backend test suite: **170 passed, 8 skipped** (PYTHONPATH=backend, excluding postgres-integration-only tests).
- UI browser verification via Chrome remote debugging could not be completed in this session (quota limit on browser subagent; Chrome remote debugging was not active on the host). The API-layer verification above confirms all data flows correctly.
- Run command for demo seed: `docker compose exec backend python scripts/seed_demo.py`
- Changed files: `backend/scripts/seed_demo.py`, `backend/tests/test_seed_demo.py`, `.env.example`, `README.md`, `backend/README.md`, `deploy/README.md`, `compose.yaml`, `PROJECT_STATUS.md`.

## T-021 demo policy-document seeding (1 December 2026)

- PR #117 adds repeatable tenant-scoped seeding for 20 synthetic policy documents, document chunks and embeddings, and one confirmed synthetic strategic-account demo rule. The conflicting SD-002/SD-003 escalation samples do not seed an active threshold rule (D50).
- Repeat-run, partial-chunk backfill, and filesystem-cleanup coverage is present. The prior GitHub Actions run on `79437ac` failed `test_cleanup_failure_is_logged_without_masking_seed_error`; the corrected head `754efb3` passed both required checks. Backend CI configured `TEST_DATABASE_URL` and reported 360 passed with 19 warnings, exercising the PostgreSQL integration tests; frontend lint and tests also passed.
- Local validation: focused seed/storage/configuration tests, 44 passed and 2 skipped; full backend suite, 344 passed and 16 skipped with 2 Starlette deprecation warnings; Ruff lint and format checks passed. The PostgreSQL-dependent tests were skipped locally because `TEST_DATABASE_URL` is not configured.
- The PR description/checklist now reflects the single seeded strategic-account rule, updated D50/PROJECT_STATUS, and passing CI/PostgreSQL evidence. The PR is awaiting its required review approval.
- Changed files: `backend/core/config.py`, `backend/configuration/service.py`, `backend/services/document_storage.py`, `backend/scripts/seed_demo.py`, `backend/tests/test_configuration.py`, `backend/tests/test_document_storage.py`, `backend/tests/test_seed_demo.py`, `.env.example`, `backend/README.md`, `docs/governance/Tahseel_AI_Decision_Log.md`, `PROJECT_STATUS.md`.

## T-014 risk engine (30 November 2026)

- Added the deterministic four-factor risk engine, using tenant weights/caps, explaining every factor, and persisting recalculations to `risk_scores`. The authenticated endpoints return the latest score and recalculate for an explicit `report_date`; customer reads retain tenant and Collector-assignment scoping.
- Applied the owner-approved endpoint policy: Owner/Finance Manager can read and recalculate tenant-wide; Collectors can read assigned-customer scores only. Recalculation uses the existing role guard, and tenant-scoped data access remains in force.
- Historical and recent payment delays reuse T-013 final settlement dates, including partial, same-day, and exact-settlement boundaries. Broken-promise eligibility, the 90-day recent factor, insufficient historical data, debt independence, and exact `.5` rounding are covered by tests.
- Recorded the owner-confirmed interpretations in D48 and PRD §11. Dashboard high-risk exposure remains unavailable until its aggregation uses risk scores; no portfolio exposure formula was added.
- Validation passed: full backend suite **148 passed, 7 skipped**; `ruff check .`; `ruff format --check .`; and `git diff --check`. Seven skipped tests require PostgreSQL integration configuration; Ruff is the available configured Python lint/format tooling.
- The `RiskScore` tenant-isolation integration test in `backend/tests/test_tenant_access.py` was not executed locally because PostgreSQL and Docker are unavailable. It is not to be deleted, weakened, or treated as validated; it must run in CI or a PostgreSQL-enabled environment before merging.
- Changed files: `backend/core/risk.py`, `backend/services/risk.py`, `backend/api/v1/risk.py`, `backend/api/v1/schemas.py`, `backend/api/v1/router.py`, `backend/core/receivables.py`, `backend/api/v1/dashboard.py`, `backend/tests/test_risk_engine.py`, `backend/tests/test_risk_api.py`, `backend/tests/test_receivables_engine.py`, `backend/tests/test_auth_and_roles.py`, `backend/tests/test_tenant_access.py`, `backend/README.md`, `docs/technical/Tahseel_AI_PRD.md`, `docs/governance/Tahseel_AI_Decision_Log.md`, `PROJECT_STATUS.md`.

## Open items

| Item | Detail |
|---|---|
| T-050 tasks & audit-log read endpoint | Open PR `#136` (queued after `feat/platform-overhaul` and PR `#135`). Wires `require_approved_recommendation` into task execution (D59) and activates live rows on `/audit` (currently `pending_backend`) |
| T-080 public deployment | Compose/Caddy HTTPS routing and backup/restore documentation are prepared; public certificate and URL verification still require a configured domain, DNS, and VPS |
| Project Documentation Guidelines | We do not have a copy. We work from an assumed structure (`LMS_Requirements.md`, section 3). Ask the instructor for it if possible |
| OpenRouter models | Configurable per task via `.env` (`OPENROUTER_MODEL*`); final defense model choice pending T-070/T-071 evaluation runs (D12) |
| Strong independent reviewer | T-051 is implemented on `feat/platform-overhaul` (D64) and requires independent review during PR review |
| T-092 milestone mismatch | GitHub places the presentation slides in P1, while the phase plan lists slides under P4. Confirm the intended phase before treating the issue due date as final. |
| Business claims marked "To verify" | The VAT threshold, the Odoo job posting, and the cheque sources |
| Pitch placeholders | Replace the bracketed items in `Final_Pitch` with real demo and evaluation numbers from T-070/T-071 |
| Size labels in the backlog | S, M, and L are relative complexity, not time. Adjust them only if a task turns out to be mislabeled |

## Known gaps in the material

- **Remaining pre-defense engineering items:** `feat/platform-overhaul` completes the full Core + Should platform slice (including high-risk exposure, live dashboard charts, unified Customer Copilot, multi-turn conversations, T-051 guardrails, and all D47 UI screens) and awaits PR merge; T-072 safety tests (PR `#135`), T-050 tasks and append-only audit-log reads (PR `#136`), and T-070 evaluation harness (PR `#130`) are open PRs queued for reconciliation.
- No full evaluation/ablation results (T-070/T-071), final slides (T-092), or demo video (T-093) yet
- The core business hypothesis (that a meaningful share of lateness comes from late follow-up, A8) is untested
- Whether global collection tools offer policy citations or factor-level explanations is not verified
- The documentation structure for the LMS is an assumption
- The 15 December plan has no buffer. If a gate slips, cut Should or Delivery in the agreed order and keep the Core intact

## Constraints to remember

- No access to real distributors. Data is synthetic and we never claim real customers or pilots.
- The project will continue after the capstone as a product and a service, and the business side is graded too.
- The cut order if time runs short is in the Decision Log, section E.

## Files changed in the last session (4 November 2026)

- Added repository legal and security infrastructure: `LICENSE` (sole proprietary academic evaluation license) and `.github/SECURITY.md` (enterprise vulnerability disclosure SLA and contact).
- Audited and updated `docs/governance/Tahseel_AI_Consistency_Ledger.md`: closed findings #2, #42, #52, and #98 as Done (81 total Done, 2 Deferred, 2 Open).
- Synchronized reading orders, companion file trees, and project phases across `README.md`, `CLAUDE.md`, `docs/governance/Tahseel_AI_Decision_Log.md`, and `PROJECT_STATUS.md`.

## Review round 2 applied (4 November 2026, same day)

A second full review (Decision-Log-as-baseline) found 21 actionable defects; all approved fixes were applied:

- **D26 amended:** the official repository name is `Tahseel-Copilot` (the submitted LMS link is immutable); all references aligned (`LMS_Requirements.md`, `README.md`, this file, `docs/team/HOW_TO_WORK_ON_A_TASK.md`).
- **D39 added (Ali):** `Final_Pitch.md` is officially a demo-voice presentation script — the story of the completed product on stage, drafted before the build as the destination to build toward. Safety rails: framing note in the header, bracketed results only, plan-voice lines convert to past tense when the work exists, and D27 still applies outside the demo narrative.
- **`Final_Pitch.md`:** removed past-tense build/test claims (D27), rebuilt the demo script as the canonical 12 steps (including recording the call outcome), added the adaptability / bilingual UI / engineering-practice Q&A rows, aligned the competitor answer with the Business Strength positioning, added a Status header line, applied hedge wording throughout.
- **`LICENSE`** corrected to Digital Egypt Pioneers Initiative (DEPI); **`SECURITY.md`** aligned with D15 roles, the D36 action vocabulary, and D27 wording.
- **ERD** (`erd.dot`, `erd.svg`, re-rendered `erd.png`) now shows the `embedding` column on `customer_notes` and `document_chunks` (D16).
- **`backlog.csv`:** the rule-based draft check moved from Core T-048 to Should T-051 per the cut order; `BACKLOG.md` regenerated.
- **`tools/team_tools.py`:** duplicate-ID detection, clean dependency-error output, graceful missing/empty `skills.csv`, "AI" heading fix, no hardcoded paths — verified by running all subcommands and failure cases.
- **`.gitignore`:** `.env` (per CLAUDE rule 8), Python, and Node exclusions added before code starts. **PR template:** reviewer-approval line added (D37).
- Full round-2 record: `docs/governance/Tahseel_AI_Consistency_Ledger.md`, section "Review round 2" (R1 to R17, all Done).

## Follow-ups and bookkeeping (5 November 2026)

These came from a second AI critique (run against a stale `main`) and were re-verified against the current repository before applying — anything already fixed was left alone, and nothing in the governance history was rewritten:

- **D37 amended (approved by Ali):** branch names follow `type/T-id-short-description` (`feat/T-014-risk-engine`, `docs/T-094-competitor-scan`, …) — recorded in the Decision Log, with the same wording adopted in `CONTRIBUTING.md` and `docs/team/HOW_TO_WORK_ON_A_TASK.md`.
- **LMS PDF build tool adopted:** `tools/build_docs_pdf.py` — builds one PDF from `docs/lms/parts/`, overwrites the root `Tahseel_Project_Documentation_v1.pdf` in place (the LMS link is immutable), and needs `pip install markdown` plus weasyprint or a browser (a trial build was verified end to end).
- **`tools/README.md`** documents the PDF build tool's modes and limitations (`--check`, trial `--output`, backup in `_private/pdf_backups/`, landscape pages for wireframes and wide diagrams).
- **Backlog made real:** T-001 rewritten after the repository was created (protection itself, collaborators, and board columns rather than creation), and T-091 now points to the build tool instead of a "script in the repository history". `BACKLOG.md` regenerated; the reachability check passed then ("50 tasks … OK").
- **Clone URL placeholder `<organization-or-owner>`** replaced with the real owner `alialsharqawi` in `docs/team/HOW_TO_WORK_ON_A_TASK.md`.
- Historical runs of the old code name stay in the Decision Log amendment and Consistency Ledger on purpose; no blind global replaces were applied.

## T-090 written and T-091 executed (5 November 2026, same day)

- **T-090 (Part 01, Project Planning and Management):** written as `docs/lms/parts/01_Project_Planning_and_Management.md` (PR #10, merged `21fe732f`): idea and goals, tiered scope with the cut order as the schedule-protection rule, skills-based team structure, a 6-phase plan mapping the backlog's dependency waves (superseded on 21 November 2026 by the 15 December plan, D40), a risk register with evidence labels, and success metrics split between capstone targets and post-capstone plans.
- **T-091 (documentation PDF):** rebuilt `Tahseel_Project_Documentation_v1.pdf` in the repository root from all six parts with `python tools/build_docs_pdf.py` (the previous PDF backed up under `_private/pdf_backups/`). The LMS link keeps pointing at the same root file.
- **Governance note:** the Team Leader delegated merges for these two PRs in the working session; the authorization is recorded as a comment on each PR, and both merges used merge commits (no squash, D37).

## Deadline reset and full-participation assignments (21 November 2026)

- **Hard deadline:** the final defense is **Tuesday, 15 December 2026**. The plan is resequenced backwards from that date in four short phases, each ending with a demoable gate (D40).
- **Weekly-hours model removed:** `hours_per_week`, the 15-hour assumption, capacity caps, and person-day estimates are gone from `skills.csv`, the tool, and every document. Size labels remain as relative complexity only (S=1, M=2, L=3).
- **Full participation:** D41 (amending D37) makes every member take a meaningful share of the plan and work across waves. Skill levels decide fit, not participation. Reviews are spread where skill fit permits; D42 records Ali's accepted higher review share. A task whose only strong member is also the natural assignee remains flagged unless it can be paired.
- **Review-load exception (D42):** Ali accepted a higher review share as team leader. T-060, T-062, and T-073 are paired with members who have basic skills, and Ali reviews them. T-051 remains assigned to Ali and flagged for a strong independent reviewer if built.
- **Tool refactor:** `tools/team_tools.py` now balances task count and complexity, rewards wave coverage and learning, pairs sole-expert tasks, enforces a soft cap, and skips issues that already exist.
- **Assignments generated and reviewed:** `docs/team/assignments.csv` and `docs/team/ASSIGNMENT_SUGGESTION.md`. Every member has tasks in at least four waves. After the D42 pairings, the permanent T-091 reassignment, and the three team-support tasks, task shares are Ali 17.4%, Fatma 28.1%, Mariam 28.9%, Zainab 13.2%, and Alaa 12.4%; Ali reviews 34 of 53 tasks.
- **T-001 closed:** branch protection on `main` verified (`true`), all five collaborators present, board and labels loaded.
- **Issues created and synced:** 45 new issues (#16 to #60). The five that already existed (#5 to #9) were skipped during creation; the three that were open at the time (#6/T-022, #8/T-092, and #9/T-094) have since been assigned and their owner/reviewer details synced to the current plan. Five issues are now closed: #5/T-001, #7/T-090, #9/T-094, #17/T-091, and #61/T-095. T-002 is issue #16.
- **D42 pairings applied on GitHub:** #20/T-060 is assigned to Fatma and reviewed by Ali; #41/T-062 and #59/T-073 are assigned to Mariam and reviewed by Ali. T-051/#53 remains a Should task and needs a strong independent reviewer if it is built.
- **GitHub tracking sync (22 November 2026):** created the four D40 phase milestones; the original 48 open issues were assigned by wave (P1: 12, P2: 19, P3: 15, P4: 2). Added #61/T-095, #62/T-097, and #63/T-096 to P1 and the project board. At that time, the 51 open issues had milestone counts P1: 15, P2: 19, P3: 15, P4: 2; #17/T-091 was In progress, #61/T-095 was In review, and the other 49 were in Backlog. #5/T-001 and #7/T-090 were Done. The board contained 56 items, including the three related pull requests. No individual issue deadlines were added. Since then, #9/T-094, #17/T-091, and #61/T-095 have closed; the current counts are in the phase line above.
- **Files changed:** `docs/team/skills.csv`, `docs/team/backlog.csv`, `docs/team/BACKLOG.md`, `docs/team/assignments.csv`, `docs/team/ASSIGNMENT_SUGGESTION.md`, `docs/team/SKILLS_MATRIX.md`, `docs/team/TASK_ASSIGNMENT.md`, `docs/team/ONBOARDING.md`, `docs/team/README.md`, `docs/team/team-brief-whatsapp.html`, `docs/team/ai-coding-agents-guide.html`, `docs/governance/Tahseel_AI_Decision_Log.md`, `docs/governance/Tahseel_AI_Consistency_Ledger.md`, `docs/lms/parts/01_Project_Planning_and_Management.md`, `docs/technical/Tahseel_AI_PRD.md`, `tools/team_tools.py`, `tools/test_team_tools.py`, `tools/README.md`, `tools/examples/skills.example.csv`, `PROJECT_STATUS.md`, `README.md`, `LMS_Requirements.md`, `TEAM.md`.

## LMS documentation refresh (22 November 2026)

- Part 01 now presents four dependency-ordered phases with demoable gates instead of calendar ranges or person-day estimates.
- Its team section explains relative-complexity ownership, Ali's planning and review contributions, and his current assigned tasks; the assignment record now reflects Ali's permanent ownership of T-091.
- Part 02 no longer displays research-access timestamps. Publication years and source citations remain intact.
- `Tahseel_Project_Documentation_v1.pdf` was rebuilt from all six parts; its cover omits the generated date and now fits on one page, with the contents starting on page two.
- The PDF cover now includes all five documented team display names, identifies Ali as Team Leader, and uses a forest-green and gold palette. Mariam and Alaa remain display names until their full names are confirmed in `TEAM.md`.

## Team coding-agent guide refreshed (22 November 2026)

- `docs/team/ai-coding-agents-guide.html` now compares Copilot Free, Codex Free, Google Antigravity, Gemini API, OpenCode, OpenRouter free models, Cline, and local Ollama.
- It distinguishes monthly, weekly, model-specific daily, and local usage instead of presenting every product as a daily free quota; official quota links are included.
- Added a safe fallback handoff: save state, stop the current agent, and never let multiple agents edit the same branch at once.
- Roo Code was not recommended because its public GitHub repository is archived.

## Team brief refreshed (22 November 2026)

- The standalone WhatsApp brief reflects the current owners for T-091 and T-095 through T-097, the updated 53-task distribution, and the verified wave dependencies.

## GitHub upload preparation (22 November 2026)

- Fixed `tools/team_tools.py` so generated issue bodies close the secondary-skills parenthesis; corrected the existing bodies on #17 and #61–#63.
- Added a focused regression test and documented its command in `tools/README.md`.
- Live GitHub verification (22 November 2026): all 53 task issues were tracked; the 51 open issues at that time matched the local owner/reviewer assignments and phase milestones by dependency wave (P1–P4: 15, 19, 15, and 2); the board had 56 items, #17 was In progress, #61 and PR #64 were In review, the other 49 open tasks were in Backlog, and closed #5 and #7 were Done.
- Validation passed: `python -m unittest tools.test_team_tools` (1 test), `python tools/team_tools.py check` (53 tasks, 5 members), `python tools/build_docs_pdf.py --check` (6 parts, 0 image warnings), and `git -c core.whitespace=cr-at-eol diff --check`. An isolated suggestion smoke test generated 53 unique tasks with distinct reviewers without changing the approved records. The refreshed PDF was rebuilt to 61 pages and visually reviewed page by page.
- Commit `85af153` was authored under Ali's account and pushed on `docs/T-095-team-assignment-records`; PR #64 was open, requested Fatma's review, and was on the board In review. No checks are reported for the PR, and no workflow files are configured on `main`. The rebuilt T-091 PDF, builder, and source-part changes remain unstaged to keep PRs separate; T-091 should follow T-095 because its planning part references the new assignment register. Other task groups remain unstaged/untracked; the board screenshot is kept out of PR scope unless intentionally selected.

## T-010 database models and migrations (24 November 2026)

- Added SQLAlchemy 2.x models and an initial Alembic migration for all 19 documented tables, with PostgreSQL JSONB and unbounded pgvector columns.
- Documented nullability/default assumptions in `docs/lms/parts/05_Database_Design.md`; no ANN vector index or cascading foreign-key deletion was introduced.
- Added offline migration coverage and a PostgreSQL upgrade/downgrade integration test. CI runs the integration test against the project's pinned pgvector/PostgreSQL image.

## P1 merge sync (24 November 2026)

- PR #72 merged T-003: FastAPI health endpoint, bilingual frontend, PostgreSQL/pgvector Compose database, Dockerfiles, and backend/frontend setup. Issue #18 closed.
- PR #73 merged T-022: 20 synthetic bilingual policy documents, conflict and missing-policy fixtures, and corpus validation tests. Issue #6 closed.
- PR #74 merged T-004: backend and frontend lint/test jobs in the pull-request CI workflow. Issue #19 closed.
- Live issue state is now 42 open and 11 closed across the 53 task issues. Open milestone counts are P1: 6, P2: 19, P3: 15, P4: 2.
- Remaining P1 work should follow issue dependencies: validate T-012 against PostgreSQL in CI, then continue with synthetic receivables data and the overdue/risk engine.
- TEAM.md now records 21 merged pull requests and current contribution evidence across all five members.
- SECURITY.md now distinguishes required security controls from controls that are not yet implemented or verified, including RBAC and tenant isolation.

## T-064 customer profile implementation (2 December 2026)

- Added the customer directory and profile within the existing T-100 shell. The UI uses the tenant/assignment-scoped customer and risk APIs, and T-045 notes, call-result, and promise-history endpoints through authenticated, no-store BFF routes.
- Added human-submitted note and call-result forms with CSRF protection, validation, pending/success/error feedback, and visible author/source/timestamp data. Promise statuses are displayed as returned by the backend; the frontend does not recalculate them.
- At the initial profile implementation, invoice/payment records and customer receivables totals were unavailable. The later completion pass adds scoped invoice/payment reads and T-013 report-date totals; purchases, dispute details, and customer-linked policies remain unavailable. Promise creation remains gated pending provenance clarification, and the AI recommendation panel remains outside this task's scope.
- D54 records the T-064 boundaries and is amended by D55 for read-only invoice/payment access; D51 remains the T-043 orchestrator decision. Customer status, tier, and preferred-channel values use the backend enums and have English/Arabic labels. CSRF rejections are distinguished from customer-access permission failures in the BFF response and form feedback.
- At initial profile implementation, FR-14/AC-009 promise source provenance was unresolved: `invoice_id` identified the associated invoice but not how it was captured. D56 now defines the channel semantics and the migration preserves legacy rows as null.
- Validation: `npm test -- --maxWorkers=1` passed (**20 files, 145 tests**) under Node 24.15.0; `npm run lint`, `npx tsc --noEmit`, `npm run build`, and `git diff --check` passed. A default parallel `npm test` run hit a timing race in the unchanged `frontend/app/dashboard/page.test.tsx` pending-response test (`resolveDashboard` was not assigned when called); the full serial suite passes, and that unrelated test was not changed.
- Files changed:
  - `frontend/app/bff/customers/proxy.ts`
  - `frontend/app/bff/customers/route.ts`
  - `frontend/app/bff/customers/[customerId]/route.ts`
  - `frontend/app/bff/customers/[customerId]/[resource]/route.ts`
  - `frontend/app/bff/customers/[customerId]/[resource]/route.test.ts`
  - `frontend/app/customers/customer-data.ts`
  - `frontend/app/customers/customer-data.test.ts`
  - `frontend/app/customers/customer-api.ts`
  - `frontend/app/customers/customer-page-frame.tsx`
  - `frontend/app/customers/page.tsx`
  - `frontend/app/customers/customer-page.test.tsx`
  - `frontend/app/customers/[customerId]/page.tsx`
  - `frontend/app/globals.css`
  - `frontend/app/globals.css.test.ts`
  - `frontend/app/i18n/dictionaries.ts`
  - `frontend/app/i18n/formatters.ts`
  - `frontend/app/i18n/formatters.test.ts`
  - `docs/governance/Tahseel_AI_Decision_Log.md`
  - `TEAM.md`
  - `PROJECT_STATUS.md`

## T-064 pre-flight synchronization (2 December 2026; local feature branch)

- Reconciled `origin/main` into `feat/T-064-customer-profile` locally, resolving the Decision Log and customer BFF/directory conflicts without discarding either branch's work. The T-064 customer directory remains at `/customers`; the existing T-046 cited-memory question workflow is retained at `/customers/recall` and linked from the directory.
- Restored T-046's reviewed `memory_retrieval.py`, `memory_tool.py`, `/recall`, and `/agent/ask` contracts from `main`. Customer-memory note creation accepts an embedding service and writes note embeddings.
- D54/D55 record the T-064 scope and approved read-only financial access; D56 resolves promise provenance and adds the nullable source column without a legacy backfill. `invoice_id` remains linkage, not provenance. Priority card is available via T-015 (PR #123, merged 2 December 2026); the UI does not calculate it.
- PR #120 remains a draft and partial implementation. The main-to-feature merge is resolved in the local worktree but remains uncommitted; no push or merge to `main` was performed. Review and maintainer clarification are still required.
- Backend baseline on Python 3.11.15: `ruff check .` and `ruff format --check .` passed; `pytest tests -q` reported **462 passed, 23 skipped, 2 warnings**. All 23 skips explicitly require `TEST_DATABASE_URL` for PostgreSQL integration. The focused T-064/T-046/auth/tenant suites reported **71 passed, 15 skipped, 2 warnings**.
- Frontend baseline on Node 24.22.3: serial tests reported **24 files, 160 tests passed**; ESLint, TypeScript, and production build passed. `git diff --check` passed.
- Files changed in the local reconciliation: `CONTRIBUTING.md`, `README.md`, `PROJECT_STATUS.md`, `backend/api/v1/customer_memory.py`, `backend/api/v1/schemas.py`, `backend/db/tenant_access.py`, `backend/services/agent_orchestrator.py`, `backend/services/customer_memory.py`, `backend/services/memory_retrieval.py`, `backend/services/memory_tool.py`, `backend/tests/test_agent_orchestrator.py`, `backend/tests/test_auth_and_roles.py`, `backend/tests/test_customer_memory.py`, `backend/tests/test_customer_memory_postgres.py`, `backend/tests/test_memory_retrieval.py`, `backend/tests/test_memory_tool.py`, `backend/tests/test_tenant_access.py`, `docs/governance/Tahseel_AI_Decision_Log.md`, `docs/technical/Customer_Memory_Recall.md`, `docs/technical/Tahseel_AI_PRD.md`, `evals/memory/README.md`, `evals/memory/evaluate_memory_retrieval.py`, `evals/memory/recall_quality_cases.json`, `frontend/app/bff/customers/route.ts`, `frontend/app/bff/customers/route.test.ts`, `frontend/app/bff/customers/[customerId]/agent/ask/route.ts`, `frontend/app/bff/customers/[customerId]/agent/ask/route.test.ts`, `frontend/app/customers/page.tsx`, `frontend/app/customers/page.test.tsx`, `frontend/app/customers/recall/page.tsx`, `frontend/app/customers/recall/page.test.tsx`, `frontend/app/globals.css`, and `frontend/app/i18n/dictionaries.ts`.
