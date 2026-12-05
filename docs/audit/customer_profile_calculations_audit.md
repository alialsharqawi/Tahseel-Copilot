# Customer Profile Calculations Audit

This report records behavior directly verified in the Customer Profile UI and its backend endpoints and services.

## Balances, invoices, and dates

The profile loads the customer, risk, invoices, payments, notes, call results, and promises in parallel through separate BFF requests. It does not send a selected `report_date` to these requests. See [`frontend/app/customers/[customerId]/page.tsx`](../../frontend/app/customers/%5BcustomerId%5D/page.tsx#L309).

The invoice endpoint sets `report_date` to the current UTC date. The receivables calculation includes invoices dated on or before that date and payments dated on or before it. An invoice balance is `max(invoice amount - eligible payments, 0)`. Total outstanding sums those balances; overdue amount sums positive balances whose due date is strictly before `report_date`. The endpoint supplies `opening_ar=None`. See [`backend/api/v1/customer_financials.py`](../../backend/api/v1/customer_financials.py#L35) and [`backend/core/receivables.py`](../../backend/core/receivables.py#L158).

Disputed invoices with positive balances are included in both total outstanding and overdue totals. The invoice table shows the stored invoice status, but the page has no disputed-amount subtotal; its customer-level “dispute status” field is unavailable. See [`backend/core/receivables.py`](../../backend/core/receivables.py#L235) and [`frontend/app/customers/[customerId]/page.tsx`](../../frontend/app/customers/%5BcustomerId%5D/page.tsx#L611).

The profile displays the invoice endpoint's UTC `report_date` as the “as of” date. Separately, the payment-history endpoint returns the customer's payment records without a date cutoff, so that list can include payments excluded from the balance calculation. See [`backend/api/v1/customer_financials.py`](../../backend/api/v1/customer_financials.py#L148).

## Risk and priority across screens

On the profile, risk comes from `GET /customers/{id}/risk`, which returns the latest saved score. A 404 is displayed as unavailable; the page does not recalculate risk. A separate recalculation endpoint accepts `report_date`, requires Owner or Finance Manager, calculates the score, and saves it. The profile displays `calculated_at`, but the risk response does not identify the date used in that calculation. See [`backend/api/v1/risk.py`](../../backend/api/v1/risk.py#L56) and [`frontend/app/customers/[customerId]/page.tsx`](../../frontend/app/customers/%5BcustomerId%5D/page.tsx#L645).

The Collection Queue calculates risk while building the queue; it does not rely on the saved profile score. Its UI sends no date, so the endpoint defaults to `date.today()`. The queue includes customers with positive overdue, non-disputed balances. Priority uses risk score, overdue exposure, and urgency, then sorts by normalized priority, raw priority, customer name, and ID. See [`backend/api/v1/collection.py`](../../backend/api/v1/collection.py#L53) and [`backend/services/priority.py`](../../backend/services/priority.py#L119).

The profile always shows Priority as unavailable and links to the queue. The Executive Dashboard has no per-customer risk or priority; its High-risk exposure metric is explicitly unavailable because aggregation is not implemented. See [`frontend/app/customers/[customerId]/page.tsx`](../../frontend/app/customers/%5BcustomerId%5D/page.tsx#L662) and [`backend/api/v1/dashboard.py`](../../backend/api/v1/dashboard.py#L302).

## Promises, notes, and actions

The profile's promise list derives status using the current UTC date, not a selected report date. The service derives `pending`, `kept`, or `broken` from invoice payments on or before the promise deadline and the tenant grace-days setting (default two days). The payment check does not exclude payments before the promise date, so such payments can count toward the promised amount. See [`backend/services/customer_memory.py`](../../backend/services/customer_memory.py#L41) and [`backend/services/customer_memory.py`](../../backend/services/customer_memory.py#L193).

Users can record a promise against an invoice from the profile. The service verifies that the invoice belongs to the customer and that the promise date is not before the invoice date; multiple promises for one invoice are rejected. The profile counts pending, non-deleted promises. See [`backend/api/v1/customer_memory.py`](../../backend/api/v1/customer_memory.py#L239) and [`frontend/app/customers/[customerId]/page.tsx`](../../frontend/app/customers/%5BcustomerId%5D/page.tsx#L1055).

The profile lists and allows users to add notes and call results. This flow has no report-date cutoff. The inspected page contains no recommendation, approved-action, or draft requests or controls; its priority card points users to the Collection Queue. See [`backend/api/v1/customer_memory.py`](../../backend/api/v1/customer_memory.py#L57) and [`frontend/app/customers/[customerId]/page.tsx`](../../frontend/app/customers/%5BcustomerId%5D/page.tsx#L1247).

## Discrepancies and edge cases

- The profile financial summary is as of the current UTC date; the Collection Queue defaults to the backend's `date.today()`; the Dashboard accepts explicit reporting dates.
- Profile risk can be missing or stale because the page reads the latest saved score, while the Queue recalculates risk for its report date.
- Profile outstanding and overdue totals include disputed balances, while disputed invoices are excluded from Queue eligibility and overdue exposure.
- The profile payment-history list is unfiltered, although the balance calculation excludes payments after the UTC report date.
- The profile exposes no priority, suggested action, approval, or draft state in the inspected page.
