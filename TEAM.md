# Team

Team of five, graduation project "Tahseel AI".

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

Repository contribution evidence is based on merged pull requests and issue closures; live PR and issue counts are tracked on GitHub and `docs/team/team-now.html`. As of 7 December 2026, `origin/main` has merged through PR #134 (covering the full P1 foundation and core vertical-slice services/UI), `feat/platform-overhaul` is ready for PR, and three team PRs (`#135`, `#136`, `#130`) are open for reconciliation.

| Date | Member | Contribution |
|---|---|---|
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
| 7 December 2026 | Ali Al-Sharqawi | `feat/platform-overhaul`: Missions 1–7 integration (D60–D64), T-051 guardrails, T-066 policies/settings UI, T-099 Owner user management, FR-17 multi-turn conversations, unified Customer Copilot, recommendation generation, visual SaaS overhaul, and live Docker/Brave verification — ready for PR |
| Open PRs #136, #135 | Mariam Abd Elhady | PR #136 (`T-050` tasks & append-only audit log) and PR #135 (`T-072` safety tests) — open, queued for reconciliation after `feat/platform-overhaul` |
| Open PR #130 | Alaa Samy | PR #130 (`T-070` evaluation harness) — open, queued for reconciliation after PR #136 |
