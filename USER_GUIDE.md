# Tahseel-Copilot — User Guide

**Status (12 December 2026):** This guide describes the current prototype (`Tahseel-Copilot`, PRs `#111–#139`, with PR `#130` reconciled), not every planned roadmap feature. The modernized Sign In screen (`/`), Executive Dashboard (`/dashboard` with date filters, tested receivables calculations, live High-Risk Exposure, Risk Distribution, SVG Aging chart, independent 7-day/30-day Expected Cash ranges, and the Receivables Health Report), Collection Queue (`/queue`), Customer Directory and Profile (`/customers`, `/customers/[customerId]`, `/customers/recall` including unified Customer Copilot with multi-turn conversations, AI recommendation generation and approval/edit/reject panel, Arabic message drafts, live explainable risk, and dispute toggling), Disputed Invoices (`/disputed-invoices`), 4-step CSV/Excel Import (`/import`), Policies & Rules (`/policies`), Settings & Owner user management (`/settings`), and the live Audit Log (`/audit`, connected to `GET /api/v1/audit-logs` with filters and resolved actor names) are implemented, alongside API-backed Collection Tasks (`GET`/`POST`/`PATCH /api/v1/tasks` gated by approved recommendations). Prototype boundaries remain: all demo data is synthetic, every consequential action requires human approval enforced at the API, and nothing is sent automatically to external channels.

This guide explains the dashboard figures, how to interpret unavailable values, and which prototype limits still apply. Financial figures come from tested backend code; the AI does not calculate them.

For authoritative rules, see [Decision Log D43–D46](./docs/governance/Tahseel_AI_Decision_Log.md), [D57–D67](./docs/governance/Tahseel_AI_Decision_Log.md), and the [PRD](./docs/technical/Tahseel_AI_PRD.md). Forecast amounts are estimates, never guaranteed cash.

## 1. Who can use the dashboard

The executive dashboard is intended for the **Owner** and **Finance Manager**. The **Collector** role does not have permission to view this tenant-wide dashboard. Access is checked by the backend, not just hidden in the interface.

The interface supports Arabic (RTL) and English. Use the language control in the header to switch languages. Dates and amounts are formatted for display; the dashboard uses EGP and Western digits.

The shared, role-aware app shell is implemented per D47. Owners and Finance Managers see an eight-item sidebar (Dashboard, Collection Queue, Customers, Disputed invoices, Import, Policies and rules, Settings, and Audit log); Collectors see a three-item sidebar (Collection Queue, Customers, and Disputed invoices) and land on the Collection Queue after sign-in. The Audit log screen (`/audit`) queries live tenant audit records from `GET /api/v1/audit-logs` with `action`, `entity_type`, and `limit` filters and batch-resolved actor names (`user_name`). Collection task execution (`POST /api/v1/tasks` from `approved` or `edited` recommendations, plus `GET`/`PATCH /api/v1/tasks`) is enforced on the API and recorded in the live audit trail (`task.created`, `task.updated`), alongside confirmed data imports (`data_import.confirm`, logged without raw PII), while keeping zero automatic external message sending.

Sign in through the modernized bilingual login screen (with show/hide password control and mobile-responsive layout) using your account credentials. The AuthProvider checks the session, and login and logout use the existing BFF authentication routes. The access token is held in an HttpOnly cookie, not browser storage; CSRF protection applies to the relevant authentication requests. If session verification fails, use **Retry**. If your session expires, sign in again. Backend authorization remains authoritative.

## 2. Open and read the dashboard

1. Sign in with an Owner or Finance Manager account, then open the executive dashboard. Collectors are not authorized to view it.
2. The date filters default to today's report date and a 30-day inclusive period ending today. Change the report date, period start, or period end as needed, then select **Apply dates**. The report date must fall within the inclusive reporting period.
3. Review the key metrics, expected-cash ranges, aging buckets, and top overdue accounts.
4. Read any note beside a metric. “Opening receivables were unavailable and were assumed to be zero” describes an input assumption; it is not an extra amount.
5. Treat “Unavailable” or “N/A” as missing functionality or unavailable evidence—not as zero.

## 3. What each current dashboard figure means

All figures are calculated as of the displayed report date. Invoices dated after that date and payments dated after that date are excluded. For an eligible invoice:

```text
Outstanding balance = max(invoice amount - payments through report date, 0)
```

Payments are the source of truth for the balance. Excess payment on one invoice is not transferred to another invoice; instead, any overpayment is surfaced as a display-only `credit_balance` (and customer `total_credit_balance` on the invoices endpoint and collection queue) so collectors can see it before calling. When no explicit `report_date` is supplied, "today" follows the tenant's configured IANA `timezone` setting (`UTC` by default).

| Dashboard label | Meaning |
|---|---|
| **Total receivables** (إجمالي المستحقات) | Sum of positive outstanding invoice balances across customers. Unpaid disputed invoices are included. |
| **Overdue receivables** (المستحقات المتأخرة) | Sum of positive balances for invoices whose due date is before the report date. Disputed balances are included and separately identified. |
| **Overdue ratio** (نسبة المتأخرات) | `Overdue receivables / Total receivables`. It is displayed as a percentage. If total receivables are zero, the ratio is unavailable rather than zero. |
| **High-risk exposure** (التعرض عالي المخاطر) | Sum of positive outstanding receivables across customers currently classified as **High** or **Critical** risk as of the report date, shown alongside the portfolio Risk Distribution breakdown. |
| **Average days beyond terms (ADBT)** (متوسط أيام التأخير عن الأجل) | Average days between an invoice's due date and its final full-settlement date, for invoices fully settled from the period start through the report date. Early payment can make this value negative. Partially paid invoices are not counted. If no invoices qualify, the value is unavailable. |
| **Days sales outstanding (DSO)** (متوسط فترة التحصيل) | Displayed as a secondary value beside ADBT: `Average receivables / Credit sales × Days in period`. Average receivables is `(Opening AR + Closing AR) / 2`, where Opening AR is derived as of `period_start - 1` and credit sales are invoice amounts dated within the effective reporting period. If opening AR cannot be derived, the calculation assumes zero and displays a note. If credit sales are zero, DSO is unavailable—not zero. |
| **Expected cash — next 7 / 30 days** (النقد المتوقع) | Expected collections for each horizon, evaluated independently and shown with an indicative low-to-high range bar and confidence badge when the forecast has sufficient history. This is an estimate, not guaranteed cash. Disputed balances are excluded from the forecast. |
| **Receivables aging** (تقادم المستحقات) | Outstanding balances grouped by days past due as of the report date: Current, 1–30, 31–60, 61–90, and over 90 days. An invoice due on the report date is Current. Disputed amounts are shown as a subset within each bucket, not added to its total. |
| **Top overdue accounts** (أعلى الحسابات تأخرًا) | Up to five customers ordered by overdue amount, largest first. Disputed overdue amounts are included in the total and shown separately. This is **not** a risk or priority ranking. |
| **Disputed amounts in tables** | Disputed subtotals appear within aging buckets and top-account rows. They are already included in the corresponding totals; do not add them again. |

Amounts use EGP and Western digits. Large values may be compacted (for example, `K` or `M`); focus or hover over a compact amount to inspect its exact value. The DSO calculation uses invoice data because the product does not have a complete sales ledger. Reporting formulas are fixed; users cannot change them.

## 4. Understanding unavailable, empty, and error states

- **Loading:** The app first checks your session; while it loads dashboard data, it shows a loading message. Wait for the request to finish before interpreting the report.
- **Session verification failed:** Use **Retry** to check the session again. If you are signed out or your session has expired, sign in again through the login screen.
- **A metric is unavailable:** The service or evidence needed for that metric is not available. Do not treat the missing value as zero.
- **Forecast unavailable evidence:** The 7-day and 30-day forecast windows are evaluated independently; either horizon may be unavailable when the tenant has insufficient mature history. It does not become zero; do not estimate the missing value.
- **No receivables found:** The report returned no invoices for its data scope. This is different from a report with invoices whose balances happen to be zero.
- **Access denied:** Only Owners and Finance Managers may view the tenant-wide executive dashboard. Collectors cannot access it. The backend enforces this permission; ask an Owner to check your assigned role rather than using another tenant's account.
- **Dashboard could not be loaded:** The page shows an error and a **Retry** action for failed requests. Check the displayed message, correct invalid report dates if prompted, and retry. If it continues, report the error to the project administrator rather than estimating the missing figures.

## 5. Risk, priority, and cash forecast: implementation status

### Risk score

Individual customer risk scoring is implemented and shown on customer profiles (computing a live score on demand if no stored snapshot exists yet), and the executive dashboard aggregates High-Risk Exposure (`HIGH` + `CRITICAL`) and Risk Distribution across the portfolio. It is an explainable rules-based estimate from 0 to 100, not a trained machine-learning prediction.

These are default weights; tenant settings may change them. The factor points are calculated as follows:

| Factor | Default weight |
|---|---:|
| Days overdue | `30 × min(maximum days overdue on non-disputed invoices / 60, 1)` |
| Historical payment delay | `25 × min(average delay on fully settled invoices paid in the last 12 months / 45, 1)`; early and on-time payments count as 0 |
| Broken promises | `25 × min(broken promises in the last 12 months / 3, 1)`; the configured grace boundary determines when a promise is broken |
| Recent payment behavior | `20 × min(max(average delay for fully settled invoices paid in the last 90 days − 12-month average delay, 0) / 30, 1)` |

Each factor is capped at its weight and rounded to an integer; the score is the sum of those rounded points. If there are overdue invoices but no payment in the last 90 days, the recent-behavior factor gets its full weight. With fewer than three eligible paid invoices, the historical-delay factor uses 40% of its weight by default and the explanation says history is limited. The amount owed is not part of the risk score. Risk levels are Low (0–30), Medium (31–60), High (61–80), and Critical (81–100). The score is a transparent rules-based estimate, not a trained machine-learning prediction.

### Collection priority and suggested action

Priority is different from risk. Both the T-015 priority API and the bilingual Collection Queue screen (`/queue`) are implemented, ranking overdue non-disputed accounts and linking directly to each customer profile and the Disputed Invoices view (`/disputed-invoices`). The queue calculation combines risk, overdue exposure, and urgency:

```text
Priority = normalize(Risk × Overdue Exposure × Urgency)
```

Overdue exposure is the sum of overdue, non-disputed balances. Urgency uses the highest applicable multiplier: 2.0 for a promise broken or escalation trigger crossed in the last seven days; 1.5 for a promise due within three days or an overdue account with no contact recorded for longer than the configured follow-up interval; otherwise 1.0. A recorded contact is a note, call outcome, or approved message draft. The score is normalized against the highest raw score in the queue, so the top account is 100; if all raw scores are zero, all customers tie at 100. Collection probability belongs to the cash forecast, not the priority score. The endpoint follows tenant risk and urgency settings; it does not make a consequential change.

### Cash forecast

The dashboard uses the implemented D46/D61 forecast engine to show independent 7-day and 30-day expected cash windows, an indicative low-to-high range bar, and confidence when supported by history (using exact age-aligned settlement history first, with a tenant `Over 90` cohort fallback capped at `low` confidence when exact alignment exceeds 365 days). It is an estimate, never guaranteed cash. Synthetic backtest results are pipeline evidence, not real-world predictive accuracy. The offline synthetic backtest currently excludes promise data because reliable historical promise-recording timestamps are unavailable; this no-promise baseline does not validate the full D46 forecast.

## 6. Important limitations and safe use

- Demo data is synthetic. It must not be described as real customer history, a pilot, or measured predictive accuracy.
- A calculated amount describes the supplied records as of the report date. Incorrect or incomplete invoice/payment records can produce incorrect results.
- Disputed amounts remain part of receivables reporting, but they are called out separately. Their inclusion in an accounting total does not mean they should be treated as undisputed cash.
- ADBT and DSO are descriptive measures, not promises about when cash will arrive.
- No consequential action should be taken automatically. The product is designed to keep people in control; do not send a message, block credit, or alter financial records based only on an AI recommendation.
- The project currently assumes one currency per tenant. Currency validation is not implemented.

## 7. Where the rules come from

- Receivables, aging, ADBT, and DSO rules: [Decision Log D43–D45](./docs/governance/Tahseel_AI_Decision_Log.md) and [PRD receivables specification](./docs/technical/Tahseel_AI_PRD.md).
- Risk and priority rules: [PRD sections 11–12](./docs/technical/Tahseel_AI_PRD.md) and [Decision Log D34, D48–D49, D57–D58, D62](./docs/governance/Tahseel_AI_Decision_Log.md).
- Forecast method and implementation status: [Decision Log D46, D61](./docs/governance/Tahseel_AI_Decision_Log.md) and [Project Status](./PROJECT_STATUS.md).
- Copilot, RAG, approval gate, tasks/audit, and guardrails: [Decision Log D51, D53, D59, D63–D67](./docs/governance/Tahseel_AI_Decision_Log.md).

Update this guide when a user-facing feature ships or a calculation decision is approved or amended.
