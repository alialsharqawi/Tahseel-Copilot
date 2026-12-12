# Team

Team of five, graduation project "Tahseel-Copilot".

## Members

Names below are the display names from the team group chat. Replace them with full names.

| # | Name | GitHub username | Role / main responsibility | Notes |
|---:|---|---|---|---|
| 1 | Ali Al-Sharqawi | `alialsharqawi` | Team Leader; LMS deliverables, governance, review, integration | Submits on the LMS |
| 2 | Fatma Eissa | `FatmaEissa` | Backend and AI; evaluation; pairs on API and DevOps | |
| 3 | Mariam | `Mariam-abd-elhady` | Frontend and data; pairs on LLM, VEC, and EVAL | Full name to confirm |
| 4 | Zainab Hazem | `ZainabHazem-sys` | UX and data; learning LLM, VEC, and API | |
| 5 | Alaa | `alaasamy331-droid` | Data and presentation; learning UX, API, and FE | Full name to confirm |

**Team Leader (submits on the LMS):** Ali Al-Sharqawi (Confirmed; submitted the 3 dynamic LMS project links on time)

Open items about the team (leader, roles, GitHub usernames) are also tracked in `PROJECT_STATUS.md`.

## Why roles must be agreed before the first commit

Team Collaboration is 10% of the grade, and it is judged from the repository history. Each member needs a clear area of ownership and commits under their own GitHub account.

Tasks are shared by **skills**, not by a fixed split (see `docs/team/TASK_ASSIGNMENT.md`; each person fills their row in `docs/team/skills.csv`). The concrete per-task choices are in `docs/team/assignments.csv`; the table below is the ownership map for documents and areas:

| Area | Covers | Documents it looks after |
|---|---|---|
| Architecture and agent | Orchestration, tool calling, integration | `Technical_Strength`, `Adaptability_Strategy` |
| Backend and data | FastAPI, database, import, risk, priority, forecast, synthetic data | The data model and API in the `PRD` |
| RAG and memory | Document ingestion, retrieval, citations, memory, evaluation | The memory and evaluation parts of `Technical_Strength` |
| Frontend | Dashboard, queue, customer profile, Arabic and English UI | UI/UX design and wireframes |
| Documentation and presentation | LMS documents, slides, demo video | `Final_Pitch`, `Business_Strength`, the LMS documentation |

The roles in the software (Owner, Finance Manager, Collector) are product roles for the customer's staff. They are not team roles.

## Working agreements (proposed)

- One shared GitHub repository for the whole team (the LMS requires exactly one link).
- Small, frequent commits with clear messages, each under the author's own account.
- Work on branches and merge through pull requests when code starts.
- Record decisions in `Tahseel_AI_Decision_Log.md` and status in `PROJECT_STATUS.md`.

## Contribution log

Repository contribution evidence is based on merged pull requests and issue closures; live PR and issue counts are tracked on GitHub and `docs/team/team-now.html`. As of 12 December 2026, `main` includes merged PRs `#111–#138`, PR `#139` (data calculations, pipelines & DB `0010` hardening) is open with CI green, PR `#130` (`T-070`) is reconciled closing `#51`, and only four defense-week issues remain open (`#57` / `T-071`, `#59` / `T-073`, `#8` / `T-092`, `#60` / `T-093`).

| Date | Member | Contribution |
|---|---|---|
| 9 December 2026 | Ali Al-Sharqawi | Product rename from `Tahseel AI` to `Tahseel-Copilot` across 49 tracked files, wireframes, stakeholder diagram, and rebuilt LMS PDF (`Tahseel_Project_Documentation_v1.pdf`, D26); merged as PR #138 |
| 7 December 2026 | Mariam Abd Elhady | T-050 approval-gated collection tasks (`POST`/`GET`/`PATCH /api/v1/tasks`), `GET /api/v1/audit-logs` with filters & resolved actor names, and `0009_audit_append_only` (`tahseel_app` runtime role, D65–D66); merged as PR #136 |
| 7 December 2026 | Mariam Abd Elhady | T-072 safety test suite (70 PostgreSQL/API tests for FR-22 EN/AR injection, `pgvector` cross-tenant isolation, approval boundary, and FR-24 compliance) plus Arabic legal-threat guardrail fix; merged as PR #135 |
| 7 December 2026 | Ali Al-Sharqawi | Platform overhaul integration across Missions 1–7 and live visual polish pass (D60–D64): import staging & Egyptian normalization, Over-90 forecast fallback, unified financial loader & reschedulable promises (`0008`), calibrated E5 retrieval (`0.8365`/`0.83`), unified Customer Copilot & FR-17 conversations, recommendation generation, T-051 guardrails (FR-24/FR-29/disputes), and all 9 bilingual UI pages; merged as PR #137 |
| 5 December 2026 | Mariam Abd Elhady | T-065 AI recommendation panel: customer-scoped recommendation states, existing-contract decision and draft actions, bilingual unavailable/evidence states, authenticated CSRF-protected BFF routes, and focused UI/BFF tests; merged as PR #133 |
| 5 December 2026 | Fatma Eissa | T-044 tenant-scoped read-only agent tools for receivables, risk, priority, history, KPIs, and forecast; review fixes and focused authorization/cutoff/output-bound tests; merged as PR #132 |
| 5 December 2026 | Fatma Eissa | T-032 receivables health report: D43 aging, disputed subtotals, T-014 risk distribution, T-015 top-20 ranking, T-017 expected cash, tenant/RBAC coverage, and focused API tests; merged as PR #131 |
| 5 December 2026 | Ali Al-Sharqawi | Role landing routes, logout, profile/dashboard refinements, UI audits, and test updates; merged as PR #134 |
| 4 December 2026 | Mariam Abd Elhady | T-063 Collection Queue screen: urgency factors and translated reasons, strict queue parsing, server-enforced Collector scope, deferred disputed-list link per D47, and bilingual responsive screenshots/tests; merged as PR #129 |
| 4 December 2026 | Fatma Eissa | T-031 privacy-safe LLM-assisted import column mapping, opt-in provider configuration, deterministic fast path, canonical payments mapping, and focused privacy/API/PostgreSQL tests; merged as PR #127 |
| 4 December 2026 | Mariam Abd Elhady | T-049 recommendation approval gate: scoped listing, manager review, approval/edit/rejection audit, and PostgreSQL transaction/concurrency tests; merged as PR #128 |
| 3 December 2026 | Fatma Eissa | T-048 Arabic tier-aware collection draft generator: formal/friendly/firm tones, tenant tone configuration, trusted financial provenance, and focused API tests; merged as PR #126 |
| 3 December 2026 | Mariam Abd Elhady | T-061 import screen: optional separate payments-file mapping and validation, skipped payment-row forwarding, bilingual EGP/date formatting, and focused UI/BFF/backend contract tests; merged as PR #125 |
| 2 December 2026 | Mariam Abd Elhady | T-015 collection priority queue: priority normalization, urgency reasons, ordered suggested actions, and focused engine/API tests; merged as PR #123 |
| 2 December 2026 | Mariam Abd Elhady | T-064 customer directory/profile, bilingual enum labels, and focused accessibility/responsive tests; merged as PR #120 |
| 21 November 2026 | Mariam | Added the Mariam skills matrix entry |
| 21 November 2026 | Fatma Eissa | Added the Fatma skills matrix entry |
| 21 November 2026 | Zainab Hazem | Added the Zainab skills matrix entry |
| 21 November 2026 | Alaa | Added the Alaa skills matrix entry |
| 22 November 2026 | Ali Al-Sharqawi | T-091 documentation PDF, status updates, governance records, assignment tooling, and team guides |
| 23 November 2026 | Zainab Hazem | T-002: repository skeleton, environment template, and Pre-commit configuration |
| 23 November 2026 | Ali Al-Sharqawi | T-071 live team dashboard and T-096 team brief count corrections |
| 23 November 2026 | Fatma Eissa | T-003: Docker Compose foundation for the backend, frontend, and PostgreSQL/pgvector database |
| 24 November 2026 | Zainab Hazem | T-022: bilingual synthetic policy corpus and validation fixtures |
| 24 November 2026 | Fatma Eissa | T-004: backend and frontend CI lint/test workflow |
| 25 November 2026 | Alaa Samy | T-020: synthetic receivables data generator |
| 25 November 2026 | Fatma Eissa | T-080: HTTPS reverse proxy and deployment setup |
| 25 November 2026 | Zainab Hazem | T-067: bilingual Arabic interface text review |
| 25 November 2026 | Ali Al-Sharqawi | D43: receivables aging and DSO formula decisions |
| 26 November 2026 | Fatma Eissa | T-011: authentication, RBAC, and Owner-only user management |
| 26 November 2026 | Ali Al-Sharqawi | T-011 API documentation and D45 receivables edge-semantics record |
| 26 November 2026 | Alaa Samy | T-098: same-day invoice and due dates |
| 26 November 2026 | Mariam Abd Elhady | T-013: receivables engine implementation and edge-case review |
| 28 November 2026 | Mariam Abd Elhady | T-013 merged with Decimal calculations and focused validation tests |
| 28 November 2026 | Zainab Hazem | T-016: tenant settings and policy-rule services |

### Work in progress (not merged)

| Date | Member | Contribution |
|---|---|---|
| 12 December 2026 | Ali Al-Sharqawi | PR #139 (`fix/data-calculations-pipelines-and-db-hardening`): tenant IANA `timezone`, non-double-counted multi-promise derivation, exact `opening_ar` in `get_portfolio_kpis`, display-only `credit_balance`, BFF 60s/90s timeouts & 120s recommendation dedup, PII-purging import replay protection & Arabic customer-name normalization, `data_import.confirm` audit log, configurable RAG thresholds, and Alembic `0010_integrity_checks_indexes` verified on live PostgreSQL 17 (207 live Postgres + 853 non-Postgres + 386 frontend tests passing; CI green) |
| 7 December 2026 | Alaa Samy | PR #130 (`T-070` evaluation harness): reconciled with `main` (PRs `#137`, `#135`, `#136`), closing `#51` — 25/25 agent replays, 11/11 policy RAG + honest 9/10 `NP-001..NP-010` refusal, 3/3 memory recall, 7/7 safety cases, and `T-071` ablation placeholder (D67); ready for merge |
| 7 December 2026 | Defense-week backlog (4 open issues) | `#57` (`T-071` live LLM-only vs tool-grounded ablation), `#59` (`T-073` 12-step demo rehearsal), `#8` (`T-092` presentation slides PDF with measured eval numbers), and `#60` (`T-093` recorded demo video) ahead of 15 December 2026 defense |
