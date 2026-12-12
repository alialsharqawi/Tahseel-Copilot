# Customer Profile Calculations Audit

This report records behavior directly verified in the Customer Profile UI and its backend endpoints and services.

## Balances, invoices, and dates

The profile loads the customer, risk, invoices, payments, notes, call results, and promises in parallel through separate BFF requests. It does not send a selected `report_date` to these requests. See [`frontend/app/customers/[customerId]/page.tsx`](../../frontend/app/customers/%5BcustomerId%5D/page.tsx#L309).

The invoice endpoint defaults `report_date` via `tenant_today(settings)` (`utc_today()` when `TenantSettings.timezone` is the default `"UTC"`, or the tenant's configured IANA timezone). The receivables calculation includes invoices dated on or before that date and payments dated on or before it. An invoice balance is `max(invoice amount - eligible payments, 0)`, and any overpayment produces a display-only `credit_balance = max(eligible payments - invoice amount, 0)` exposed per invoice and summed in `total_credit_balance` (excluded from `total_outstanding` per D45). Total outstanding sums positive invoice balances; overdue amount sums positive balances whose due date is strictly before `report_date`. See [`backend/api/v1/customer_financials.py`](../../backend/api/v1/customer_financials.py#L58) and [`backend/core/receivables.py`](../../backend/core/receivables.py#L158).

Disputed invoices with positive balances are included in both total outstanding and overdue totals, and the API exposes `disputed_outstanding` and `disputed_invoice_count` alongside each invoice's `status` and `dispute_reason` (`CustomerInvoiceListResponse`). See [`backend/core/receivables.py`](../../backend/core/receivables.py#L235) and [`backend/api/v1/customer_financials.py`](../../backend/api/v1/customer_financials.py#L140).

The profile displays the invoice endpoint's `report_date` as the “as of” date. The payment-history endpoint (`GET /customers/{id}/payments`) also applies the same `report_date` cutoff (defaulting to `tenant_today` / `utc_today()`) via `load_financial_data()`, excluding payments dated after `report_date` or linked to future-dated invoices so payment history stays aligned with the balance calculation. See [`backend/api/v1/customer_financials.py`](../../backend/api/v1/customer_financials.py#L158).

## Risk and priority across screens

On the profile, risk comes from `GET /customers/{id}/risk`, which returns the latest saved score (`is_live=false`) when one exists and neither `live=true` nor `report_date` is supplied; if no saved score exists (or `live=true` / `report_date` is requested), it calculates and returns a live score (`is_live=true`) instead of returning 404. A separate recalculation endpoint (`POST /customers/{id}/risk/recalculate`) requires Owner or Finance Manager, computes the score for `report_date`, and persists a new `RiskScore` row. See [`backend/api/v1/risk.py`](../../backend/api/v1/risk.py#L108) and [`frontend/app/customers/[customerId]/page.tsx`](../../frontend/app/customers/%5BcustomerId%5D/page.tsx#L645).

The Collection Queue calculates risk dynamically while building the queue; it does not rely on the saved profile score. When no `report_date` query parameter is sent, the endpoint resolves the same default clock (`tenant_today` / `utc_today()`). The queue includes customers with positive overdue, non-disputed balances and also surfaces display-only `credit_balance`. Priority uses risk score, overdue exposure, and urgency, then sorts by normalized priority, raw priority, customer name, and ID. See [`backend/api/v1/collection.py`](../../backend/api/v1/collection.py#L55) and [`backend/services/priority.py`](../../backend/services/priority.py#L142).

The profile shows Priority as unavailable and links to the queue. The Executive Dashboard aggregates per-customer live risk scores into `risk_distribution` (`count` and `exposure` per tier) and computes `kpis.high_risk_exposure` (`HIGH` + `CRITICAL`, `availability="available"`). See [`frontend/app/customers/[customerId]/page.tsx`](../../frontend/app/customers/%5BcustomerId%5D/page.tsx#L662) and [`backend/api/v1/dashboard.py`](../../backend/api/v1/dashboard.py#L217).

## Promises, notes, and actions

The profile's promise list derives status dynamically as of `report_date` (defaulting to `tenant_today` / `utc_today()`). Using `derive_invoice_promises_as_of()`, the service evaluates all promises on an invoice chronologically and consumes payment amounts sequentially so a single payment cannot be double-counted across multiple promises on the same invoice. For normal promises (`created_date <= promise_date`), only payments on or after `created_date` (and on or before `min(deadline, report_date)`) count toward keeping the promise; retroactive/imported promises (`created_date > promise_date`) fall back to `invoice_date`. Promises created after `report_date` or linked to future-dated invoices are excluded. See [`backend/services/financial_loader.py`](../../backend/services/financial_loader.py#L178) and [`backend/services/customer_memory.py`](../../backend/services/customer_memory.py#L221).

Users can record a promise against an invoice from the profile. The service verifies that the invoice belongs to the customer, that `promise_date >= invoice_date`, and that no active `pending` promise already exists for that invoice (also enforced at the database layer by partial unique index `uq_promises_to_pay_tenant_invoice_active`, allowing a new promise once prior promises are `kept`, `broken`, or soft-deleted). The profile counts pending, non-deleted promises. See [`backend/api/v1/customer_memory.py`](../../backend/api/v1/customer_memory.py#L239) and [`frontend/app/customers/[customerId]/page.tsx`](../../frontend/app/customers/%5BcustomerId%5D/page.tsx#L1055).

The profile lists and allows users to add notes and call results. This flow has no report-date cutoff. See [`backend/api/v1/customer_memory.py`](../../backend/api/v1/customer_memory.py#L57) and [`frontend/app/customers/[customerId]/page.tsx`](../../frontend/app/customers/%5BcustomerId%5D/page.tsx#L1247).

## Verified behavioral differences across screens

- All default-clock endpoints (Customer Profile invoices/payments/promises/risk, Collection Queue, Health Report, Forecast, and Copilot) share the same `tenant_today` / `utc_today()` clock; the Executive Dashboard requires explicit `report_date`, `period_start`, and `period_end` parameters.
- Profile risk returns the latest saved `RiskScore` when available (falling back to live calculation if none is saved), so a saved profile score can be older than the live Collection Queue calculation until recalculated.
- Profile outstanding and overdue totals include disputed balances (with `disputed_outstanding` and `total_credit_balance` exposed separately), while disputed invoices are excluded from Queue eligibility and overdue exposure.
- Both Profile invoices and Queue items expose display-only `credit_balance` without netting it against other invoices' balances (D45).
