# Tahseel User Guide

**Status (30 November 2026):** Guide to the current prototype, not a claim that every planned feature is available. The authenticated executive dashboard and bilingual sign-in flow are implemented. Risk scoring is not yet implemented in the dashboard. The T-017 cash forecast engine and tenant-scoped forecast API are implemented; the wireframe-aligned app shell and navigation are approved in D47 and tracked by open T-100 (#106); they are not implemented yet.

This guide explains what the displayed receivables figures mean, how the current dashboard derives them, and what to do when a value is unavailable. The calculations come from tested backend code; the AI does not calculate financial figures.

For the authoritative calculation rules, see [Decision Log D43–D46](./governance/Tahseel_AI_Decision_Log.md) and the [PRD](./technical/Tahseel_AI_PRD.md). D46's detailed forecast rules are approved and implemented by T-017. Forecast amounts remain estimates, never guaranteed cash.

## 1. Who can use the dashboard

The executive dashboard is intended for the **Owner** and **Finance Manager**. The **Collector** role does not have permission to view this tenant-wide dashboard. Access is checked by the backend, not just hidden in the interface.

The interface supports Arabic (RTL) and English. Use the language control in the header to switch languages. Dates and amounts are formatted for display; the dashboard uses EGP and Western digits.

The current dashboard is the implemented experience. The approved navigation design gives Owners the dashboard and is intended to give Collectors the Collection Queue once that screen exists. The Collector queue and the new shared shell are still planned work; the wireframes do not define a destination or API for the “Disputed invoices” sidebar label.

Sign in through the implemented bilingual login screen using your account credentials. The AuthProvider checks the session, and login and logout use the existing BFF authentication routes. The access token is held in an HttpOnly cookie, not browser storage; CSRF protection applies to the relevant authentication requests. If session verification fails, use **Retry**. If your session expires, sign in again. Backend authorization remains authoritative.

## 2. Open and read the dashboard

1. Sign in through the login screen with an Owner or Finance Manager account, then open the executive dashboard. Collectors are not authorized to view it.
2. Check the **Report date** and **Reporting period** at the top. The current page requests today's report date and the period from the first day of this month through today. The current dashboard does not provide a date-range selector.
3. Review the key metrics, then the aging buckets and top overdue accounts.
4. Read any note beside a metric. A note such as “opening receivables assumed to be zero” explains an input assumption; it is not an extra amount.
5. Treat “Not available” as missing functionality or unavailable evidence—not as zero.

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
| **Disputed outstanding** (المستحقات محل النزاع) | The disputed part of total outstanding. It is already included in total receivables and aging; do not add it again. |
| **Receivables aging** (تقادم المستحقات) | Outstanding balances grouped by days past due as of the report date: Current, 1–30, 31–60, 61–90, and over 90 days. An invoice due on the report date is Current. Disputed amounts are shown as a subset within each bucket, not added to its total. |
| **ADBT** (متوسط أيام التأخير عن الأجل) | Average days between an invoice's due date and its final full-settlement date, for invoices fully settled during the reporting period. Early payment can make this value negative. Partially paid invoices are not counted. If no invoices qualify, the value is unavailable. |
| **DSO** (متوسط فترة التحصيل) | `Average receivables / Credit sales × Days in period`. Average receivables is `(Opening AR + Closing AR) / 2`; credit sales are invoice amounts dated within the effective reporting period. The period is inclusive. If opening AR cannot be derived, the calculation assumes zero and displays a note. If credit sales are zero, DSO is unavailable—not zero. |
| **Top overdue accounts** (أعلى الحسابات تأخرًا) | Up to five customers ordered by overdue amount, largest first. Disputed overdue amounts are included in the total and shown separately. This is **not** a risk or priority ranking. |

The DSO calculation uses invoice data because the current product does not have a complete sales ledger. The dashboard does not let users change the reporting formulas.

## 4. Understanding unavailable, empty, and error states

- **Loading:** The app first checks your session; while it loads dashboard data, it shows a loading message. Wait for the request to finish before interpreting the report.
- **Session verification failed:** Use **Retry** to check the session again. If you are signed out or your session has expired, sign in again through the login screen.
- **A metric is unavailable:** The service or evidence needed for that metric is not available. Do not treat the missing value as zero.
- **Risk service not implemented:** High-risk exposure is not currently calculated. No high-risk amount should be inferred from this screen.
- **Forecast unavailable evidence:** The service is implemented, but a forecast may return unavailable when tenant history is insufficient. It does not become zero; its unavailable reason explains this state.
- **No receivables found:** The report returned no invoices for its data scope. This is different from a report with invoices whose balances happen to be zero.
- **Access denied:** Only Owners and Finance Managers may view the tenant-wide executive dashboard. Collectors cannot access it. The backend enforces this permission; ask an Owner to check your assigned role rather than using another tenant's account.
- **Dashboard could not be loaded:** The page shows an error and a **Retry** action for failed requests. Check the displayed message, correct invalid report dates if prompted, and retry. If it continues, report the error to the project administrator rather than estimating the missing figures.

## 5. Risk, priority, and cash forecast: planned behavior

Risk and priority rules below reflect approved design decisions, but their services are not yet available in the current dashboard. D46 is approved and the forecast service is implemented, but the overall dashboard shell and navigation are still being aligned. None of these sections describes a live risk score.

### Risk score

The planned score estimates late-payment behavior from 0 to 100. These are default weights; tenant settings may change them. The factor points are calculated as follows:

| Factor | Default weight |
|---|---:|
| Days overdue | `30 × min(maximum overdue days / 60, 1)` |
| Historical payment delay | `25 × min(average days paid after due date / 45, 1)`; on-time payments count as 0 |
| Broken promises | `25 × min(broken promises in the last 12 months / 3, 1)` |
| Recent payment behavior | `20 × min(max(average delay for invoices paid in the last 90 days − 12-month average delay, 0) / 30, 1)` |

Each factor is capped at its weight and rounded to an integer; the score is the sum of those rounded points. If there are overdue invoices but no payment in the last 90 days, the recent-behavior factor gets its full weight. With fewer than three paid invoices, the historical-delay factor uses 40% of its weight by default and the explanation must say that history is limited. The amount owed is not part of the risk score. Risk levels are Low (0–30), Medium (31–60), High (61–80), and Critical (81–100). The score is a transparent rules-based estimate, not a trained machine-learning prediction.

### Collection priority

Priority is different from risk. The planned queue combines risk, overdue exposure, and urgency:

```text
Priority = normalize(Risk × Overdue Exposure × Urgency)
```

Overdue exposure is the sum of overdue, non-disputed balances. Urgency uses the highest applicable multiplier: 2.0 for a promise broken or escalation trigger crossed in the last seven days; 1.5 for a promise due within three days or an overdue account with no contact recorded for longer than the default seven-day follow-up interval; otherwise 1.0. A recorded contact is a note, call outcome, or approved message draft. The score is normalized against the highest raw score in the current queue, so the top account is 100. The displayed reasons should explain which factors raised urgency. Collection probability belongs to the cash forecast, not the priority score.

### Cash forecast

The forecast shows 7-day and 30-day Low, Expected, and High amounts plus a confidence label. It is an estimate, never guaranteed cash. **The D46 forecast engine and tenant-scoped API are implemented and tested; synthetic backtest results are pipeline evidence, not real-world predictive accuracy.**
The offline synthetic backtest runner uses the fixture reference date as its availability cutoff and prints MAE, WAPE, and interval coverage only for synthetic pipeline evaluation. It currently excludes promise data because reliable historical promise-recording timestamps are unavailable; this no-promise baseline does not validate the full D46 forecast.

## 6. Important limitations and safe use

- Demo data is synthetic. It must not be described as real customer history, a pilot, or measured predictive accuracy.
- A calculated amount describes the supplied records as of the report date. Incorrect or incomplete invoice/payment records can produce incorrect results.
- Disputed amounts remain part of receivables reporting, but they are called out separately. Their inclusion in an accounting total does not mean they should be treated as undisputed cash.
- ADBT and DSO are descriptive measures, not promises about when cash will arrive.
- No consequential action should be taken automatically. The product is designed to keep people in control; do not send a message, block credit, or alter financial records based only on an AI recommendation.
- The project currently assumes one currency per tenant. Currency validation is not implemented.

## 7. Where the rules come from

- Receivables, aging, ADBT, and DSO rules: [Decision Log D43–D45](./governance/Tahseel_AI_Decision_Log.md) and [PRD receivables specification](./technical/Tahseel_AI_PRD.md).
- Risk and priority rules: [PRD sections 11–12](./technical/Tahseel_AI_PRD.md) and [Decision Log D34](./governance/Tahseel_AI_Decision_Log.md).
- Forecast method and implementation status: [Decision Log D46](./governance/Tahseel_AI_Decision_Log.md) and [Project Status](../PROJECT_STATUS.md).

Update this guide when a user-facing feature ships or a calculation decision is approved or amended.
