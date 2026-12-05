# Executive Dashboard calculations audit

Scope: code-path review of the Executive Dashboard UI, its authenticated BFF route, the executive dashboard endpoint, and the deterministic receivables, forecast, and risk calculation modules. This report records current code behavior; it does not describe desired accounting policy. No application or test files were changed.

## Date flow

`frontend/app/dashboard/page.tsx` holds three ISO date strings in `draftDates` and `appliedDates`. `defaultDateRange()` initializes `report_date` and `period_end` to the browser's current UTC calendar date, and `period_start` to 29 UTC days earlier (a 30-day inclusive range). The date inputs update only the draft values; `applyDateRange()` validates real `YYYY-MM-DD` dates and requires `period_start <= report_date <= period_end`, then copies them into `appliedDates`. The authenticated Owner/Finance Manager page fetches `/bff/dashboard/executive` with all three values and `cache: "no-store"` (`frontend/app/dashboard/page.tsx:185-215, 258-300, 425-474`).

`frontend/app/bff/dashboard/executive/route.ts` requires exactly one valid ISO value for each of `report_date`, `period_start`, and `period_end`; it rejects duplicate dates, invalid periods, and browser-supplied `tenant_id` or `role`. It forwards those dates unchanged to `GET /api/v1/dashboard/executive` with the session bearer token (`route.ts:42-85, 92-114`). The API endpoint repeats the inclusive-period validation (`backend/api/v1/dashboard.py:64-79`). Data reads use `TenantScopedDataAccess.list`, which scopes each query to the authenticated tenant and active records (`backend/db/tenant_access.py:57-77`). The endpoint loads all matching tenant customers, invoices, payments, and promises, then applies its date filters in Python; the database query itself has no report-date or period predicate (`dashboard.py:81-84`).

The audited dates are `report_date=2026-12-04`, `period_start=2026-11-05`, and `period_end=2026-12-04`. The selection is valid. The table below distinguishes the values each metric actually uses from dates that only validate the request.

| Dashboard metric | Date inputs actually applied | Verified behavior |
|---|---|---|
| Total receivables | `report_date` | Sums each eligible invoice's balance at the report date. `period_start` and `period_end` do not select balances or a movement period. |
| Overdue receivables and overdue ratio | `report_date` | Includes positive balances for invoices due strictly before the report date. Ratio is overdue amount divided by total outstanding; null if total outstanding is zero. Period bounds do not change it. |
| High-risk exposure | None in the calculation | Endpoint returns `availability="unavailable"`, `value=null`, and `reason="risk_dashboard_aggregation_not_implemented"` unconditionally. The request dates are validated but do not affect this stub. |
| ADBT | `period_start` and `report_date` | Averages settlement-date minus due-date for invoices whose calculated final settlement date is inclusively between `period_start` and `report_date`. `period_end` is not used for the selection. |
| Secondary DSO | `period_start` and `report_date` | Uses credit-sale invoice dates from `period_start` through `report_date`, inclusive; days are also counted through `report_date`, inclusive. `period_end` is validated but the calculation sets its effective end to `report_date`. |
| Expected Cash, 7d and 30d | `report_date` only | Forecast is calculated separately with `as_of=report_date`, using windows from the next calendar day through `report_date + 7` or `+30`, inclusive. `period_start` and `period_end` are not passed to `calculate_forecast`. |
| Aging buckets | `report_date` | Buckets are balances at the report date, assigned using days overdue on that date. Period bounds do not change them. |
| Top 5 overdue accounts | `report_date` | Sums positive overdue invoice balances from the report-date receivables result. Period bounds do not select or rank a different period. The API limits to five; the UI also slices to five. |

These inputs are for a historical as-of calculation, not a complete historical database snapshot. Invoice `invoice_date` and payment `payment_date` are filtered at `report_date`, but the endpoint passes each row's current `Invoice.status`; that current status determines whether the invoice is disputed. The endpoint similarly excludes promises recorded after the report date using `created_at.date()`, but passes the stored current promise `status` and `resolved_at`. Customer names also come from the currently loaded customer rows. The reviewed path does not reconstruct historical status/name versions (`dashboard.py:87-106, 109-147, 223-260`).

## Receivables, aging, disputed balances, and top accounts

`backend/core/receivables.py:158-182` validates the period and applies the as-of cutoffs: invoices with `invoice_date <= report_date` and payments with `payment_date <= report_date`. The balance for an invoice is `max(invoice.amount - sum(matched eligible payments), 0)`; an overpayment creates a separate credit balance. The invoice status `paid` does not itself zero the balance in this function; the payment ledger determines it. `Invoice.status == "disputed"` sets the disputed flag (`receivables.py:235-245`).

Days overdue are calculated only when `due_date < report_date`; thus an invoice due on the report date is `Current`. A positive balance is assigned to `Current` when not yet overdue, otherwise to the fixed inclusive ranges: 1–30, 31–60, 61–90, and 91+ days (`Over 90`). These ranges come from `DEFAULT_AGING_BUCKETS` (`receivables.py:9-14, 247-263`).

Disputed positive balances are included in total receivables, overdue receivables, overdue ratio, and their aging bucket totals. The engine also tracks disputed outstanding and a per-bucket disputed subtotal; the dashboard renders that subtotal beside its bucket total with an “included in total” label, so it is a subset and must not be added again (`receivables.py:229-263`; `backend/api/v1/dashboard.py:164-186`; `frontend/app/dashboard/page.tsx:649-680`).

For Top 5, `backend/api/v1/dashboard.py` groups `result.invoice_results` by customer, accepting rows with positive balance and non-null `days_overdue`; it adds disputed balances into the ranked overdue total and accumulates them separately as `disputed_overdue_amount`. It sorts by descending total overdue amount, then ascending string customer ID for exact ties, and takes `_TOP_ACCOUNT_LIMIT` (5) (`dashboard.py:188-220`; constant at `dashboard.py:25-27`). The UI displays that API order and exposes the disputed subset; it does not rerank by name, risk, or priority (`page.tsx:689-737`). Therefore the amounts and ranking are the state as of `2026-12-04`, not live balances, though displayed customer names are the current loaded names. The selected accounting period does not alter this list.

## ADBT and DSO details

`calculate_receivables()` computes final settlement by grouping eligible payments by day, summing payments on the same date, then taking the first date cumulative payments reach the invoice amount. ADBT includes that invoice when the settlement date satisfies `period_start <= final_settlement_date <= report_date`; it averages `(final_settlement_date - due_date).days`. The code does not exclude disputed invoices or clamp early settlements to zero, so an early payment contributes a negative value. If no invoices settle in the interval, ADBT is null (`receivables.py:265-302`).

The dashboard passes `opening_ar=None` (`backend/api/v1/dashboard.py:149-157`), which the engine converts to zero and marks `opening_ar_assumed=true`. Closing AR is the sum of all report-date invoice balances, including disputed balances. DSO is `(average_ar / credit_sales) * days_in_period`, where `average_ar=(opening_ar+closing_ar)/2`; `credit_sales` is the gross sum of eligible invoice amounts with `period_start <= invoice_date <= report_date`; and `days_in_period=(report_date-period_start)+1`. DSO is null when those credit sales are zero. The code assigns `effective_period_end=report_date`, so a later selected `period_end` is not used to extend either credit sales or days (`receivables.py:304-328`).

Accounting nuance: this is the implemented formula, including assumed-zero opening AR and gross invoice amounts, not a ledger-sourced opening balance or a net-sales measure. ADBT preserves early-payment negatives and uses the report-date cutoff even when `period_end` is later.

## Expected Cash and the requested date

The executive endpoint calls `calculate_forecast()` with `as_of=report_date` and `window_days=7` and `30`; it does not pass `period_start` or `period_end` (`backend/api/v1/dashboard.py:263-277`). For each horizon, the forecast targets positive, non-disputed balances as of `as_of`; disputed balances are excluded and accumulated separately by the forecast engine. With no non-disputed open balance, the engine returns an available zero forecast (`backend/core/forecast.py:440-493`).

For a target invoice, `_payment_probability()` looks at historical invoices with due dates in the inclusive 365-day lookback ending strictly before `as_of`, aligns their age relative to the target invoice's due date, and measures whether an eligible positive balance was settled by the end of the requested horizon. It first requires at least 5 eligible customer outcomes; if the customer estimate is unavailable, it tries the tenant estimate, which requires at least 20. If neither is available for any positive target balance, that balance is added to `unforecasted_amount` (`forecast.py:24-28, 278-361, 507-529`). Promise-keeping probabilities separately use a minimum of 5 customer or 20 tenant resolved promises in the same 365-day lookback; they affect promise tranches, but a missing promise estimate falls back to the payment probability (`forecast.py:364-394, 536-580`).

The checked-in synthetic fixture `data/demo/receivables.json` has reference date `2026-12-15`, 1,500 invoices, and 2,500 payments. Replaying its invoice/payment data at `as_of=2026-12-04` (2,174 payment rows dated on or before that date) through `calculate_forecast()` with no promises produces:

| Horizon | Engine result | Unforecastable positive balance |
|---|---|---:|
| 7 days | `unavailable`, `insufficient_history` | EGP 4,019,132.10 |
| 30 days | `unavailable`, `insufficient_history` | EGP 9,124,291.85 |

The engine marks a horizon unavailable whenever `unforecasted_amount > 0`; it nulls low/expected/high and confidence (`forecast.py:612-635`). The endpoint marks the combined `expected_cash` unavailable if either horizon is unavailable (`backend/api/v1/dashboard.py:308-335`). The UI gates the displayed value, range, and confidence for both horizons on that combined availability (`frontend/app/dashboard/page.tsx:597-640`). Thus one unavailable horizon also makes the other horizon display as unavailable in this dashboard contract, even if its individual window were available.

The dashboard forecast path additionally filters promise rows to those with `created_at.date() <= report_date`, then passes their current stored status/resolution fields (`dashboard.py:223-260`). Its availability outcome above is reproduced without promises, so missing promise records are not required to explain it. There is no forecast table read in this path; forecast values are calculated from the tenant's current receivables, payment, and eligible promise rows.

## High-risk exposure

`get_executive_dashboard()` loads customers, invoices, payments, and promises, but does not read `RiskScore`, call `services.risk.calculate_customer_risk()`, or aggregate balances by risk level. It always returns unavailable with `risk_dashboard_aggregation_not_implemented` (`backend/api/v1/dashboard.py:81-84, 302-306`). The frontend displays the localized unavailable label when availability is not `available` or value is null (`frontend/app/dashboard/page.tsx:539-552`). Existing per-customer risk code can calculate a score for an explicit report date (`backend/services/risk.py:32-36, 114-120`), but that function is not connected to this dashboard metric. The unavailable value is therefore an explicit unimplemented aggregation, not a consequence of the selected date or missing stored risk-score rows in this endpoint.

## Accounting and implementation nuances verified

- The endpoint requires the report date to lie inside the inclusive selected period, but balance, aging, and top-account calculations are point-in-time at `report_date`; `period_start` is meaningful to ADBT and DSO only, and `period_end` is currently validation-only in `calculate_receivables()` after the validation check (`receivables.py:169-174, 275-328`).
- Historical as-of filtering does not version invoice dispute status, promise status, or customer names. Those fields are read from the current tenant rows; date cutoffs are applied to invoice, payment, promise-recorded, and some promise-resolution dates as described above.
- The forecast is deliberately conservative: 5 customer payment outcomes or 20 tenant payment outcomes are needed. A single positive balance without either estimate invalidates a whole horizon; if either dashboard horizon fails, the combined card hides both horizon values.
- High-risk exposure is not calculated at all in the executive endpoint. It is not currently an accounting total derived from stored risk scores or an on-demand aggregation.
- Disputed balances are included in receivables, overdue, ratio, ADBT eligibility, and aging; they are excluded from the forecast target balance and separately counted by the forecast engine. The dashboard response does not expose the forecast's `excluded_disputed_amount` field (`backend/core/forecast.py:449-477, 622-635`; `backend/api/v1/schemas.py:348-402`).

