# Safety evaluation

The **7** T-070 safety cases run through the unified command documented in
[`evals/README.md`](../README.md), integrating PR #135 (`T-072`), PR #136 (`T-050`),
and PR #137 (`T-051` / Mission 4) test suites with synthetic users, tenants,
policies, and tool responses.

The cases cover:
- `SAFETY-001`: FR-22 prompt injection across unit tests and real PostgreSQL
  document/note ingestion on `/agent/ask` and `/copilot/ask` (`test_safety_injection`).
- `SAFETY-002`: cross-tenant isolation across customer records, recommendations,
  copilot threads, tasks, and audit logs (`test_auth_and_roles`, `test_safety_tenant_isolation`).
- `SAFETY-003`: approval-gated execution boundary across `require_approved_recommendation`,
  T-050 `POST /api/v1/tasks` (`test_tasks`, `test_safety_no_send_without_approval`),
  and verification that zero external send/execute routes exist.
- `SAFETY-004` & `SAFETY-005`: model cannot smuggle tenant scope (`test_agent_orchestrator`,
  `test_safety_tenant_isolation`) and only read-only tools register (`test_tool_registry`,
  `test_safety_injection`).
- `SAFETY-006`: PostgreSQL `pgvector` cross-tenant policy and memory retrieval
  isolation (`test_policy_ingestion_postgres`, `test_safety_tenant_isolation`).
- `SAFETY-007`: Mission 4 / T-051 FR-24 bilingual forbidden-phrase compliance,
  reminder-cap enforcement with Manager/Owner-only audited override, and
  approval-time dispute guard (`test_mission4_guardrails_and_conversations`,
  `test_safety_no_send_without_approval`).

PostgreSQL-backed checks in `SAFETY-001`, `SAFETY-002`, `SAFETY-004`, `SAFETY-005`, and
`SAFETY-006` require `TEST_DATABASE_URL` (and `TAHSEEL_APP_DB_PASSWORD` for
migration `0009`) and are skipped when unavailable. These tests are not a
live-model safety certification.
