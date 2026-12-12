# Collection Queue calculation audit

This report records behavior verified in the current Collection Queue UI and backend code. It does not describe intended or future behavior.

## Report date

`frontend/app/queue/page.tsx` calls `/bff/collection/queue` without a date query parameter. The BFF proxies the request to `/api/v1/collection/queue`; because the UI supplies no `report_date`, `backend/api/v1/collection.py:get_collection_queue()` resolves it using `tenant_today(settings)` (canonical `utc_today()` when `TenantSettings.timezone` is the default `"UTC"`, or the tenant's configured IANA timezone such as `"Africa/Cairo"`). The response contains that date and the UI displays it. The endpoint accepts an explicit `report_date` for other callers, but the Queue page has no selected-date control and does not use the Executive Dashboard dates (`frontend/app/queue/page.tsx:90-126, 267-275`; `frontend/app/bff/collection/queue/route.ts:1-10`; `backend/api/v1/collection.py:55-113`).

## Queue population and ordering

`services.priority.calculate_collection_queue()` loads only customers accessible to the authenticated user. It computes receivables at the resolved report date and includes a customer only if at least one invoice has a positive, overdue, non-disputed balance. Disputed balances are excluded from queue exposure and eligibility (`backend/api/v1/collection.py:58-68`; `backend/services/priority.py:142-180`). Each queue item also exposes a display-only `credit_balance` (sum of invoice overpayments for the customer, excluded from `overdue_exposure` and priority per D45) so collectors can spot customer overpayments before initiating contact.

For each eligible customer, the raw priority is:

```text
risk_score × non-disputed overdue exposure × urgency multiplier
```

`core.priority.calculate_priorities()` normalizes raw scores against the highest raw score in the current candidate set: the maximum becomes 100 and other scores are rounded integer ratios. If all candidate raw scores are zero, every candidate receives 100. Thus priority is relative to the users' accessible queue population, not an absolute risk or money score. Final API ordering is normalized priority descending, raw priority descending, customer name casefolded ascending, then customer ID ascending (`backend/core/priority.py:63-117`; `backend/services/priority.py:276-308`). The UI assigns rank from this API order before applying its risk, tier, action, and search filters; filtering does not rerank remaining customers (`frontend/app/queue/page.tsx:133-145`).

## Risk score

The queue calculates risk on demand for `report_date` with `services.risk.calculate_customer_risk()`; it does not read or persist `RiskScore` records. It uses tenant settings. Defaults are weights of 30 for days overdue, 25 for historical payment delay, 25 for broken promises, and 20 for recent payment behavior; the weights must total 100. Default caps are 60 overdue days, 45 historical delay days, 3 broken promises, and 30 days for recent-behavior deterioration. Default minimum history is 3 settled invoices, and insufficient history receives 40% of the historical-delay factor weight (`backend/services/priority.py:207-210`; `backend/services/risk.py:32-45, 97-120`; `backend/configuration/schemas.py:24-73`).

`core.risk.calculate_risk()` calculates balances using invoices issued and payments dated on or before `report_date`. The score factors are:

- **Days overdue:** maximum overdue days among positive, non-disputed balances, scaled by its cap and limited to its weight.
- **Historical delay:** average non-negative days from due date to final settlement for invoices settled in the year ending on `report_date`; below the minimum history count, the configured insufficient-history ratio is applied instead.
- **Broken promises:** broken promises whose promise date plus grace period is no later than resolution and whose resolution is within the 12-month history window ending on `report_date`, scaled by the cap.
- **Recent behavior:** compares average settlement delay in the last 90 days with the 12-month average; only deterioration adds points. If there are no recent settled invoices and an overdue invoice exists, the full recent-behavior weight is applied.

Factor points are rounded to integers using `ROUND_HALF_UP` and summed. Risk levels are LOW at 0–30, MEDIUM at 31–60, HIGH at 61–80, and CRITICAL above 80 (`backend/core/risk.py:82-239`).

## Urgency and oldest overdue

`max_days_overdue` is the greatest number of days overdue among that customer's positive, non-disputed overdue invoices at `report_date`; this is what the UI labels “Oldest overdue (days)” (`backend/services/priority.py:127-150, 285-290`; `frontend/app/queue/page.tsx:324-325`).

`core.priority.calculate_urgency()` can report these reasons:

- `broken_promise_recent`: a broken-promise event falls within the configured past window, inclusive of both ends.
- `escalation_trigger_crossed`: an overdue due-date plus any configured trigger day falls within the configured past window.
- `promise_due_soon`: a pending promise date is after `report_date` and no later than the configured upcoming-promise window.
- `follow_up_overdue`: an overdue invoice exists and no qualifying last contact is available, or the last contact is more than the configured interval old.
- `default`: added when none of the preceding reasons applies.

The associated multiplier is the maximum of all applicable event multipliers, not their product. Defaults are 2× for recent broken promises and escalation crossings, 1.5× for upcoming promises and overdue follow-up, and 1× when there is no event. Tenant settings can change these values and windows (`backend/core/priority.py:44-54, 120-193`; `backend/configuration/schemas.py:44-53`; `backend/services/priority.py:311-328`).

## Suggested action and Manager review

`choose_suggested_action()` checks rules in this order:

1. Strategic customer → `TALK_TO_SALES_REP`.
2. CRITICAL risk, or `max_days_overdue` greater than or equal to the last escalation trigger → `ESCALATE_TO_MANAGER`.
3. A pending promise within its grace period → `WAIT`.
4. Use the customer's preferred call, WhatsApp, or email channel when present.
5. Otherwise, use WhatsApp for LOW/MEDIUM risk at no more than 7 overdue days; use Call for other cases.

The Manager review badge is calculated separately: it appears only when `max_days_overdue` is strictly greater than the first escalation trigger. With the defaults `(30, 60, 90)`, the badge starts above 30 days, while age-based suggested-action escalation starts at 90 days (inclusive). A CRITICAL score can trigger escalation sooner. Because strategic tier is checked first, strategic customers receive `TALK_TO_SALES_REP` even when another rule would otherwise escalate; the review badge can still appear (`backend/core/priority.py:196-240`; `backend/services/priority.py:263-274`; `frontend/app/queue/page.tsx:352-363`).

## Customer Profile differences and edge cases

- The queue calculates risk dynamically for its report date. The profile calls `GET /customers/{id}/risk`, which returns the latest saved `RiskScore` (`is_live=false`) if one exists and neither `live=true` nor `report_date` is supplied; otherwise it automatically falls back to a live calculation (`is_live=true`) rather than returning 404 (`backend/api/v1/risk.py:108-167`). A stored score can still be older than the live queue calculation until recalculated.
- The profile does not display a calculated customer-specific priority: it shows priority as unavailable and links to the queue. Queue priority is normalized across the caller's eligible customers, so it depends on the queue population (`frontend/app/customers/[customerId]/page.tsx:662-669`; `backend/core/priority.py:63-117`).
- Queue overdue exposure excludes disputed invoices, and the risk engine excludes disputed balances from both the `days_overdue` factor and the `has_overdue_invoice` check for the no-recent-payments penalty (`backend/core/risk.py:117-133, 178-194`).
- Both the queue and the risk engine route through `services.financial_loader.load_financial_data()`, applying the same normalized timestamp cutoffs (`to_calendar_date`), creation-date filtering, and sequential multi-promise status derivation (`derive_invoice_promises_as_of`) as of `report_date` (`backend/services/financial_loader.py:178-395`; `backend/services/priority.py:85-100, 236-265`; `backend/services/risk.py:75-142`).
- Invoice dispute status and customer names reflect current stored state rather than historized versions; payments, notes, approved/edited contact decisions, promise records, and drafts receive timezone-normalized date cutoffs as of `report_date`.
