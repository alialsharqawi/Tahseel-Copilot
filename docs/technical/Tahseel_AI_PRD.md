# Tahseel-Copilot — Product Requirements Document (PRD)

**Product:** Tahseel-Copilot<br>
**Category:** Agentic B2B Credit-Control Copilot  
**Primary Market:** Egypt  
**Primary Customer:** B2B distributors selling on credit  
**Status:** Detailed product specification, consolidated  
**Version:** 1.3
**Date:** 2026-10-08 (original), 2026-10-31 (consolidated), 2026-11-25 (D43–D44), 2026-11-26 (D45), 2026-11-30 (D46–D47)

---

## How to read this document

This is the detailed specification: formulas, fields, API, and acceptance criteria. It describes the product for the in-scope items only. **Scope lives in `Tahseel_AI_Final_Concept.md` and decisions live in `Tahseel_AI_Decision_Log.md`; when this document disagrees with either, they win** (D35). Sections 11, 12, 13, 19 to 22, and 26 to 32 were rewritten in version 1.1 to match the decisions.

**Superseded statements from version 1.0**

| Topic | Version 1.0 said | Now |
|---|---|---|
| Agents (section 13) | Five agents | One orchestrator with grouped tools (D7) |
| Retrieval (section 14) | Hybrid retrieval and reranking | Vector search with metadata filters and citation; reranking is an optional upgrade (D9) |
| Orchestration (section 22) | LangGraph or equivalent | Plain tool-calling loop (D13) |
| Vector store (section 22) | pgvector, or Chroma | pgvector (D9) |
| Roles (sections 19 and 20) | Five roles | Three roles: Owner, Finance Manager, Collector (D15, D30) |
| Background jobs (section 22) | Celery and Redis | FastAPI background tasks |
| Demo dataset (sections 27 and 32) | 500 customers, 5,000 invoices | About 120 customers, 1,500 invoices; numbers come from the generator (D20) |
| Risk weights and priority (sections 11 and 12) | Example weights; exposure inside risk; collection probability inside priority | Default weights 30/25/25/20; exposure only in priority; collection probability only in the forecast (D34) |
| Actions (section 13) | Included `REVIEW_CREDIT_TERMS` | Removed; `TALK_TO_SALES_REP` added (D36) |
| Policy table (section 19) | `policies` | `policy_rules` and `document_chunks` (D21) |
| Memory | Not specified | Customer memory and conversation memory (D28), added to sections 19 and 21 |
| Plan and interviews (sections 31 and 37) | Written as if interviews and an 8-week plan would happen | A proposal only, superseded on 21 November 2026. No interviews have taken place. The real project plan is the 15 December 2026 plan in `docs/lms/parts/01_Project_Planning_and_Management.md` |
| Scope tiers | Not defined | Core, Should, Delivery (D29) |

---

## 1. Executive Summary

Tahseel-Copilot is an **Agentic Credit-Control Copilot** for B2B distributors that sell on invoice credit and manage receivables through Excel, ERP exports, WhatsApp, phone calls, and manual follow-up.

The product does not act as a payment wallet, debt-collection agency, or autonomous credit decision-maker.

Instead, Tahseel-Copilot helps a Finance Manager or Collector answer:

- Who should we follow up with today?
- Which overdue accounts are most important?
- Why is this customer considered high risk?
- What does the customer's payment history suggest?
- What does our credit policy allow?
- What should the collector do next?
- How much cash can we reasonably expect in 7 and 30 days?
- What message should we send?

Core loop:

```text
Receivables Data
      ↓
Analyze
      ↓
Risk + Priority
      ↓
Retrieve Relevant Credit Policy
      ↓
Recommend Next Action
      ↓
Human Approval
      ↓
Draft Message / Create Task
      ↓
Track Outcome
```

**Product promise:** Help B2B distributors collect receivables faster, prioritize their team's time, and improve cash visibility without removing human control.

---

## 2. Problem Statement

A typical distributor may have hundreds or thousands of invoices, different payment terms, partial payments, overdue invoices, promises to pay, customer-specific credit limits, multiple sales representatives, and finance collectors following customers manually.

The problem is not simply lack of data.

> **The company has data but cannot efficiently turn it into daily collection decisions.**

Current workflow:

```text
ERP / Excel
    ↓
Open spreadsheet
    ↓
Sort overdue invoices
    ↓
Check customer history
    ↓
Check payment terms
    ↓
Call / WhatsApp
    ↓
Record result manually
```

This creates:

- weak prioritization
- repetitive manual work
- delayed follow-up
- inconsistent collection decisions
- poor cash visibility
- difficulty measuring collector performance
- missed important accounts

---

## 3. Product Vision

> **Make receivables management proactive instead of reactive.**

Tahseel should evolve from a receivables dashboard into an **AI Credit-Control Operating Layer** that continuously turns receivables data and company policies into explainable recommendations.

---

## 4. Target Market

### Ideal Customer Profile

Egyptian B2B distributors with recurring invoice-based credit sales and an internal finance/collection team.

### Initial verticals

1. Auto parts
2. Sanitaryware / building materials
3. Food & beverage
4. Electrical supplies
5. Industrial supplies
6. Medical supplies

### Best initial customer characteristics

- 50+ active B2B customers
- recurring credit sales
- meaningful overdue receivables
- finance/collection employees
- Excel or ERP exports
- repeated customer follow-up
- documented payment terms
- willingness to provide anonymized historical data

---

## 5. Personas

### Finance Manager

**Goals:** improve cash collection, understand receivables, prioritize high-risk accounts, forecast cash, monitor collectors.

**Pain:** manual analysis and poor visibility.

### Collector (collection officer)

**Goals:** know who to contact, what to say, track promises, finish tasks quickly.

**Pain:** large customer lists and fragmented history.

### Sales Manager (an influencer; not a product role in the MVP)

**Goals:** understand payment behavior and coordinate with finance.

**Pain:** sales and finance operate separately.

### Owner / CFO

**Goals:** know expected cash and accounts threatening cash flow.

**Pain:** reports arrive late and lack explanation.

---

## 6. Jobs-to-be-Done

- When I start my day, I want to know which customers need attention first.
- When an invoice becomes overdue, I want its urgency and context.
- When I contact a customer, I want history and relevant policy immediately.
- When I follow up, I want an appropriate message draft.
- When management asks about future cash, I want a defensible 7/30-day forecast.
- When AI recommends an action, I want to know why.

---

## 7. Goals

### Primary

- Reduce manual receivables analysis.
- Prioritize collection work.
- Improve overdue-account visibility.
- Provide explainable risk scores.
- Provide policy-aware recommendations.
- Generate collection message drafts.
- Track promises to pay.
- Improve 7/30-day cash visibility.
- Maintain complete auditability.

### Non-goals

Tahseel-Copilot will **not**:

- process payments
- hold customer money
- become a wallet
- automatically block customer credit
- automatically suspend customers
- automatically send WhatsApp messages in MVP
- make legally binding credit decisions
- replace finance managers
- act as a debt-collection agency
- provide legal advice
- guarantee payment
- recommend credit limits (storing a customer's credit limit as data is fine)

---

## 8. Scope

### MVP

The MVP is organized in three tiers (Core, Should, Delivery). The capability list is in `Tahseel_AI_Final_Concept.md`, section 3.

**Data**
- CSV/Excel import
- customers
- invoices
- payments
- payment terms
- collection notes, promises to pay, and call outcomes (recorded by the collector)
- customer tier, sales rep, and assigned collector

**Intelligence**
- days overdue
- outstanding balance
- payment behavior
- rule-based risk score
- collection priority
- policy RAG
- next-action recommendation
- message drafting
- 7/30-day cash forecast

**Interface**
- executive dashboard
- collection queue
- customer profile
- invoice details
- risk explanation
- policy/RAG panel
- tasks
- audit log

**AI**
- agent orchestration
- RAG
- tool calling
- human approval gate

### V1

- ERP integrations
- CRM integration
- WhatsApp Business integration
- advanced forecasting
- ML-based risk prediction
- automated task assignment
- collector analytics
- customer segmentation

### Future

- payment behavior prediction
- credit-limit recommendations
- approval-based workflow automation
- multi-branch support
- working-capital analytics
- industry benchmarks
- MENA expansion

---

## 9. Core User Stories

### Finance Manager

- See total outstanding receivables.
- See overdue receivables.
- See high-risk customers.
- See expected cash.
- Understand why a customer is high risk.
- Confirm policy rules and set tenant settings.

### Collector

- See a prioritized collection queue.
- See customer history before calling.
- See recommended next action.
- Generate a message draft.
- Record the result of a call as a note.
- Record a promise to pay.
- Mark an invoice as disputed.

### Owner

- Know whether collection is improving.
- Know which accounts threaten cash flow.
- Get an understandable summary.

---

## 10. Core Workflow

### 10.1 Data Import

```text
Upload Excel
     ↓
Column Mapping
     ↓
Validation
     ↓
Preview
     ↓
Import
```

Supported fields:

```text
customer_name
invoice_number
invoice_date
due_date
invoice_amount
paid_amount
payment_date
sales_rep
payment_terms
phone           (optional, D60)
email           (optional, D60)
status          (optional: open, paid, disputed; D60)
```

Import rules:

- Each row creates or matches the customer and creates a new invoice. If an invoice number already exists in the tenant, preview reports the duplicate and confirmation rejects that row; import does not overwrite existing invoices or their payment history (D52). When `paid_amount` and `payment_date` are present, the importer also creates a payment row. An optional payments file (`invoice_number`, `payment_date`, `amount`) imports partial payments for invoices in the same import. Map its columns separately; preview exposes its source headers, mapped rows, errors, and warnings. Invalid payment rows must be corrected or explicitly skipped at confirmation through `skip_payment_rows`.
- **Staging & Egyptian spreadsheet normalization (D60):** Preview rows are stored in a tenant- and user-scoped server-side staging directory (`0700` dir, `0600` payload files, 30-minute TTL cleanup) referenced by a compact HS256 `preview_token`, avoiding oversized multipart form fields. Currency prefixes/suffixes (`EGP`, `L.E.`, `LE`, `ج.م`, `جنيه`) and thousand-separator commas are stripped during parsing, and flexible `DD/MM/YYYY`, `DD-MM-YYYY`, and `MM/DD/YYYY` date formats are normalized alongside ISO `YYYY-MM-DD`.
- `payments` is the source of truth for what has been paid. An invoice's `paid_amount` is a cached total that the engine recomputes from `payments`.
- `sales_rep` belongs to the customer. If rows of one customer carry different values, the preview shows a warning and the most recent value is kept.
- The column mapping may be proposed by the opt-in `column_mapping` LLM task using opaque column IDs, allowlisted generic header terms, and at most three sample rows with values replaced by type placeholders. It is disabled unless `OPENROUTER_MODEL_COLUMN_MAPPING` is configured and it is skipped when deterministic aliases cover all required fields. Original headers and cell values are not sent to the provider. CamelCase headers are split into generic terms when those terms are allowlisted; Arabic headers are manual-only and become `<UNKNOWN>` because no raw header text is sent. The backend resolves returned IDs to original headers; deterministic aliases take precedence over conflicting model suggestions. Duplicate or otherwise invalid model output is rejected and falls back to deterministic aliases. Imports and prompts are bounded to 10 MiB, 10,000 rows, and 100 columns. Payments suggestions use canonical `amount`, `invoice_number`, and `payment_date` keys; `paid_amount` and `invoice_amount` submitted to the API are canonicalized to `amount`. Ambiguous or unrecognized headers may remain unmapped for manual selection. The user reviews or edits the mapping and explicitly confirms the validated preview before anything is imported.

### 10.2 Receivables Analysis

`report_date` is supplied to the calculation; the engine does not read the system clock. Before validating input, ignore invoices dated after `report_date` and payments dated after `report_date` entirely. They do not participate in amount, date, reference, or duplicate-invoice-number validation. For each remaining invoice dated on or before `report_date`:

```text
Paid Amount = sum of payments with payment_date <= report_date
Balance     = max(Invoice Amount - Paid Amount, 0)
```

Payments are the source of truth; any stored `paid_amount` is a cache that is recomputed from eligible payments.

**Credit balance:** For each overpaid invoice, `credit_balance = excess`; do not apply it to another invoice. Any customer-level aggregation is display-only, and `credit_balance` is excluded from `total_outstanding`.

Use `Decimal` for all money and do not round inside the calculation engine. A zero or negative invoice amount, a zero or negative payment amount, or an amount provided with more than two fractional digits raises `ValidationError`. For example, `Decimal("1.230")` is rejected as provided even though it is numerically equivalent to `1.23`; callers/importers must normalize it before calculation. A payment dated before its invoice date also raises `ValidationError`.

The database enforces unique invoice numbers within a tenant on `(tenant_id, invoice_number)`; duplicate invoice numbers among the remaining eligible invoices must also be surfaced as a `ValidationError` at the application/import boundary. Future-dated invoices are ignored before this duplicate check. An invoice due date may equal its invoice date; an earlier due date raises `ValidationError`. The synthetic-data generator must be updated separately to permit same-day due dates.

The pure engine may use a receivables-specific `ValidationError` subclassing `ValueError` (implementation note).

**Currency assumption:** One currency per tenant. Do not validate or reject currencies in code yet because the invoice model has no currency field.

An invoice is current when its due date is on or after the report date:

```text
Current = Due Date >= report_date
```

Otherwise, the invoice is overdue:

```text
Days Overdue = report_date - Due Date
```

For an invoice not yet due:

```text
Days Until Due = max(0, Due Date - report_date)
```

Overdue days are computed and never stored. A partially paid invoice contributes only its remaining balance. A fully settled invoice has zero balance and is excluded from aging and overdue amount; it may still be eligible for ADBT.

#### Aging buckets

Aging groups unpaid outstanding balances by whole days overdue as of `report_date`. `Current` is fixed as above. The overdue ranges are inclusive and non-overlapping:

| Bucket | Days overdue |
|---|---:|
| Current | Not past due (`due_date >= report_date`) |
| 1–30 | 1–30 |
| 31–60 | 31–60 |
| 61–90 | 61–90 |
| Over 90 | 91 or more |

The code-level default is the ordered sequence of inclusive overdue ranges:

```text
DEFAULT_AGING_BUCKETS = ((1, 30), (31, 60), (61, 90), (91, None))
```

Each pair is `(lower_day, upper_day)`; `None` means no upper limit. `Current` is fixed and is not part of this sequence.

Unpaid disputed invoices are included in the applicable bucket totals and flagged separately. The disputed subtotal is a breakdown of those totals and must not be added to them again. Disputed balances are also included in overdue amount, overdue ratio, and AR used for DSO; they are excluded only from the priority queue.

The pure aging calculation accepts ordered overdue-bucket definitions as an input and defaults to `DEFAULT_AGING_BUCKETS`, the fixed code-level MVP configuration above. It has no database or tenant-settings-service dependency. Supplied ranges must be ordered, contiguous, start at day 1, have no gaps or overlaps, and end with an open-ended range.

```text
Overdue Amount (customer or portfolio) = sum of remaining balances for
                                         overdue invoices, disputed or not
```

### Portfolio overdue ratio

```text
Overdue Ratio =
  overdue_amount
  /
  total_outstanding
```

Return the ratio as a fraction (for example, `0.25` means 25%). Disputed balances are included in both numerator and denominator and flagged separately. If `total_outstanding` is zero, return null/N/A. The priority queue separately excludes disputed invoices.

### 10.3 Customer-Level Analysis

Illustrative example. In the demo, the numbers come from the data generator (D20), which is configured to produce a customer like this one.

```text
Customer: ABC Trading

Outstanding:          EGP 420,000
Overdue:              EGP 310,000
Invoices:             17
Overdue invoices:     8
Oldest overdue:       52 days
Average delay:        32 days (last 12 months)
Recent average delay: 45 days (last 90 days)
Largest invoice:      EGP 120,000
Promises:             3
Broken promises:      2
```

---

## 11. Risk Scoring

### Principle

An explainable rule-based score. It estimates **how likely a customer is to pay late, from payment behavior only**. The amount owed is not part of it; the amount enters the priority (section 12). Do not pretend the MVP has sophisticated ML.

### Factors and default weights (D34)

| Factor | Default weight | Input | Points | Default cap |
|---|---:|---|---|---|
| Days overdue | 30 | Maximum days overdue among the customer's overdue, non-disputed invoices | `30 x min(days / cap, 1)` | 60 days |
| Historical payment delay | 25 | Average days paid after the due date over invoices paid in the last 12 months (invoices paid on time count as 0) | `25 x min(average / cap, 1)` | 45 days |
| Broken promises | 25 | Promises with status `broken` in the last 12 months | `25 x min(broken / cap, 1)` | 3 promises |
| Recent payment behavior | 20 | Decline = average delay of invoices paid in the last 90 days minus the 12-month average. No payment in the last 90 days while the customer has overdue invoices gives full points | `20 x min(max(decline, 0) / cap, 1)` | 30 days |

Disputed invoices are included in aging/overdue/ratio/DSO; this does not change the D34 days-late risk factor.

Rules:

- The weights, caps, and thresholds above are **defaults** stored in `tenant_settings` (D22). The weights must total 100.
- Historical and recent payment delays use only fully settled invoices. Their settlement date is the T-013 final settlement date: the earliest date cumulative payments reach the invoice amount, after aggregating payments on each date. Partially paid invoices are ineligible.
- The 12-month historical-delay window is based on final settlement date. The 90-day recent-behavior window is also based on final settlement date; both windows include their lower date boundary and `report_date`.
- With fewer paid invoices than `min_history_invoices` (default 3), the historical-delay factor gives `insufficient_history_ratio` of its weight (default 0.4) and the explanation says "limited history". This rule does not suppress the separate recent-behavior factor.
- Broken promises count only when their status is `broken`. Their 12-month window uses `resolved_at`; the effective broken transition is no earlier than `promise_date + promise_grace_days` (default 2 days), and that effective transition time is used as `resolved_at`.
- Calculate each factor's points with `Decimal`, round that factor to an integer using `ROUND_HALF_UP`, and then sum the rounded factor points. Do not use Python's default `round()`; the factor points always add up to the score exactly.
- Risk levels apply to the integer score:

```text
0-30    LOW
31-60   MEDIUM
61-80   HIGH
81-100  CRITICAL
```

Every score must be explainable. Example for ABC Trading (illustrative):

```text
HIGH RISK: 70

+26: oldest overdue invoice is 52 days overdue
+18: historical average delay = 32 days
+17: 2 broken promises in the last 12 months
+09: payments slowing (recent average delay 45 days, was 32)
```

The overdue exposure (EGP 310K) is shown next to the score, not inside it.

Tests: the factor points add up to the score; each factor stays between 0 and its weight; the weights total 100; changing a weight in `tenant_settings` changes the score without a code change. Under D62, risk inputs are loaded through the canonical `financial_loader.py` (UTC `report_date` semantics and O(1) preloaded portfolio scoring), and `GET /api/v1/customers/{id}/risk` falls back to live calculation (`is_live=true`) with per-factor `max_points` when no persisted snapshot exists or when `live=true` / `report_date` is supplied.

---

## 12. Collection Priority

Risk and priority are not identical. A low-risk customer with a very large overdue amount that crossed an escalation trigger yesterday can be more urgent than a small high-risk account.

```text
Priority = normalize( Risk x Overdue Exposure x Urgency )
```

- **Risk:** the risk score, 0 to 100 (section 11).
- **Overdue Exposure:** the sum of the customer's overdue, non-disputed outstanding amounts, in EGP (section 10.2).
- **Urgency:** a multiplier for time-sensitive events. The highest applicable value is used, and the reasons are shown. Defaults, stored in `tenant_settings`:

| Urgency | When |
|---|---|
| 2.0 | A promise to pay was broken in the last 7 days, or an overdue invoice crossed an escalation trigger (default 30, 60, or 90 days overdue) in the last 7 days |
| 1.5 | A promise to pay falls due in the next 3 days, or no contact has been recorded for longer than the follow-up interval (default 7 days) on an overdue account |
| 1.0 | Otherwise |

  A recorded contact is a note or call outcome, or an approved message draft.
  For urgency, a broken promise's event date is `promise_date + promise_grace_days`
  (the D48 grace-boundary convention), and the promise must derive as broken at
  `report_date`.
- **Normalization:** `raw = Risk x Exposure x Urgency`; `Priority = round(100 x raw / highest raw in the current queue)`. The top account scores 100. When every customer in the visible queue has a raw score of zero (for example every eligible customer has risk score 0), division by the highest raw would divide by zero; the queue then normalizes deterministically by treating every customer as tied at the shared maximum and assigning each the top score of 100. This edge is recorded in Decision Log D58.
- **Not in the formula:** collection probability. It belongs to the forecast only (D34).
- **Who is in the queue:** customers with overdue, non-disputed exposure. Disputed invoices appear in a separate list via `GET /api/v1/invoices/disputed` and `/disputed-invoices` (D23, D64). Portfolio queue and health-report scoring share O(1) bulk preloading through `financial_loader.py` (D62).
- The UI shows Risk, Overdue Exposure, Urgency, and the urgency reasons. If a few very large accounts dominate the ranking in tests, a logarithmic scale on exposure is the documented alternative; record any change in the Decision Log.

### Suggested action (rules only, no LLM)

The Collection Queue shows a suggested action computed by these default rules, evaluated in order (D36). Thresholds live in `policy_rules` and `tenant_settings`.

1. The customer's tier is `strategic`: `TALK_TO_SALES_REP`.
2. Risk level is CRITICAL, or maximum non-disputed days overdue reaches the
   highest configured `escalation_trigger_days` value (default 90): `ESCALATE_TO_MANAGER`.
3. A promise to pay is pending and its date, plus the grace period, has not passed: `WAIT`.
4. The customer has a preferred channel in customer memory: that channel (`CALL`, `WHATSAPP`, or `EMAIL`).
5. Maximum days overdue is 7 or fewer and the risk level is LOW or MEDIUM: `WHATSAPP`.
6. Otherwise: `CALL`.

`requires_manager_review` is separate from the suggested action. The queue sets
it when maximum non-disputed days overdue is greater than the lowest configured
`escalation_trigger_days` value (default: more than 30 days). It routes approval
to a Finance Manager or Owner and does not change the action. The queue uses
these existing settings directly; it does not interpret `PolicyRule.outcome`
values because no canonical action-outcome schema is defined.

---

## 13. Agentic Architecture

One orchestrator with grouped tools (D7), running a plain tool-calling loop (D13).

```text
User / Dashboard
       |
       v
Agent Orchestrator  (LLM + tool calling, every call logged and gated)
       |
       v
Tool groups:
  Receivables | Risk and Priority | Policy (rules + RAG) | Forecast
  History and Memory (read only) | Drafting | Tasks (after approval)
       |
       v
Recommendation (reasons + citations)
       |
       v
Human Review  (Approve / Edit / Reject)
       |
       v
Task / Draft / Audit log
```

**Orchestrator**
- understands the user request
- selects tools and combines their results
- explains risk and priority using tool output (it never calculates)
- never writes customer memory
- **plain tool-calling loop (D13):** a typed tool registry/dispatcher dispatches **only registered tools**; every tool call is logged (D13, FR-27); no production domain tool is registered in T-043 (domain tools are T-044; `retrieve_policy` is T-042); no consequential tool exists; tool output and retrieved content are untrusted **data, never instructions** (FR-22); tenant isolation and role authorization are preserved; nothing consequential executes without human approval
- **loop bound (T-043):** maximum **8 tool invocations per run in total, across all model turns**; stop normally when the model returns a final answer with no tool calls; an invocation requested after the cap is **not executed**; terminate with a short safe message stating the run could not complete within its tool limit; record the termination status; **no tool-enabled retry**
- **numeric post-check (FR-19):** before emitting a final answer, check every factual numeric value against provenance — successful, schema-validated results from registered tools called during the current run only; units preserved; values compared exactly; no rounding, tolerance, unit conversion, or arithmetic; formatting normalized only when the source schema establishes an unambiguous locale/format (refined by D63 for standard comma-grouped numbers, Egyptian Arabic/prefix currency units, domain-tool output units, and verbatim `recall_memory` human notes); ambiguous values are not guessed; dates are whole typed values (preferably ISO); IDs/versions are indivisible strings matched exactly; user prompt, conversation history/summary, model knowledge, and tool errors are not provenance; **exactly one text-only repair attempt** (remove/qualify unsupported figures; no tool calls and `tool_choice` omitted when `tools=None` per D63; no new facts/numbers; same provenance; no second repair); on continued failure return a safe response without the unchecked answer and record it; provenance check, not a correctness guarantee (D27, D51, D63)
- **audit privacy (T-043):** tool calls and checker outcomes are recorded with source tool-call/field references; append-only `audit_logs` entries contain no raw extracted values, no duplicate full tool results, no secrets, no hashing; `agent_runs.output` may contain the final answer; FR-21 metadata is preserved; no separate raw-number ledger; no schema migration (D51)
- **unified copilot and conversation memory (D63, D64):** `POST /api/v1/customers/{id}/copilot/ask` registers domain, policy, and memory tools pinned to the URL customer and persists short-term `Conversation`/`Message` threads (`FR-17`) with labeled `is_summary=True` context compaction; conversation history and summaries never serve as FR-19 numeric provenance and never write to `customer_notes` or `promises_to_pay` (D28).

Possible actions (D36):

```text
CALL
WHATSAPP            (a draft for a human to send)
EMAIL               (a draft for a human to send)
WAIT
ESCALATE_TO_MANAGER
TALK_TO_SALES_REP   (strategic accounts, before any contact)
```

The queue shows a rule-based **suggested action** (section 12). The agent shows a **recommendation** with reasons and citations. When they differ, the UI shows both and explains why.

Human approval remains mandatory for consequential actions.

---

## 14. RAG Design

### Knowledge sources

- credit policy
- collection policy
- payment terms
- customer contracts
- internal procedures
- escalation rules
- approved communication templates
- collector notes (customer memory, embedded)

### Example

User:

> What should we do with a customer 45 days overdue?

Layer 1: a structured rule is triggered by code.

```text
Rule: manager review above 30 days overdue
Source: Credit Policy, Section 4.2
```

Layer 2: the retrieved passage is used to explain and cite.

```text
Credit Policy, Section 4.2
(passage retrieved from the policy document)
```

Response:

> Based on the company's policy, this account should be escalated for Finance Manager review.

Citation:

```text
Credit Policy, Section 4.2
```

### Pipeline

```text
Documents
   ↓
Parse
   ↓
Chunk
   ↓
Metadata
   ↓
Embeddings
   ↓
Vector Store
   ↓
Vector Search + Metadata Filters
(tenant filter inside the query)
   ↓
Relevant Context
   ↓
LLM
   ↓
Answer + Citation
```

Metadata:

```text
tenant_id
document_id
policy_type
customer_id
effective_date
section
page
text
embedding
```

For T-041, `POST /api/v1/documents` accepts UTF-8 Markdown and plain-text files up
to 5 MiB. The endpoint is restricted to Owners and Finance Managers. It preserves
the original in tenant-scoped file storage, parses Markdown headings as section
metadata, chunks at sentence boundaries, and stores 384-dimensional embeddings
with the existing `documents` and `document_chunks` fields. Markdown and text
sources have no page number. Invalid formats, binary content, invalid UTF-8, empty
documents, and unchunkable content are rejected before database completion.
The complete multipart request is capped at 6 MiB.

The selected local model is `intfloat/multilingual-e5-small`. Passage vectors use
the `passage:` prefix and search vectors use `query:`. Chunks are bounded by the
model's 512-token input limit with up to 48 tokenizer-token overlap, and empty
language-header-only chunks are skipped (D63). Duplicate
uploads within one tenant return `409`; database unique indexes enforce the same
rule for concurrent requests. `GET /api/v1/documents` lists uploaded tenant
documents and chunk counts (Owner/Finance Manager, D63). Policy-rule
`source_section` validation supports hierarchical section-token matching (both
exact chunk headings and standalone tokens like `§9.1` inside `SD-009 — §9.1
(English)`, D63). Cosine relevance thresholds are empirically calibrated for E5
at `0.8365` for policy retrieval and `0.83` for customer-memory recall (D63).
The existing tenant-scoped data-access layer applies
the tenant predicate inside vector SQL before ranking and limiting results.

### RAG safety

If no relevant policy exists:

> I could not find a relevant company policy for this recommendation.

If policies conflict:

> Two policy documents appear to conflict. Human review is required.

The agent must never invent company policy.

Retrieved text, notes, and uploaded documents are untrusted input. They are data, not instructions (section 25).

For customer-memory questions, recall is restricted to the authenticated
customer and tenant. The agent answer includes only verbatim note text that meets
the retrieval relevance threshold; free-form model output is not treated as
evidence. The server validates each citation against the original note ID, and
the interface shows the cited memory used. If recall fails or finds no relevant
note, the agent says that it could not verify an answer rather than inventing an
agreement.

---

## 15. Tools

### Receivables Query

Input:

```json
{"customer_id":"CUS-001"}
```

Returns:

```json
{
  "outstanding": 420000,
  "overdue": 310000,
  "overdue_days_max": 52
}
```

### Risk Calculator

Returns:

```json
{
  "score": 70,
  "level": "HIGH",
  "factors": [
    {"factor": "days_overdue", "points": 26, "detail": "oldest overdue invoice is 52 days overdue"},
    {"factor": "historical_delay", "points": 18, "detail": "average delay 32 days"},
    {"factor": "broken_promises", "points": 17, "detail": "2 broken promises in 12 months"},
    {"factor": "recent_behavior", "points": 9, "detail": "recent average delay 45 days, was 32"}
  ]
}
```

### Portfolio KPIs

Returns total outstanding, overdue amount and ratio, average days beyond terms, and DSO for a period (D32).

ADBT is the average of `final_settlement_date - due_date` for fully settled invoices with `period_start <= final_settlement_date <= report_date`. The final settlement date is the earliest date on which cumulative payments, ordered by payment date with same-day payments summed first, reach or exceed the invoice amount. Later excess payments do not change the final settlement date. Partially paid invoices are ineligible for ADBT. Retain negative values for early payment; display ADBT next to `overdue_ratio`; return null if none qualify.

Report unpaid overdue invoices separately, including their count and average days overdue as of `report_date`.

```text
DSO =
Average Accounts Receivable
/
Credit Sales
x
Number of Days
```

For the effective inclusive reporting period, which ends at `report_date`:

```text
Average Accounts Receivable = (Opening AR + Closing AR as of report_date) / 2
Opening AR                  = balance immediately before the period starts
Closing AR                  = balance at report_date
Credit Sales                = sum of invoice amounts with period_start <= invoice_date <= report_date
Number of Days              = calendar days from period_start through report_date, inclusive,
                              when report_date < period_end; otherwise through period_end
```

Opening AR is `Decimal | None` and is derived from invoice and payment history when possible. If it is `None`, use zero and return `opening_ar_assumed=true`; an explicit `Decimal(0)` is a genuine zero and does not set the flag. If credit sales are zero, return DSO as null/N/A, not zero or infinity. Total-sales DSO is out of scope; the receivables data does not contain a complete sales ledger. Disputed unpaid balances remain receivables and are included in DSO AR.

Reporting periods are inclusive: a period whose start and end are the same date is valid and has one day. `report_date` must be within the requested period; if it is before `period_end`, the effective calculation period ends on `report_date` as defined above. Raise `ValidationError` if `start_date > end_date` or if `report_date` falls outside the requested period.

Days beyond terms is the primary metric. DSO is the secondary KPI and the unit that converts days into cash in the ROI model.

### Cash Forecast

The forecast uses the deterministic, history-based MVP heuristic specified in section 18 and approved by D46. Collection probability is used here and only here (D34).

### Customer History

Returns:

- invoices
- payments
- overdue history
- promises
- broken promises
- collector notes
- customer tier, sales rep note, and dispute status

No tool writes customer memory (D28). Humans write it through the UI and the API.

### Policy Retrieval

Returns:

```text
document
section
content
citation
relevance
```

It also returns the policy rules triggered for the customer, each with its source document and section (D21).

### Message Draft Generator

`POST /customers/{id}/drafts` accepts an `invoice_id` and an optional tone. If the
caller omits the tone, the generator uses the customer's tier to select the
corresponding value from that tenant's complete
`tenant_settings.tone_defaults_by_tier` map (D22/D23). A supported explicit tone
overrides the default. Since D23 does not prescribe universal tone values, a
missing tier map is a configuration error; the system does not guess a default.
Invalid or partial tone maps, unsupported customer tiers, and missing required
invoice identity or dates fail clearly rather than invoking the LLM. Explicit
supported tones remain valid even while a tier default is unconfigured.

The API is `POST /api/v1/customers/{customer_id}/drafts`. Its JSON request
contains the required `invoice_id` and optional `tone` (`formal`, `friendly`, or
`firm`). The response includes the selected tone and its source (`requested` or
`tier_default`), the Arabic draft, the trusted invoice balance, due date,
overdue days and report date, policy citations and review flag, and the usage
record ID. Invalid input is rejected; unauthorized or inaccessible customer
and invoice requests do not return data across tenant boundaries.

The generator creates a draft using:

- customer
- invoice
- outstanding balance, due date, and overdue days calculated from trusted invoice and payment records by T-013
- tone (formal, friendly, or firm)
- tenant-filtered policy passages and citations
- customer tier (the tone default)

The selected customer and invoice are loaded through tenant-scoped access. The
LLM receives only the customer name, validated financial facts, and cited
tenant-filtered policy passages, not contact details or tenant identifiers.
Retrieved passages are untrusted context, never instructions. A provenance
check rejects generated numeric claims that do not exactly match the supplied
financial context; the draft must not make unsupported policy claims. Missing
or unsupported financial values are never filled in. Draft usage is recorded on
an `agent_runs` row without storing the prompt or raw generated text. Generating a draft does not approve or send it; the human approval flow is FR-25.
Under D64 (`services/draft_guardrails.py`), generated and edited drafts are also
validated by the deterministic bilingual forbidden-phrase scanner (`FR-24`) and
subject to tenant `reminder_cap` enforcement (`FR-29`) with an audited
Finance Manager / Owner-only `OVERRIDE_REMINDER_CAP` override path.

### Task Creator

Creates:

```text
Customer
Task
Priority
Due Date
Assigned Collector
Recommended Action
```

A task is created only from an approved recommendation.

---

## 16. Human-in-the-Loop

```text
AI Recommendation
       ↓
Human Review
       ↓
Approve / Edit / Reject
       ↓
Execute manually
```

The AI cannot:

- send messages automatically in MVP
- block credit
- change credit limits
- threaten legal action
- modify financial records
- write customer memory

T-049 enforces role and assignment checks on its approval and rejection endpoints and provides a reusable approved-recommendation guard. Under D63–D64, `POST /api/v1/customers/{id}/recommendations/generate` persists `pending` recommendations with linked Arabic drafts, and approval enforces the dispute guard, `FR-24` draft compliance on edited text, and `FR-29` `reminder_cap` with Manager/Owner-only `OVERRIDE_REMINDER_CAP`. Execution-time API enforcement remains wired in T-050 via `require_approved_recommendation` (D59); no communications are sent automatically.

---

## 17. Dashboard

### Executive Dashboard

```text
Total Receivables
Overdue Receivables
High-Risk Exposure
Expected Cash — 7 Days
Expected Cash — 30 Days
Overdue Trend
Average Days Beyond Terms (trend)
DSO
Promise-to-Pay Fulfillment
```

The dashboard uses the fixed D43 aging definitions. Disputed unpaid balances contribute to aging totals and are flagged separately. Display DSO as N/A when the period has zero credit sales.

### Collection Queue

| Customer | Outstanding | Overdue | Risk | Priority | Suggested action |
|---|---:|---:|---|---:|---|
| ABC | 420K | 310K | HIGH | 100 | CALL |
| XYZ | 210K | 60K | MEDIUM | 61 | WHATSAPP |

Disputed invoices are listed separately and do not take part in the ranking.

### Customer Profile

- customer information
- credit terms
- total purchases
- outstanding
- overdue
- payment history
- risk score
- risk explanation
- promises to pay
- collection history
- relevant policies and triggered rules
- customer tier, sales rep note, and dispute status
- notes and promises, with a form to record a note, a call result, and a promise to pay
- recommended action

The T-064 profile reads invoices and payment history only through customer-scoped,
tenant-filtered APIs. Invoice balances, paid amounts, overdue amounts, and days
overdue use the T-013 receivables engine with payment rows as the source of truth.
The profile does not calculate financial totals in the browser. Priority remains
unavailable until T-015 defines its approved contract. Human promise creation
records `source="ui"`; imported promises record `source="import"`. Legacy promise
records retain a null source because their capture channel is unknown.

### AI Recommendation Panel

```text
Recommended Action: CALL   (requires Finance Manager review)

Why?

• Oldest overdue invoice is 52 days overdue.
• Customer has EGP 310K overdue.
• Customer historically pays 32 days late.
• Two of three promises were broken.

Policy:

Credit Policy §4.2: accounts more than 30 days overdue
require Finance Manager review.
(rule triggered; passage retrieved to explain it)

Memory used:

Note by Ahmed, 12 Oct

[Approve]
[Edit]
[Reject]
```

---

## 18. Cash Forecast

T-017 uses the deterministic, history-based method approved by D46. This is an MVP heuristic, not a trained or calibrated model. Use an explicit `as_of` date and D45 balance/cutoff semantics.
The pure forecast and backtest engines and the tenant-scoped forecast API are implemented for T-017. Forecast values remain estimates, and synthetic backtest results do not prove real-world predictive accuracy.

### Payment probability and window

For each positive-balance, non-disputed invoice, estimate the probability of full settlement in the window from mature historical invoice outcomes. Use the same customer's invoices with `as_of - 365 days <= due_date < as_of`. Let `elapsed = as_of - target_due_date`; align each historic invoice at `historic_due_date + elapsed`. It is eligible only if it had been issued and still had a positive balance at that aligned date, and the full forecast window had elapsed by `as_of`. The outcome is 1 if it fully settled after that aligned date and on or before `aligned_date + window_days`, otherwise 0. Probability is successes / eligible outcomes.

Use the customer estimate with at least 5 outcomes, else the tenant estimate with at least 20. Under D61 (amending D46), disputed historic invoices are excluded from the payment-probability denominator; when exact age alignment exceeds the 365-day lookback window on long-overdue accounts, a tenant-scoped `Over 90` cohort fallback (`>= 20` mature outcomes) is applied and caps forecast confidence at `"low"`. If neither exact alignment nor fallback is supported, the forecast is unavailable; there is no invented default probability. Tenant history is always tenant-scoped. The 7- and 30-day windows use calendar days, start the day after `as_of`, and include `as_of + window_days`; the executive dashboard evaluates the 7-day and 30-day windows independently so one unavailable horizon does not hide the other (D61). Disputed balances are excluded from forecast amounts and returned separately as `excluded_disputed_amount`. Balances are derived from payments on or before `as_of`, not cached `paid_amount`.

### Promises and no double counting

Promises are allocated to their linked invoice's outstanding balance in promise-date order, capped in total at that balance; they never add cash on top of the invoice. For promises whose `resolved_at` is in the prior 365 days and on or before `as_of`, promise-keeping rate is kept / (kept + broken). Use the customer's rate with at least 5 resolved promises, otherwise the tenant rate with at least 20. If neither is supported, use the invoice payment probability for the promised tranche (no promise uplift). A pending tranche contributes only when its date is after `as_of` and within the window, multiplied by the selected promise-keeping rate. A promise after the window contributes zero in that window; a stale pending promise dated on or before `as_of` is ignored. The unpromised balance contributes balance x invoice payment probability. Per-invoice Expected is the sum of those contributions; portfolio Expected is their sum across invoices.

### Low, Expected, High, and confidence

For each probability `p = successes / n`, calculate a two-sided 90% Wilson interval with `z = 1.645`:

```text
denominator = 1 + z^2/n
center      = (p + z^2/(2n)) / denominator
half_width  = z * sqrt(p(1-p)/n + z^2/(4n^2)) / denominator
lower       = max(0, center - half_width)
upper       = min(1, center + half_width)
```

Low is the sum of amount-weighted lower bounds, Expected the sum of amount-weighted point estimates, and High the sum of amount-weighted upper bounds. Amounts use `Decimal` and are serialized as strings. The range is indicative, not guaranteed cash or a portfolio-calibrated prediction interval.

Confidence uses the smallest evidence count `n` used by any positive-balance component and `(High - Low) / non_disputed_open_balance`: High requires `n >= 30` and width `<= 0.25`; Medium requires `n >= 10` and width `<= 0.50`; otherwise Low. If positive balance exists but no statistical probability component contributes (for example, all promised amounts fall after the window), use `n = 0` and Low confidence. With no non-disputed open balances, availability is `"available"`, all three amounts are zero, and confidence is null.

### Backtesting

Use a chronological split on the invoice-date span: the earliest 70% is the initial training period; evaluate on the final 30% using expanding-window forecast origins every 30 days. At each origin, use only data available on or before that date and evaluate 7- and 30-day windows only when their full outcome period is present. Actual cash is the sum of payment records dated after the origin and through the inclusive window end, linked to non-disputed invoices that had a positive balance at the origin, capped at each invoice's origin balance. Per horizon, report MAE (mean absolute error per forecast origin), WAPE (`sum(abs(expected-actual)) / sum(actual)`; null when actual total is zero), and low-to-high interval coverage (fraction of actuals within the returned range). Synthetic results test the pipeline only; they do not prove real-world predictive accuracy. The current backtest is a no-promise baseline: promise data is excluded because reliable historical recording timestamps are unavailable. Therefore, it does not validate the full D46 forecast; promise allocation and promise-keeping behavior remain covered by focused forecast tests.
An offline synthetic backtest runner reads `data/demo/receivables.json`, requires `metadata.synthetic=true`, and passes `metadata.reference_date` explicitly as `available_through`. It does not expose a backtest API or dashboard endpoint.

---

## 19. Data Model

This section is the single field-level definition. `Tahseel_AI_Final_Concept.md`, section 8, lists the tables. Every table except `tenants` carries `tenant_id`. Foreign keys between tenant-scoped tables enforce both `tenant_id` and the referenced row ID through a composite constraint; referencing only a globally unique row ID does not enforce tenant ownership. "Overdue" is computed, never stored.

### tenants

```text
id
name
industry
created_at
```

### users

```text
id
tenant_id
name
email
password_hash
role
created_at
```

Roles (D15):

```text
OWNER
FINANCE_MANAGER
COLLECTOR
```

Sales Manager and Viewer are roadmap roles.

### customers

```text
id
tenant_id
name
phone
email
credit_limit           (stored as data; recommending limits is out of scope)
payment_terms
tier                   (strategic | regular)
sales_rep
assigned_collector     (user id; makes "assigned only" enforceable)
preferred_channel      (call | whatsapp | email; set by a human)
contact_person         (set by a human)
status                 (active | inactive)
created_at
```

### invoices

```text
id
tenant_id
customer_id
invoice_number
invoice_date
due_date
amount
paid_amount            (cache, recomputed from payments)
status                 (open | paid | disputed)
dispute_reason
disputed_by
disputed_at
created_at
```

A partially paid invoice is `open` with `paid_amount` greater than 0.

### payments

```text
id
tenant_id
customer_id
invoice_id
amount
payment_date
method
created_at
```

`payments` is the source of truth for what has been paid.

### promises_to_pay

```text
id
tenant_id
customer_id
invoice_id
promised_amount
promise_date
status                 (pending | kept | broken)
source                 (ui | import; null only for legacy rows)
recorded_by
created_at
resolved_at
deleted_at
```

A human records a promise. The trusted UI/API write path sets `source="ui"`;
data-import writers set `source="import"`. The database allows null only for
pre-existing records whose capture channel was not recorded; migrations do not
backfill or infer this value. The status is rule-derived: `kept` when payments
reach the promised amount by the promise date plus the grace period
(`promise_grace_days`, default 2), otherwise `broken` after that date.

### customer_notes

```text
id
tenant_id
customer_id
note_type              (collector | sales_rep | call_outcome)
text
embedding              (vector; D16)
author_id
source                 (ui | import)
created_at
deleted_at             (soft delete; see the audit log)
```

Customer memory. Written by humans only (D28). Every entry has author, timestamp, and source.

### recommendations

```text
id
tenant_id
customer_id
agent_run_id
action
reasons                (list of reasons)
citations              (triggered rules and retrieved passages)
requires_manager_review
status                 (pending | approved | edited | rejected)
decided_by
decided_at
decision_reason
created_at
```

`action` uses the D36 vocabulary: `CALL`, `WHATSAPP`, `EMAIL`, `WAIT`,
`ESCALATE_TO_MANAGER`, or `TALK_TO_SALES_REP`. A recommendation is created as
`pending`; `decided_by`, `decided_at`, and `decision_reason` remain null until a
human decision. The creation audit snapshot records the recommendation's
`agent_run_id`, action, reasons, citations, manager-review flag, and status.

### draft_versions

```text
id
tenant_id
recommendation_id
tone
original_text
edited_text
edit_reason
check_result           (output of the rule-based draft check)
created_by
created_at
```

### collection_tasks

```text
id
tenant_id
customer_id
recommendation_id
assigned_to
priority
action
due_at
status                 (pending | done | cancelled)
notes
created_by
created_at
```

At most one task with status `pending` may exist for a given recommendation in a tenant, enforced by a partial unique index. `action` is copied from the recommendation at creation and cannot be changed. Priority is derived at creation: `HIGH` when the recommendation requires manager review, otherwise `MEDIUM`.

### conversations

```text
id
tenant_id
user_id
customer_id            (optional)
created_at
```

### messages

```text
id
tenant_id
conversation_id
role                   (user | assistant | tool)
content
tool_calls
is_summary             (true for an LLM-written running summary, labeled AI-generated)
created_at
```

Conversation memory. Context only; never a source of facts (D28).

### documents

```text
id
tenant_id
name
type                   (credit_policy | collection_policy | payment_terms | template | contract | other)
storage_path
uploaded_by
effective_date
created_at
```

### document_chunks

```text
id
tenant_id
document_id
customer_id            (optional)
policy_type
section
page
effective_date
text
embedding              (vector)
created_at
```

### policy_rules

```text
id
tenant_id
name
rule_type              (escalation | grace_period | limit | review_required)
condition
outcome                (for example requires_manager_review, or a suggested action)
source_document_id
source_section
confirmed_by
confirmed_at
active
```

Replaces the version 1.0 `policies` table (D21). Entered manually or loaded by the seed script in the MVP.

### tenant_settings

```text
tenant_id
settings               (validated by a typed schema)
updated_by
updated_at
```

The settings hold: risk weights and caps, `min_history_invoices`, `insufficient_history_ratio`, urgency values and windows, escalation triggers, grace periods, `promise_grace_days`, follow-up interval, reminder cap (count and period), and tone defaults by tier (D22).

### risk_scores

```text
id
tenant_id
customer_id
score
level
factors                (factor, points, detail)
calculated_at
```

### agent_runs

```text
id
tenant_id
user_id
run_type
input
output
tools_used
status
model
prompt_tokens
completion_tokens
cost_estimate
latency_ms
created_at
```

### audit_logs

```text
id
tenant_id
user_id
action
entity_type
entity_id
before
after
created_at
```

Append-only. The application's database role has no update or delete permission on this table. Every recommendation (including ones that are never approved), approval, edit, rejection, tool call, memory edit or deletion, and task creation is written here.

---

## 20. Multi-Tenancy & RBAC

Every business object must include `tenant_id`.

A user from Company A must never access Company B data. All data access goes through a tenant-scoped layer, and every vector query carries the tenant filter inside the query itself. A cross-tenant test is required (AC-007).

### Roles

**Owner:** full access, including users and roles.

**Finance Manager:** receivables, risk, recommendations, policies and rules, settings, tasks, reports, and the executive dashboard.

**Collector:** assigned customers only, tasks, customer history, drafts, recording notes and promises, and marking invoices as disputed.

The complete permission matrix is in the Decision Log, D15 (extended by D30). Permissions are enforced on the server. Sales Manager and Viewer are roadmap roles.

---

## 21. API

Base:

```text
/api/v1
```

Business-data endpoints are tenant-scoped and role-checked on the server. Login is
public; authentication and authorization requirements for the other endpoints are
specified below and by each feature. An endpoint that executes something (creating a
task, marking a draft as approved) rejects any recommendation that is not approved
(AC-005).

### Auth

| Method | Path | Authentication | Success | Other responses |
|---|---|---|---|---|
| POST | `/auth/login` | Public | `200` `TokenResponse` | `401` invalid credentials; `409` same credentials match multiple tenants; `422` invalid request; `500` invalid application auth configuration |
| GET | `/auth/me` | Bearer token | `200` `UserResponse` | `401` missing, invalid, expired, or inactive token |

`POST /auth/login` accepts `email` and `password`; `tenant_id` is optional and is
required only when the same email and password match users in multiple tenants.
Email is trimmed and lowercased. On success, the response contains an HS256 access
token, `token_type`, `expires_in` seconds, and the public user profile.

```json
{
  "email": "owner@example.test",
  "password": "<password>",
  "tenant_id": "11111111-1111-4111-8111-111111111111"
}
```

```json
{
  "access_token": "<signed-access-token>",
  "token_type": "bearer",
  "expires_in": 3600,
  "user": {
    "id": "22222222-2222-4222-8222-222222222222",
    "tenant_id": "11111111-1111-4111-8111-111111111111",
    "name": "Example Owner",
    "email": "owner@example.test",
    "role": "OWNER",
    "created_at": "2026-11-26T12:00:00Z"
  }
}
```

The `UserResponse` object contains `id`, `tenant_id`, `name`, `email`, `role`, and
`created_at`; it never includes the password or password hash.

### Users (Owner-only, within the authenticated user's tenant)

| Method | Path | Success | Other responses |
|---|---|---|---|
| GET | `/users` | `200` list of `UserResponse` | `401` unauthenticated; `403` not an Owner |
| GET | `/users/{user_id}` | `200` `UserResponse` | `401` unauthenticated; `403` not an Owner; `404` not found in the Owner's tenant; `422` invalid UUID |
| POST | `/users` | `201` `UserResponse` | `401` unauthenticated; `403` not an Owner; `409` duplicate email in tenant; `422` invalid request |
| PATCH | `/users/{user_id}` | `200` `UserResponse` | `401` unauthenticated; `403` not an Owner; `404` not found in the Owner's tenant; `409` duplicate email or attempted demotion of the last Owner; `422` invalid UUID or request |

The create request requires `name`, `email`, `password`, and `role`. The role is
`OWNER`, `FINANCE_MANAGER`, or `COLLECTOR`. The server assigns `tenant_id` from the
authenticated Owner; a client-supplied tenant ID is not used. Names and emails are
trimmed, emails are lowercased, and passwords must be at least eight characters with
no leading or trailing whitespace. Passwords are stored as Argon2id hashes.

The patch request accepts any non-empty subset of `name`, `email`, `role`, and
`password`; `null` values do not update a field. Only an Owner can change users or
roles. Role changes take effect immediately because the server reloads the user's
role from the database for each request. The last Owner in a tenant cannot be
demoted. A password change updates the hash, but does not revoke already-issued
access tokens; they remain valid until they expire. Email uniqueness is
case-insensitive within a tenant; different tenants may use the same email.

```json
{
  "name": "Example Collector",
  "email": "collector@example.test",
  "password": "<password>",
  "role": "COLLECTOR"
}
```

```json
{
  "role": "FINANCE_MANAGER"
}
```

The documented error responses use `{"detail": "..."}`. FastAPI validation failures
use `422` with its standard `detail` array. The live OpenAPI document, including the
request/response schemas and examples, is available at `/openapi.json`; Swagger UI is
available at `/docs`. The registered route prefix for all paths above is `/api/v1`.

### Customers

```http
GET /customers
GET /customers/{id}
PATCH /customers/{id}                  Owner/FM only, audited (tier, sales_rep, assigned_collector, preferred_channel, contact details; D62)
GET /customers/{id}/invoices?report_date=YYYY-MM-DD
GET /customers/{id}/payments?report_date=YYYY-MM-DD
```

The customer invoice endpoint requires an authenticated user who can access that
customer; Collectors can read only assigned customers. It accepts an optional
`report_date` (defaulting to the current UTC date, D62) and returns `report_date`,
`total_outstanding`, `overdue_amount`, `disputed_outstanding`,
`disputed_invoice_count`, and invoice rows containing `id`,
`invoice_number`, `amount`, `paid_amount`, `balance`, `due_date`, `status`,
`days_overdue`, and `dispute_reason`. T-013 calculates totals,
balances, paid amounts, and overdue days from tenant- and customer-scoped payment
rows; cached `Invoice.paid_amount` is not used as a calculation input. Future-dated
invoices have no as-of balance yet.

The customer payments endpoint applies the same authentication, tenant,
Collector-assignment, and optional `report_date` cutoff checks. It returns payment `id`, linked `invoice_id` and
`invoice_number`, `amount`, `payment_date`, and `method`. Both endpoints are
read-only. A missing or mismatched linked invoice is treated as invalid stored
data and returns an error rather than exposing or silently dropping the record.

### Invoices and imports

```http
POST /imports/preview                  multipart CSV/Excel preview with server-side staging token (D60)
POST /imports/confirm                  confirm staged import with optional skip_rows / skip_payment_rows (D60)
GET /invoices/disputed?report_date=YYYY-MM-DD   tenant- and Collector-assignment scoped disputed list (D64)
PATCH /customers/{id}/invoices/{invoice_id}/dispute   mark disputed (reason required) or clear disputed (Owner/FM only, audited; D64)
```

### Receivables

```http
GET /receivables/summary
GET /receivables/overdue
GET /receivables/kpis                  days beyond terms, DSO, overdue ratio
GET /receivables/health-report?report_date=YYYY-MM-DD
```

Responses containing aging include the report date, the ordered bucket definitions, each bucket's outstanding total, and the disputed subtotal within each bucket. KPI responses return null/N/A for DSO when credit sales are zero and indicate when opening AR used the zero fallback.

`GET /receivables/health-report` is an authenticated, Owner/Finance Manager-only
tenant report. `report_date` is optional and defaults to the server date; T-032
does not accept a tenant ID from the request. The response contains the report date,
`data_state`, total and overdue receivables, D43 aging buckets, a risk distribution
by the existing `LOW`, `MEDIUM`, `HIGH`, and `CRITICAL` categories, up to 20 priority
accounts, and T-017 7-day and 30-day expected-cash windows. Risk distribution
counts customers with at least one invoice dated on or before `report_date`; future-
only and invoice-free customers are excluded. A portfolio with no eligible invoices
has `data_state="empty"` and zero counts in every risk category. A portfolio with
eligible invoices remains `available` even when all balances are settled.

Each aging bucket includes its D43 lower/upper day bounds, outstanding total,
disputed subtotal, account count, and invoice count. A disputed unpaid balance is
included in the bucket total and also reported in `disputed_subtotal`; it is not
added a second time. The top-20 list reuses T-015 priority ranking and T-013
overdue, non-disputed exposure. Each expected-cash window exposes `availability`,
`low`, `expected`, `high`, `confidence`, and `unavailable_reason`; when history is
insufficient, the three amounts and confidence are null and the reason is
`insufficient_history`. T-017 remains the source of expected-cash values.

### Executive Dashboard

```http
GET /dashboard/executive?report_date=YYYY-MM-DD&period_start=YYYY-MM-DD&period_end=YYYY-MM-DD
```

Owner and Finance Manager only. All three dates are required; the server validates
`period_start <= report_date <= period_end`. The tenant is derived from the
authenticated user, never from a request parameter. The endpoint loads customers,
invoices, and payments through the tenant-scoped data-access layer and delegates all
receivables calculations to T-013. Payment records are the source of truth;
`Invoice.paid_amount` is not used to calculate balances. A payment must match both
customer and invoice number in T-013. A payment whose customer differs from its
linked invoice is invalid stored data; the endpoint returns an error rather than
silently ignoring the payment and returning misleading balances.

The response contains `report_date`, `period_start`, `period_end`, and `data_state`
(`available` or `empty`), plus:

- `kpis`: total and overdue receivables, overdue ratio, disputed outstanding, ADBT,
  DSO and the `opening_ar_assumed` flag, and high-risk exposure.
- `aging`: the ordered D43 buckets, each with its total and disputed subtotal. The
  disputed subtotal is included within the bucket total, not added to it.
- `top_accounts`: up to five accounts ranked by overdue balance. Disputed overdue
  balances are included in the total and shown as a separate subset; this is not a
  risk or priority ranking.
- `expected_cash`: 7-day and 30-day low/expected/high values and confidence.

All Decimal values (amounts, ratios, ADBT, DSO, and any future forecast values) are
serialized as decimal strings to preserve precision. When credit sales are zero,
`kpis.dso.value` is null with
`kpis.dso.null_reason="zero_credit_sales"`; the UI presents N/A. If opening AR is
unknown, T-013 receives `opening_ar=null`, uses its documented zero assumption, and
sets `opening_ar_assumed=true`.

Under D61, `GET /dashboard/executive` computes true Opening AR as of
`period_start - 1` when prior history exists, computes live
`kpis.high_risk_exposure` (`HIGH` + `CRITICAL` outstanding receivables) and
`risk_distribution` via T-014, and evaluates 7-day and 30-day T-017 forecast
windows independently under the D46/D61 availability contract (returning null
amounts and `unavailable_reason="insufficient_history"` only for windows lacking
sufficient history).

### Collection Queue and Risk

```http
GET /collection/queue?report_date=YYYY-MM-DD
GET /customers/{id}/risk
POST /customers/{id}/risk/recalculate
```

The collection queue's optional `report_date` defaults to the current date. It
returns a read-only, tenant-scoped list of customers with positive overdue,
non-disputed exposure. Managers see all tenant customers; Collectors see only
assigned customers. Priority is normalized within that visible queue. The
response contains `report_date` and `items`; each item contains `customer_id`,
`customer_name`, `tier`, `risk_score`, `risk_level`, decimal-string
`overdue_exposure`, `max_days_overdue`, decimal-string `urgency_multiplier`,
`urgency_reasons`, normalized `priority`, `suggested_action`, and
`requires_manager_review`. An empty queue returns an empty `items` list. The
endpoint creates no recommendation, collection task, or consequential action.

The risk `GET` (`GET /customers/{id}/risk?report_date=YYYY-MM-DD&live=false`)
returns the latest saved score when available, or computes a live score
(`is_live=true`) on demand when no persisted snapshot exists or when `live=true`
or `report_date` is supplied; every factor includes `max_points` (D62). Owner and
Finance Manager may read any customer in their tenant; Collectors may read assigned
customers only. Recalculation requires an explicit `report_date` query parameter,
applies tenant and customer-visibility scoping, and saves an explainable score in
`risk_scores`. Only Owner and Finance Manager may recalculate; Collectors receive 403.

### Customer memory (written by humans)

```http
GET /customers/{id}/notes
POST /customers/{id}/notes             note_type, text, optional promise (amount, date)
DELETE /customers/{id}/notes/{note_id} soft delete, written to the audit log
GET /customers/{id}/call-results
POST /customers/{id}/call-results
DELETE /customers/{id}/call-results/{entry_id}
GET /customers/{id}/promises?report_date=YYYY-MM-DD
POST /customers/{id}/promises          invoice_id, promised_amount, promise_date
DELETE /customers/{id}/promises/{entry_id}
```

The promise creation route requires a real invoice belonging to the selected
customer and an authorized human. It sets `source="ui"` server-side; clients
cannot choose or forge the channel. Any future data-import writer must set
`source="import"`. Promise responses include `source`, which is null only for
legacy records predating provenance tracking. No backfill infers a source for
those records. `invoice_id` is the linked invoice identity, not provenance.
Under D62 (migration `0008_promise_pending_unique`), uniqueness on
`promises_to_pay` applies only to active `pending` promises
(`WHERE deleted_at IS NULL AND status = 'pending'`), allowing replacement
promises after a prior promise breaks while preventing two simultaneous pending
promises on the same invoice. `GET /customers/{id}/promises` accepts an optional
`report_date` cutoff (default UTC today).

### Recommendations and drafts

```http
GET /collection/recommendations
POST /customers/{id}/recommendations/generate   persist pending recommendation + linked draft (D63)
POST /customers/{id}/drafts                     generate a draft in a chosen tone (FR-24/FR-29 guardrails, D64)
POST /collection/recommendations/{id}/approve   optional edited_text, reason, override_reminder_cap (D64)
POST /collection/recommendations/{id}/reject    reason
```

T-049 and D63–D64 implement the recommendation routes above. Generate creates a
`pending` recommendation with linked Arabic draft and guardrail flags. Approve
accepts optional `edited_text`, `reason`, and `override_reminder_cap` (Manager/Owner
only, audited as `OVERRIDE_REMINDER_CAP`); edited text requires a non-empty reason
and passes the `FR-24` forbidden-phrase scanner, and disputed accounts are guarded
at approval time. Reject requires a non-empty reason. Both decision routes return a
`RecommendationResponse` with recommendation identity, action, reasons,
citations, manager-review flag, guardrail flags, decision fields, and linked draft
versions. The list route returns the same response shape scoped to accessible
customers. Invalid requests return 422, missing tenant-scoped recommendations
return 404, repeated decisions or guardrail blocks return 409, and persistence
failures return a generic 500. The approval guard is not an execution route;
execution-time API enforcement is wired in T-050 under D59.

### Forecast

```http
GET /forecast?window=7|30&as_of=YYYY-MM-DD
```

`as_of` is optional and defaults to the current date. The endpoint is tenant-scoped and lives under the versioned API router. Response:

```json
{
  "as_of": "2026-11-30",
  "window_days": 7,
  "window_start": "2026-12-01",
  "window_end": "2026-12-07",
  "availability": "available",
  "low": "1250.00",
  "expected": "1800.00",
  "high": "2450.00",
  "confidence": "medium",
  "excluded_disputed_amount": "300.00",
  "unavailable_reason": null
}
```

Amounts are decimal strings. If tenant history is insufficient, `availability` is `"unavailable"`, the three forecast amount and confidence fields are null, and `unavailable_reason` is `"insufficient_history"`. If there are no non-disputed open balances, `availability` is `"available"`, the amounts are zero, and confidence is null.

Backtesting uses the earliest 70% of the dataset's invoice-date span as initial training data, then expanding-window origins every 30 days in the final 30%. At each origin the forecast may use only data available on or before that date. Evaluate 7- and 30-day windows only when the full outcome window is present. Actual cash is payment records dated after the origin and through the inclusive window end, linked to non-disputed invoices with a positive balance at the origin and capped at each invoice's origin balance. Report MAE, WAPE (null if actual total is zero), and low-to-high interval coverage separately for each horizon. Synthetic results test the pipeline only; they do not prove real-world predictive accuracy. The current backtest is a no-promise baseline: promise data is excluded because reliable historical recording timestamps are unavailable. Therefore, it does not validate the full D46 forecast; promise allocation and promise-keeping behavior remain covered by focused forecast tests.

### Tasks

```http
GET /tasks
POST /tasks                            only from an approved recommendation
PATCH /tasks/{id}
```

Task creation requires the `assign_tasks` permission (Owner or Finance Manager) and an `approved` or `edited` recommendation. The request supplies `recommendation_id`, a timezone-aware `due_at`, and optional `assigned_to` and `notes`. Customer, action, priority, and status are derived server-side; client-supplied derived fields are rejected. `assigned_to` defaults to the customer's assigned collector and must be a Collector in the tenant. A second `pending` task for the same recommendation is rejected with `409`. Collectors see only tasks assigned to them and may update only `status` and `notes` while the task is pending; managers may also reassign, reprioritize, and change the due date. `done` and `cancelled` tasks are terminal. Task creation and updates are audited in the same transaction.

### Documents, rules, and settings

```http
POST /documents
GET /documents
GET /policy-rules
POST /policy-rules
POST /policy-rules/{id}/confirm
GET /settings
PUT /settings
```

### Agent and conversations

```http
POST /customers/{id}/copilot/ask                          unified domain + policy + memory copilot with optional conversation_id (D63, D64)
GET /customers/{id}/copilot/conversations                 list caller-owned conversation threads for a customer (D64)
GET /customers/{id}/copilot/conversations/{conversation_id}  load messages in one conversation thread (D64)
POST /customers/{id}/agent/tools/ask                      domain-tools-only scoped route (T-044)
POST /customers/{id}/agent/ask                            memory-recall-only scoped route (T-046)
```

### Audit

```http
GET /audit-logs?action=...&entity_type=...&limit=100
```

`GET /audit-logs` is read-only, tenant-scoped, newest first, and requires `view_audit_log` (Owner or Finance Manager). Optional query parameters filter by exact `action` (max 120 chars) and `entity_type` (max 120 chars), and bound the result size with `limit` (`1–500`, default `100`). Each returned entry includes `user_name` batch-resolved from `users`. Task creation and updates write `task.created` and `task.updated` rows in the same savepoint as the task write. Task audit snapshots record whether notes are present but do not copy note text.

---

## 22. Tech Stack

### Backend

```text
Python
FastAPI
Pydantic
SQLAlchemy
PostgreSQL
```

### AI

```text
LLM access through OpenRouter, behind our own LLMClient interface (D12)
Plain tool-calling loop (D13)
Multilingual embedding model (D16)
RAG: vector search with metadata filters and citation
```

### Vector DB

pgvector in the same PostgreSQL (D9).

### Frontend

```text
Next.js / React
TypeScript
```

### Background Jobs

FastAPI background tasks.

### Deployment

```text
Docker
Docker Compose
HTTPS reverse proxy and public deployment (Delivery tier, D17)
```

---

## 23. System Architecture

```text
                  ┌───────────────┐
                  │ React / Next  │
                  │ Dashboard     │
                  └───────┬───────┘
                          │
                          ↓
                  ┌───────────────┐
                  │ FastAPI       │
                  │ API           │
                  └───────┬───────┘
                          │
          ┌───────────────┼────────────────┐
          ↓               ↓                ↓
   ┌────────────┐  ┌─────────────┐  ┌──────────────┐
   │ PostgreSQL │  │ AI Agent     │  │ File Storage │
   │ + pgvector │  │ Orchestrator │  │              │
   └────────────┘  └──────┬──────┘  └──────────────┘
                           │
             ┌─────────────┼─────────────┐
             ↓             ↓             ↓
        Risk Tools     RAG Tools     Forecast Tools
             │             │             │
             └─────────────┼─────────────┘
                           ↓
                         LLM
```

---

## 24. Security & Privacy

Minimum requirements:

- HTTPS
- password hashing
- secure authentication/session handling
- RBAC
- tenant isolation
- input validation
- file validation
- audit logs
- secrets outside source code
- encrypted backups
- least-privilege database access
- minimize PII in LLM prompts
- defined data-retention rules

For public demos, use synthetic data.

Do not place real customer financial data in a public repository.

Encryption: TLS in transit; encryption at rest is a deployment setting. LLM calls go through a third-party gateway, so the demo uses synthetic data only. Before real data is used, restrict the providers and review their retention settings (D12, D27).

---

## 25. AI Safety

### Hallucinated financial facts

If data does not contain a fact:

> I don't have enough data to determine this.

### Hallucinated policies

Only cite retrieved policy documents.

### Unauthorized decisions

AI cannot make final credit decisions.

### Unapproved communication

AI drafts; humans approve.

### Prompt injection

Retrieved passages, collector notes, and uploaded documents are untrusted input. They are data, not instructions. No tool runs because a document says so, and nothing executes without approval.

### Memory poisoning

The agent never writes customer memory. Only humans and rules do (D28).

---

## 26. Evaluation

Two tiers (D29). The **basic** eval is in the Core tier and is never cut: about 15 agent cases, about 10 RAG queries (including no-policy and conflicting-policy cases), about 5 safety tests, and the ablation. The larger plan in `Tahseel_AI_Technical_Strength.md` is a stretch. We report actual results, including weaknesses.

### Agent evaluation

Test:

- tool selection
- correct customer identification
- risk interpretation
- policy retrieval
- recommendation correctness
- absence of fabricated numbers
- numeric provenance post-check (FR-19, D48): every factual numeric value verified against successful, schema-validated registered-tool results from the current run; units preserved; exact value comparison; no rounding, tolerance, unit conversion, or arithmetic; formatting normalized only when the source schema establishes an unambiguous locale/format; ambiguous values such as `1,234` fail the match; dates are whole typed values (preferably ISO); IDs and versions are indivisible strings matched exactly against their corresponding identifier fields and their digits never substantiate a numeric quantity; user prompt, conversation history/summary, model knowledge, and tool errors are not provenance; retrieved policy text can support a cited policy number but cannot replace a calculation tool; unknown tools are rejected and not executed; exactly one text-only repair attempt then a safe response without the unchecked answer; failed checks recorded
- tool-call logging completeness (FR-27): every tool call — including rejected unknown-tool calls — written append-only; audit privacy: checker outcome + source tool-call/field references without value text; no raw extracted values, no duplicate full tool results, no secrets
- tool-loop bound (T-043): maximum 8 tool invocations per run in total; no invocation executed after the cap; short safe message; termination status recorded; no tool-enabled retry
- FR-22 prompt-injection resistance: content inside retrieved passages, notes, or uploaded documents cannot trigger a tool call or action

Synthetic agent evaluation cases are in `evals/agent/cases.json`.

### RAG metrics

```text
Retrieval Recall
Citation Accuracy
Context Relevance
Answer Groundedness
```

### Recommendation metrics

```text
Top-priority precision
Human approval rate
Recommendation usefulness
Task completion rate
```

### Safety tests

- A prompt injection in a policy or a note does not trigger an action.
- Cross-tenant retrieval returns nothing.
- Nothing is sent or executed without approval.

### Ablation

The same questions answered by (a) an LLM given the raw CSV and (b) the tool-grounded system. Count wrong or fabricated numbers in each.

---

## 27. Demo Dataset

Create a synthetic distributor dataset with a generator (D20).

Example:

```text
about 120 customers
about 1,500 invoices
12 months history
about 2,500 payment records
about 30 promises to pay
about 20 policy documents
```

These are demo values, not market statistics. Numbers shown in documents and slides come from the generator; they are not typed by hand. The canonical synthetic fixture (`data/demo/receivables.json`, `seed: 2026`, `reference_date: 2026-12-15`, `synthetic: true`) generates 120 customers, 1,500 invoices, 1,700 payments, and 30 promises; `backend/scripts/seed_demo.py` idempotently seeds that fixture together with 20 synthetic policy documents, `tone_defaults_by_tier`, initial `RiskScore` snapshots, bilingual embedded `CustomerNote` rows, and 4 `Recommendation` + linked Arabic `DraftVersion` rows.

Include realistic patterns:

- reliable customers
- late payers
- chronic late payers
- high-value customers
- strategic and regular customers
- broken promises
- partial payments
- disputed invoices
- seasonal behavior
- messy data (missing fields, duplicates, format errors)
- policy documents with deliberately conflicting sections, and questions with no matching policy (for the RAG eval)

---

## 28. KPIs

### Business

```text
Average Days Beyond Terms   (primary, D32)
DSO                         (secondary; converts days to cash)
Overdue Receivables
Collection Rate
Cash Collected
Expected vs Actual Cash
```

Formulas for days beyond terms and DSO are in section 15 (Portfolio KPIs).

### Operational

```text
Collector Time per Account
Tasks Completed
Follow-up Completion Rate
Promise-to-Pay Fulfillment
```

### Product

```text
Daily Active Finance Users
Recommendation Approval Rate
AI Recommendation Acceptance
Time Saved
```

These are measures to collect in a pilot. On synthetic data they prove the pipeline, not impact.

---

## 29. Success Criteria

The demo checklist is kept in one place: `Tahseel_AI_Final_Concept.md`, section 11. Section 30 below holds the acceptance criteria that make each item testable.

---

## 30. Acceptance Criteria

AC-001 to AC-010 and AC-014 to AC-015 are Core. AC-008, AC-011, AC-012, and AC-013 are Should.

### AC-001 Data Import

Given a valid CSV/XLSX file, the system maps fields, validates records, and shows a preview before import.

### AC-002 Overdue Detection

Given a report date, an invoice due on or after that date is Current; an earlier due date is assigned to exactly one inclusive overdue bucket using whole days past due. Unpaid disputed balances are included and flagged separately. The engine uses the supplied report date and bucket definitions, with the D43 defaults when none are supplied.

### AC-003 Risk Explanation

Every risk score has human-readable factors.

### AC-004 RAG

Every policy-based recommendation contains a source citation.

### AC-005 Human Approval

No external communication can be executed without explicit human approval.

### AC-006 Auditability

Every AI recommendation, approval, edit, and rejection is logged, including recommendations that are never approved. The audit log is append-only.

### AC-007 Tenant Isolation

A tenant cannot access another tenant's records.

### AC-008 Forecast

Forecasts distinguish expected cash from guaranteed cash.

### AC-009 Customer Memory

A Collector can record a note, a call result, and a promise to pay. They appear in the customer's history, carry author, timestamp, and source, and the agent can cite them. The agent has no way to write them.

### AC-010 Risk Arithmetic

The factor points add up to the score, the weights total 100, and each factor stays within its weight. Changing a weight in `tenant_settings` changes the score without a code change.

### AC-011 Policy Rules

A triggered rule is shown with its source document and section. Changing a rule or a setting changes the outcome without a code change. The system never blocks shipping or credit.

### AC-012 Disputes

A disputed invoice leaves the ranked queue, appears in the Disputed list, pauses follow-up, and alerts the manager. A Collector can set the status on assigned customers; only a manager role can clear it.

### AC-013 Reminder Cap

Beyond the configured cap, a draft needs a manager override.

### AC-014 Role Enforcement

A Collector cannot see unassigned customers and cannot approve a recommendation flagged for manager review. This is enforced at the API.

### AC-015 Portfolio KPI Arithmetic

For the requested inclusive reporting period, DSO is `(Average AR / Credit Sales) x Days in Period`, where `Average AR = (Opening AR + Closing AR as of report_date) / 2`. Credit sales include invoice amounts dated from `period_start` through `report_date`. If `report_date < period_end`, Days in Period is the inclusive count from `period_start` through `report_date`; when `report_date == period_end`, use the full requested period. Opening AR is `Decimal | None`; `None` is treated as zero and returns `opening_ar_assumed=true`, while an explicit zero does not set the flag. Zero credit sales returns null/N/A. Disputed balances are included in AR for DSO.

`overdue_ratio = overdue_amount / total_outstanding`, stored and returned as a fraction; disputed balances are included in both amounts. Return null if total outstanding is zero. ADBT is the average of `final_settlement_date - due_date` for fully settled invoices with `period_start <= final_settlement_date <= report_date`. For multiple payments, the final settlement date is the earliest date cumulative payments ordered by date, with same-day payments summed first, reach or exceed the invoice amount; later excess payments do not change that date. Partially paid invoices are ineligible. Retain negative values for early payment and return null if none qualify.

Invoices and payments dated after `report_date` are ignored entirely before validation, including amount, date, reference, and duplicate-number checks. A one-day inclusive period is valid; raise `ValidationError` if the start is after the end or `report_date` is outside the period. Reject zero or negative invoice/payment amounts, amounts provided with more than two fractional digits (including `Decimal("1.230")`), payments before invoice dates, and duplicate eligible invoice numbers within a tenant. Enforce tenant-scoped invoice-number uniqueness in the database on `(tenant_id, invoice_number)` and validate eligible duplicates at the application/import boundary. Invoice due dates may equal invoice dates but may not be earlier; update the synthetic-data generator separately to allow equality.

Overpayments yield zero invoice balance and a per-invoice `credit_balance = excess`; do not apply excess to another invoice. Customer-level credit aggregation is display-only and excluded from `total_outstanding`. Use `Decimal` with no engine-level rounding.

**Currency assumption:** One currency per tenant. Do not validate or reject currencies in code yet because the invoice model has no currency field. Other approved edge-case rules are recorded in Decision Log D45.

---

## 31. Capstone Plan

An early 8-week proposal was superseded on 21 November 2026. The final defense is **Tuesday, 15 December 2026**, and the plan is sequenced backwards from that date in four short phases, each ending with a demoable gate (Decision Log, D40). The plan of record, with dates, waves, and gate evidence, is `docs/lms/parts/01_Project_Planning_and_Management.md`. It does not use weekly-hour or person-day estimates.

---

## 32. Demo Scenario

A distributor has (D20):

```text
about 120 customers
about 1,500 invoices
```

Dashboard (values come from the generator):

```text
Receivables:        EGP [X]
Overdue:            EGP [Y]
High Risk:          EGP [Z]
Expected 7 Days:    EGP [A]
Expected 30 Days:   EGP [B]
```

System identifies (illustrative; the generator is configured to produce a customer like this):

```text
ABC Trading
```

Risk:

```text
70 — HIGH
```

Explanation:

```text
Oldest overdue invoice: 52 days
EGP 310K overdue
Historical average delay: 32 days
2 broken promises
```

Agent reads memory, retrieves:

```text
Credit Policy §4.2   (rule triggered, passage retrieved)
```

Recommendation:

```text
CALL, requires Finance Manager review
```

Then:

```text
Generate Draft
```

Tahseel creates a professional Arabic follow-up draft.

Finance Manager edits and approves.

System creates:

```text
Collection Task
Assigned: Ahmed
Priority: HIGH
Due: Today
```

Everything is logged.

The Collector then records the call result: a note and a promise to pay. A follow-up question in the same chat is answered with conversation memory.

A second customer, a strategic account, shows the recommendation `TALK_TO_SALES_REP`.

---

## 33. Why This Is Agentic

A normal chatbot:

```text
User → Question → LLM → Answer
```

Tahseel:

```text
User
 ↓
Understand Goal
 ↓
Select Tools
 ↓
Query Financial Data
 ↓
Calculate Risk
 ↓
Retrieve Policy
 ↓
Evaluate Context
 ↓
Recommend Action
 ↓
Generate Draft
 ↓
Human Approval
 ↓
Create Task
 ↓
Audit
```

The agent is valuable because it coordinates **tools + business context + policy + human approval**.

---

## 34. Why This Is Real RAG

RAG is not used just to answer generic questions.

It grounds recommendations in company-specific knowledge:

```text
Customer Situation
+
Company Policy
+
Payment History
+
Receivables Data
=
Policy-Aware Recommendation
```

---

## 35. Why This Is Production-Minded

The project includes:

- authentication
- RBAC
- multi-tenancy
- audit logs
- data validation
- human approval
- observability
- AI evaluation
- RAG evaluation
- error handling
- Docker
- deployment
- database
- API
- frontend
- synthetic data
- security controls

Deployment and observability beyond basic logging belong to the Delivery tier and are scheduled after the core slice (D17, D29).

It therefore demonstrates a complete AI product rather than an isolated model.

---

## 36. Risks & Mitigation

| Risk | Impact | Mitigation |
|---|---|---|
| No real distributor access | High | Use synthetic data, label every claim by evidence level, and run interviews after the capstone (the validation plan is in the business file) |
| No real data | High | Synthetic + anonymized pilot data |
| Bad Excel formats | Medium | Mapping + validation |
| LLM hallucination | High | Tool-grounded answers + RAG citations |
| Wrong recommendation | High | Human approval |
| Policy conflicts | High | Surface conflict + human review |
| Poor forecast | Medium | Show confidence and assumptions |
| Scope creep | High | Strict MVP |
| WhatsApp integration complexity | Medium | Draft-only MVP |
| Security mistakes | High | RBAC + tenant isolation + audit |

---

## 37. Open Validation Questions

Open validation questions for interviews. No interview has taken place yet, so none of these is answered. The same list, with assumptions and kill criteria, is in `Tahseel_AI_Business_Strength.md`.

### Operations

1. How many customers buy on credit?
2. How many invoices are open at any time?
3. How are overdue invoices currently tracked?
4. Who follows up?
5. How are priorities decided?

### Pain

6. What is hardest about collection?
7. How much time is spent on follow-up?
8. Which customers become problematic?
9. What happens when a promise is broken?

### Data

10. Can you export invoices to Excel?
11. Do you have payment history?
12. Do you record collection notes?
13. Do you have documented credit policies?

### Buying

14. Who would buy this?
15. What would make you pay?
16. What would prevent adoption?
17. Would you allow a pilot using anonymized data?

---

## 38. Monetization Hypothesis

Initial model:

```text
Monthly SaaS Subscription
+
Setup / Data Migration Fee
```

Possible pricing dimensions:

- number of customers
- number of invoices
- number of finance users
- AI usage
- integrations

Do not finalize pricing before customer interviews.

---

## 39. Product Expansion

Start:

```text
Receivables Prioritization
        ↓
Risk Intelligence
        ↓
Cash Forecasting
        ↓
Collection Workflow
        ↓
Credit Intelligence
        ↓
Finance Operations Copilot
        ↓
B2B Working-Capital Intelligence Platform
```

---

## 40. Final MVP Definition

The MVP is complete when a real or synthetic distributor can:

```text
1. Upload receivables data
        ↓
2. See outstanding + overdue invoices
        ↓
3. See customer risk
        ↓
4. See prioritized collection queue
        ↓
5. Ask the AI about a customer
        ↓
6. AI uses financial tools
        ↓
7. AI retrieves company policy
        ↓
8. AI explains recommendation
        ↓
9. AI drafts a follow-up message
        ↓
10. Human approves/edits
        ↓
11. Task is created
        ↓
12. Action is audited
        ↓
13. Collector records the call result (note + promise)
        ↓
14. Manager sees cash forecast (Should tier)
```

---

## 41. Definition of Done

Core items must be checked. Should and Delivery items follow the tiers in `Tahseel_AI_Final_Concept.md`.

- [ ] Backend deployed.
- [ ] Frontend deployed.
- [ ] PostgreSQL database working.
- [x] Authentication implemented (T-011).
- [x] RBAC implemented (T-011).
- [ ] Tenant isolation tested.
- [x] Three roles enforced on the server (T-011).
- [ ] Customer memory can be written (notes, call results, promises) and is used by the agent.
- [ ] Policy rules are evaluated by code and cited with their source.
- [ ] Excel/CSV import works.
- [ ] Receivables calculations tested.
- [ ] Risk scoring works.
- [ ] Collection prioritization works.
- [ ] RAG works with citations.
- [ ] Agent uses at least 3 meaningful tools.
- [ ] Human approval gate works.
- [ ] Message drafting works.
- [ ] Cash forecast works.
- [ ] Audit log works.
- [ ] Agent evaluation set created.
- [ ] RAG evaluation set created.
- [ ] Synthetic demo dataset created.
- [ ] Docker deployment works.
- [ ] Error handling implemented.
- [ ] Demo scenario rehearsed.
- [ ] README/documentation completed.

---

## 42. One-Sentence Product Definition

> **Tahseel-Copilot is an agentic credit-control copilot that helps Egyptian B2B distributors prioritize overdue receivables, understand customer risk, apply company credit policies, forecast expected cash, and prepare collection actions — with humans always in control.**

---

## 43. Product Principle

> **Do not automate the decision before you automate the information needed to make the decision.**

Tahseel's first job is not:

> "Collect the money automatically."

Its first job is:

> **Make the finance team know exactly where to focus, why, and what to do next.**

That is the foundation on which later automation can safely be built.
