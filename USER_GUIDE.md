# Tahseel AI — User Guide

**Status (3 December 2026):** This guide describes the current prototype, not every planned feature. The bilingual executive dashboard, date filters, tested receivables calculations, and 7/30-day cash forecast are implemented. Individual risk scores are available on customer profiles, but the dashboard's high-risk exposure aggregate is unavailable. T-015 priority calculations and the queue API are implemented; the Collection Queue screen is still pending.

This guide explains the dashboard figures, how to interpret unavailable values, and which related features are not yet available in the interface. Financial figures come from tested backend code; the AI does not calculate them.

For authoritative rules, see [Decision Log D43–D46](./docs/governance/Tahseel_AI_Decision_Log.md), [D57–D58](./docs/governance/Tahseel_AI_Decision_Log.md), and the [PRD](./docs/technical/Tahseel_AI_PRD.md). Forecast amounts are estimates, never guaranteed cash.

## 1. Who can use the dashboard

The executive dashboard is intended for the **Owner** and **Finance Manager**. The **Collector** role does not have permission to view this tenant-wide dashboard. Access is checked by the backend, not just hidden in the interface.

The interface supports Arabic (RTL) and English. Use the language control in the header to switch languages. Dates and amounts are formatted for display; the dashboard uses EGP and Western digits.

The shared, role-aware app shell is implemented. The Collection Queue calculations and tenant-scoped API exist, but the Collector-facing queue screen is not yet available. The “Disputed invoices” sidebar destination is also unspecified and is not a working screen.

Sign in through the implemented bilingual login screen using your account credentials. The AuthProvider checks the session, and login and logout use the existing BFF authentication routes. The access token is held in an HttpOnly cookie, not browser storage; CSRF protection applies to the relevant authentication requests. If session verification fails, use **Retry**. If your session expires, sign in again. Backend authorization remains authoritative.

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

Payments are the source of truth for the balance. Excess payment on one invoice is not transferred to another invoice.

| Dashboard label | Meaning |
|---|---|
| **Total receivables** (إجمالي المستحقات) | Sum of positive outstanding invoice balances across customers. Unpaid disputed invoices are included. |
| **Overdue receivables** (المستحقات المتأخرة) | Sum of positive balances for invoices whose due date is before the report date. Disputed balances are included and separately identified. |
| **Overdue ratio** (نسبة المتأخرات) | `Overdue receivables / Total receivables`. It is displayed as a percentage. If total receivables are zero, the ratio is unavailable rather than zero. |
| **High-risk exposure** | The dashboard currently displays this aggregate as unavailable. Do not infer it from individual customer scores. |
| **Average days beyond terms (ADBT)** (متوسط أيام التأخير عن الأجل) | Average days between an invoice's due date and its final full-settlement date, for invoices fully settled from the period start through the report date. Early payment can make this value negative. Partially paid invoices are not counted. If no invoices qualify, the value is unavailable. |
| **Days sales outstanding (DSO)** (متوسط فترة التحصيل) | Displayed as a secondary value beside ADBT: `Average receivables / Credit sales × Days in period`. Average receivables is `(Opening AR + Closing AR) / 2`; credit sales are invoice amounts dated within the effective reporting period. If opening AR cannot be derived, the calculation assumes zero and displays a note. If credit sales are zero, DSO is unavailable—not zero. |
| **Expected cash — next 7 / 30 days** (النقد المتوقع) | Expected collections for each horizon, shown with an indicative low-to-high range and confidence when the forecast has sufficient history. This is an estimate, not guaranteed cash. Disputed balances are excluded from the forecast. |
| **Receivables aging** (تقادم المستحقات) | Outstanding balances grouped by days past due as of the report date: Current, 1–30, 31–60, 61–90, and over 90 days. An invoice due on the report date is Current. Disputed amounts are shown as a subset within each bucket, not added to its total. |
| **Top overdue accounts** (أعلى الحسابات تأخرًا) | Up to five customers ordered by overdue amount, largest first. Disputed overdue amounts are included in the total and shown separately. This is **not** a risk or priority ranking. |
| **Disputed amounts in tables** | Disputed subtotals appear within aging buckets and top-account rows. They are already included in the corresponding totals; do not add them again. |

Amounts use EGP and Western digits. Large values may be compacted (for example, `K` or `M`); focus or hover over a compact amount to inspect its exact value. The DSO calculation uses invoice data because the product does not have a complete sales ledger. Reporting formulas are fixed; users cannot change them.

## 4. Understanding unavailable, empty, and error states

- **Loading:** The app first checks your session; while it loads dashboard data, it shows a loading message. Wait for the request to finish before interpreting the report.
- **Session verification failed:** Use **Retry** to check the session again. If you are signed out or your session has expired, sign in again through the login screen.
- **A metric is unavailable:** The service or evidence needed for that metric is not available. Do not treat the missing value as zero.
- **High-risk exposure unavailable:** The dashboard-wide aggregation is not implemented. Individual risk scores are available on customer profiles, but they do not imply a portfolio total.
- **Forecast unavailable evidence:** The forecast is implemented, but it may be unavailable when the tenant has insufficient mature history. It does not become zero; do not estimate the missing value.
- **No receivables found:** The report returned no invoices for its data scope. This is different from a report with invoices whose balances happen to be zero.
- **Access denied:** Only Owners and Finance Managers may view the tenant-wide executive dashboard. Collectors cannot access it. The backend enforces this permission; ask an Owner to check your assigned role rather than using another tenant's account.
- **Dashboard could not be loaded:** The page shows an error and a **Retry** action for failed requests. Check the displayed message, correct invalid report dates if prompted, and retry. If it continues, report the error to the project administrator rather than estimating the missing figures.

## 5. Risk, priority, and cash forecast: implementation status

### Risk score

Individual customer risk scoring is implemented and shown on customer profiles. It is an explainable rules-based estimate from 0 to 100, not a trained machine-learning prediction. The executive dashboard's high-risk exposure aggregate remains unavailable.

These are default weights; tenant settings may change them. The factor points are calculated as follows:

| Factor | Default weight |
|---|---:|
| Days overdue | `30 × min(maximum days overdue on non-disputed invoices / 60, 1)` |
| Historical payment delay | `25 × min(average delay on fully settled invoices paid in the last 12 months / 45, 1)`; early and on-time payments count as 0 |
| Broken promises | `25 × min(broken promises in the last 12 months / 3, 1)`; the configured grace boundary determines when a promise is broken |
| Recent payment behavior | `20 × min(max(average delay for fully settled invoices paid in the last 90 days − 12-month average delay, 0) / 30, 1)` |

Each factor is capped at its weight and rounded to an integer; the score is the sum of those rounded points. If there are overdue invoices but no payment in the last 90 days, the recent-behavior factor gets its full weight. With fewer than three eligible paid invoices, the historical-delay factor uses 40% of its weight by default and the explanation says history is limited. The amount owed is not part of the risk score. Risk levels are Low (0–30), Medium (31–60), High (61–80), and Critical (81–100). The score is a transparent rules-based estimate, not a trained machine-learning prediction.

### Collection priority and suggested action

Priority is different from risk. T-015 implements the queue calculation and read-only tenant-scoped API, but the Collection Queue screen is not yet available. The queue calculation combines risk, overdue exposure, and urgency:

```text
Priority = normalize(Risk × Overdue Exposure × Urgency)
```

Overdue exposure is the sum of overdue, non-disputed balances. Urgency uses the highest applicable multiplier: 2.0 for a promise broken or escalation trigger crossed in the last seven days; 1.5 for a promise due within three days or an overdue account with no contact recorded for longer than the configured follow-up interval; otherwise 1.0. A recorded contact is a note, call outcome, or approved message draft. The score is normalized against the highest raw score in the queue, so the top account is 100; if all raw scores are zero, all customers tie at 100. Collection probability belongs to the cash forecast, not the priority score. The endpoint follows tenant risk and urgency settings; it does not make a consequential change.

### Cash forecast

The dashboard uses the implemented D46 forecast engine to show 7-day and 30-day expected cash, an indicative low-to-high range, and confidence when supported by history. It is an estimate, never guaranteed cash. Synthetic backtest results are pipeline evidence, not real-world predictive accuracy. The offline synthetic backtest currently excludes promise data because reliable historical promise-recording timestamps are unavailable; this no-promise baseline does not validate the full D46 forecast.

## 6. Important limitations and safe use

- Demo data is synthetic. It must not be described as real customer history, a pilot, or measured predictive accuracy.
- A calculated amount describes the supplied records as of the report date. Incorrect or incomplete invoice/payment records can produce incorrect results.
- Disputed amounts remain part of receivables reporting, but they are called out separately. Their inclusion in an accounting total does not mean they should be treated as undisputed cash.
- ADBT and DSO are descriptive measures, not promises about when cash will arrive.
- No consequential action should be taken automatically. The product is designed to keep people in control; do not send a message, block credit, or alter financial records based only on an AI recommendation.
- The project currently assumes one currency per tenant. Currency validation is not implemented.

## 7. Where the rules come from

- Receivables, aging, ADBT, and DSO rules: [Decision Log D43–D45](./docs/governance/Tahseel_AI_Decision_Log.md) and [PRD receivables specification](./docs/technical/Tahseel_AI_PRD.md).
- Risk and priority rules: [PRD sections 11–12](./docs/technical/Tahseel_AI_PRD.md) and [Decision Log D34, D48–D49, D57–D58](./docs/governance/Tahseel_AI_Decision_Log.md).
- Forecast method and implementation status: [Decision Log D46](./docs/governance/Tahseel_AI_Decision_Log.md) and [Project Status](./PROJECT_STATUS.md).

Update this guide when a user-facing feature ships or a calculation decision is approved or amended.
