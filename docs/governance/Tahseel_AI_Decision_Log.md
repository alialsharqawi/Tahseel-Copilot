# Tahseel-Copilot — Decision Log

**Purpose:** A record of every major fork we faced, what we chose, what we did not choose, and why. It can be turned directly into the "Design Decisions" section of the documentation.

**Status:** Last updated 9 December 2026 (product renamed to Tahseel-Copilot: D26 amended; platform overhaul D60 to D64: server-side import staging, forecast over-90 cohort fallback & dashboard windows, unified financial loader & reschedulable promises, unified copilot & calibrated E5 retrieval, T-051 guardrails & FR-17 multi-turn conversations; T-049 approval decision workflow and T-050 execution-gate boundary; T-046 customer-memory recall governance; consolidation round: D28 to D36; team workflow: D37 and D38; review round 2: D26 amended for the real repository name; section I: D39 presentation voice; section J: D40 hard deadline, D41 skill-weighted full participation, and D42 team-lead review-load exception; section K: D43 to D45 receivables calculations; section L: D46 forecast method, range, confidence, backtest, and API contract approved; section O: D51 T-043 orchestration, section Q: D53 T-046 memory recall, and section R: D54/D55 T-064 profile boundaries and financial reads, D56 promise provenance). When a decision was changed later, its entry carries an "Amended by" line. A decision is only changed by editing or amending it here (see D35).

**Final goals every decision serves**
1. **Highest possible score on the capstone rubric:** System Architecture 20%, UI & Dashboard 15%, RAG & Memory 15%, Code Quality 15%, Presentation 15%, Real-World Value 10%, Team Collaboration 10%.
2. **A project that can continue as a product and a service** without claims we cannot prove.

**Origin tags:** `[Ali]` decided by Ali or taken from the PRD. `[Proposed]` proposed by Claude and accepted in discussion. `[Delegated]` Ali asked Claude to decide; Ali can override. `[User-confirmed]` explicitly confirmed by the user in the task conversation.

**Companions:** `Tahseel_AI_Final_Concept.md` (scope), `Tahseel_AI_PRD.md` (detailed specification), `Tahseel_AI_Technical_Strength.md`, `Tahseel_AI_Business_Strength.md`, `Tahseel_AI_Final_Pitch.md`, `CONTRIBUTING.md` (how we work), `docs/team/` (team system and backlog), and `docs/lms/parts/` (submitted project documentation chapters). Which document owns which topic is defined in D35.

---

## A. Product and Scope

### D1. The problem we solve `[Ali]`
- **Chosen:** Receivables collection and credit control for Egyptian B2B distributors.
- **Not chosen:** invoice generator, generic financial chatbot, autonomous debt collector, payments wallet.
- **Why:** The pain is real, tied to cash, and measurable (days beyond terms, DSO, collection rate, collector time). A chatbot or invoice tool has no differentiation. A collector or wallet carries legal and trust risk and sits outside capstone scope.

### D2. Size of the MVP `[Proposed]`
- **Chosen:** A reduced MVP that still runs the full demo flow end to end.
- **Not chosen:** The full PRD (14 features, 5 agents, reranking, Celery, 5 roles, 500 customers and 5,000 invoices).
- **Why:** The rubric rewards architecture, quality, and a working story more than feature count. A smaller product that works beats a larger one that is half broken.
- **Amended by D29 (31 Oct 2026):** the MVP is organized in three tiers (Core, Should, Delivery) so the cut order has a clear basis.

### D3. Human approval `[Ali]`
- **Chosen:** AI recommends and drafts, a human approves, and the rule is enforced at the API.
- **Not chosen:** Automatic sending of WhatsApp or email messages.
- **Why:** Collection messages affect relationships and can have legal weight. Trust matters more than automation at this stage. API-level enforcement means a UI bug cannot bypass it.

### D4. Differentiation bets in the MVP `[Proposed]`
- **Chosen:** Relationship-aware recommendations (sales rep note and customer tier), and an instant Receivables Health Report on first upload.
- **Deferred to roadmap:** Cheque-aware collections.
- **Why:** The first two are cheap to build and help both the demo and future sales. Sources conflict on how common post-dated cheques are, and we cannot verify it now, so we do not build on it yet.

---

## B. AI and Architecture

### D5. Who calculates the numbers `[Proposed]`
- **Chosen:** Hybrid. Deterministic, tested code computes outstanding, overdue days, risk, priority, and forecast. The LLM explains, retrieves policy, drafts, and answers questions by calling tools.
- **Not chosen:** (a) LLM does everything, (b) rules only with no LLM.
- **Why:** (a) risks invented numbers nobody can verify. (b) is not an AI product and forfeits RAG and agent credit. The hybrid gives trust and AI together.

### D6. Pipeline vs agent `[Proposed]`
- **Chosen:** The Collection Queue (rebuilt every day) is a batch pipeline. The agent handles open-ended investigation, policy-grounded explanations, drafting, and gated task creation.
- **Not chosen:** Everything as an agent, or everything as a pipeline.
- **Why:** The queue must be fast, predictable, and testable. The agent's value is in questions a fixed flow cannot answer. This keeps the word "agentic" honest.
- **Clarified by D36 (31 Oct 2026):** the queue shows a rule-based suggested action; the agent shows a recommendation.

### D7. Number of agents `[Proposed]`
- **Chosen:** One orchestrator with grouped tools.
- **Not chosen:** Five separate agents as in the PRD.
- **Why:** Simpler to build, test, and defend. Most of the five would have been functions with agent names.

### D8. Risk and forecast method `[Ali, from PRD]`
- **Chosen:** Weighted, explainable rules for risk; probability-based forecast with a range and a confidence label.
- **Not chosen:** A trained ML model.
- **Why:** There is no real data to train on, and explainability matters more than accuracy we cannot prove. ML comes when real data exists.
- **Amended by D34 (31 Oct 2026):** default weights are fixed and exposure moves out of the risk score.

### D9. RAG design `[Proposed]`
- **Chosen:** Vector search in pgvector with metadata filters, citations, honest refusal, and broader sources (policies, contracts, collector notes, message templates).
- **Not chosen:** Hybrid search with reranking, a separate vector database, policies only.
- **Why:** A few pages of policy fit in a prompt, so RAG would have had no justification. Reranking is a later upgrade. pgvector in the same database keeps the tenant filter in one query and reduces infrastructure.
- **Amended by D21 (30 Oct 2026):** hard thresholds and escalation triggers move to structured rules evaluated by code; RAG explains and cites.

### D10. Memory `[Proposed]`
- **Chosen:** Two kinds of memory. **Customer memory** (long term): collector notes, promises and their outcomes, recommendation outcomes, contact preferences, dispute status. **Conversation memory** (short term): the chat turns of a thread, used so follow-up questions work. Customer memory stores only human-authored or rule-derived events.
- **Not chosen:** No memory, conversation memory only, or memory generated by the LLM.
- **Why:** "RAG & Memory" is 15% of the rubric and the PRD had no memory. LLM-generated memory can persist wrong inferences, which breaks the trust thesis.
- **Extended by D23 (30 Oct 2026):** human-set dispute status and original-versus-edited drafts are stored as human-confirmed events.
- **Amended by D28 (31 Oct 2026):** the "human-authored or rule-derived only" rule applies to customer memory. Conversation memory is context, never a source of facts, and nothing moves from it into customer memory unless a human saves it.

### D11. Evaluation as a headline strength `[Proposed]`
- **Chosen:** Agent, RAG, recommendation, and safety evals, plus an ablation of LLM-only vs tool-grounded answers.
- **Not chosen:** Showing features only.
- **Why:** The first doubt from reviewers will be "does the AI hallucinate?" A measured answer beats a verbal one. We report real results, including weaknesses.
- **Clarified by D29 (31 Oct 2026):** a basic eval with the ablation is in the Core tier and is never cut; the full plan is a stretch.

---

## C. Stack and Delivery

### D12. LLM provider: OpenRouter `[Ali]`
- **Chosen:** OpenRouter, so we can switch between models freely.
- **Not chosen:** A single provider's API.
- **Why:** One interface, many models, easy cost and quality comparison, and a fallback option.
- **How we manage the risks**
  - Wrap it behind our own `LLMClient` interface; model IDs per task live in config (a stronger model for the agent, a cheaper one for column mapping and drafts).
  - Tool-calling and structured-output support varies by model. Before pinning a model, test it on tool calls, schema adherence, Arabic quality, latency, and cost.
  - Configure a fallback model, timeouts, and retries.
  - Set a spending limit and log token usage per agent run in `agent_runs`.
  - Demo data is synthetic. Before any real data is used, review the provider data-retention and routing settings.

### D13. Orchestration: plain tool-calling loop `[Delegated]`
- **Chosen:** A thin, hand-written tool-calling loop using the OpenAI-style tool schema, with a clear state diagram in the documentation.
- **Not chosen:** LangGraph.
- **Why:** With OpenRouter and multiple models, the common denominator is OpenAI-style tool calling. A plain loop has fewer dependencies, is easier to test and debug, and lets us log and gate every tool call. The documentation can still present the flow as a state machine. LangGraph can be added later if flows grow.

### D14. UI language: full Arabic (RTL) and full English `[Ali]`
- **Chosen:** Complete bilingual UI with a language toggle.
- **Not chosen:** English UI with Arabic drafts only.
- **Why:** Egyptian finance teams work in Arabic, which strengthens Real-World Value and UI scoring.
- **Implementation rules**
  - All strings in translation dictionaries from day one (for example with `next-intl`); never hard-code text.
  - Use CSS logical properties so the layout mirrors cleanly in RTL.
  - Western digits by default for finance figures, with `Intl` formatting for EGP and dates.
  - The agent answers in the UI language. Message drafts default to Arabic, with tone options.
  - Machine-translate first, then have a native speaker review.
- **Cost:** Real extra effort. See the cut order in section E.

### D15. Roles: three roles `[Delegated]`
- **Chosen:** Owner, Finance Manager, Collector, enforced server-side. "Collector" is the role name used in the product and the code; "collection officer" is the job title.
- **Not chosen:** One admin role; five roles.
- **Why:** Three roles demonstrate least privilege and the approval flow at low cost, and they fit the policy example "over 30 days overdue requires Finance Manager review". Sales Manager and Viewer move to the roadmap.
- **Extended by D30 (31 Oct 2026):** the matrix below includes the rows added by later decisions.

| Capability | Owner | Finance Manager | Collector |
|---|:---:|:---:|:---:|
| Import data, manage policies and documents | yes | yes | no |
| See all customers | yes | yes | assigned only |
| Read customer risk score | yes | yes | assigned customers only |
| Recalculate customer risk score | yes | yes | no |
| Approve routine message drafts | yes | yes | yes (assigned customers) |
| Approve recommendations flagged "requires manager review" | yes | yes | no |
| Assign tasks | yes | yes | no |
| View audit log | yes | yes | no |
| Record notes, promises, and call outcomes (D30) | yes | yes | yes (assigned customers) |
| Set an invoice to `disputed` (D30) | yes | yes | yes (assigned customers) |
| Clear a `disputed` status (D30) | yes | yes | no |
| Override the reminder cap (D30) | yes | yes | no |
| Confirm or edit `policy_rules` (D30) | yes | yes | no |
| Edit `tenant_settings` (D30) | yes | yes | no |
| Edit or delete a memory entry, as a soft delete recorded in the audit log (D30) | yes | yes | no |
| Executive dashboard and cash forecast (D30) | yes | yes | no |
| Manage users and roles (D30) | yes | no | no |

### D16. Notes in memory: embed them `[Delegated]`
- **Chosen:** Embed collector notes in pgvector. Always include the most recent notes, and add semantic recall for older ones.
- **Not chosen:** Recent-N retrieval only.
- **Why:** Questions such as "what did we agree last time?" span long histories. It also extends RAG beyond policies, and the cost is small once the ingestion pipeline exists.
- **Embedding model (selected during T-041):** `intfloat/multilingual-e5-small`, run locally on CPU with 384-dimensional normalized vectors. Policy passages use the `passage:` prefix and queries use the `query:` prefix.
- **Evaluation:** The 20 synthetic policy documents produced 100 section-aware chunks. On the 10-case synthetic Arabic, English, and mixed-language baseline, E5-small achieved Recall@3 10/10. This is a small curated baseline, not a general-quality or production-accuracy claim; Arabic drafts need native-speaker review.
- **Not chosen:** embeddings API or larger E5/BGE-M3 alternatives unless re-evaluated and their 768/1024-dimensional vectors are justified. Changing the model requires re-embedding stored policy chunks and customer notes.
- **Schema (clarified 31 Oct 2026):** notes are short, so the embedding is a column on `customer_notes`. `document_chunks` is only for policy and contract documents.
- **Customer-memory answer grounding (clarified 1 Dec 2026) `[Delegated]`:** the agent answer contains only verbatim notes that meet the retrieval relevance threshold. Free-form model output is not evidence and is not emitted as the answer. Citation metadata is validated against the original note returned by the scoped recall tool; recent low-relevance context is not cited.
- **Why:** the numeric post-check cannot detect an invented non-numeric agreement. Returning only relevant, human-authored note text keeps the recall answer grounded and citations tied to trusted tool results.

### D17. Delivery: production-minded `[Ali]`
- **Chosen:** Build and deploy as close to production as time allows.
- **Not chosen:** Local recorded demo only.
- **Why:** A live HTTPS URL supports Presentation, and production practices lift Architecture, Code Quality, and Real-World Value. Deployment is not its own rubric line, so it is scheduled after the core vertical slice works; a recorded demo stays as a fallback.
- **Production checklist**
  - Docker Compose, HTTPS reverse proxy (automatic TLS), environment-based config, secrets outside the repo
  - Database migrations, seed script, health-check endpoint
  - Structured logging, error handling, request validation, rate limiting
  - GitHub Actions CI running lint and tests
  - Backups noted in the README, least-privilege database user
  - LLM timeouts, retries, fallback model, per-run cost logging
  - README with setup, architecture diagram, and demo instructions
- **Clarified by D29 (31 Oct 2026):** the "basics" that survive the first cut are Docker Compose, environment-based config, migrations, the seed script, the health-check endpoint, and CI running lint and tests. Per-run LLM cost logging is built together with the agent (D12). Everything else on this checklist is "polish" and sits in the Delivery tier.

---

## D. Business and Evidence

### D18. Positioning the idea `[Proposed]`
- **Chosen:** Outcome-first one-liner for speaking ("tells a collection team which customers to chase, why, and what to say"), and a longer version for documentation.
- **Not chosen:** The technical "agentic copilot" phrasing as the opening.
- **Why:** Reviewers hear the first sentence first. Technical terms belong in the architecture section.

### D19. Proving the business case without customers `[Proposed]`
- **Chosen:** Desk research with an evidence label on every claim, an ROI model with explicit assumptions, and a validation plan.
- **Not chosen:** Market-size numbers and claims without sources, or implying pilots.
- **Why:** Honesty survives questioning, and Ali plans to continue the project, so the validation plan is the first post-capstone step.
- **Clarified (31 Oct 2026):** the evidence labels are Sourced, Indicative, Hypothesis, Assumption, and To verify (defined in the Glossary).

### D20. Data for the demo `[Proposed]`
- **Chosen:** Synthetic data with realistic patterns (about 120 customers, 1,500 invoices) and a backtest harness.
- **Not chosen:** Waiting for real data, or presenting synthetic results as real.
- **Why:** No access to distributors right now. Synthetic data proves the pipeline works, not predictive accuracy, and we say so openly.
- **Clarified (31 Oct 2026):** demo numbers in documents and slides come from the generator, not typed by hand. The 500 customers and 5,000 invoices in the PRD are superseded. The backtest harness belongs to the forecast (it is cut together with forecast sophistication).

---

## E. Cut Order and Open Decisions

**If time runs short, cut in this order (first to go first)**
1. Production polish beyond the basics (monitoring extras, backups, rate-limit tuning). The basics are defined in D17.
2. Arabic polish beyond the three core screens (keep the structure and strings).
3. Guardrail extras: the draft check and the reminder cap (keep the human-set `disputed` status).
4. Forecast sophistication (keep a simple version with a range).
5. Embedding of older notes (fall back to recent-N).
6. Health Report extras (keep aging and top accounts).

**Never cut:** the receivables engine with tests, risk explanations, policy RAG with citations, the approval gate, the audit log, basic memory including the way to record notes, promises, and outcomes, tenant isolation with its test, and a basic eval with the ablation (see D29).

**Open decisions**
- Pick the specific OpenRouter models after the tool-calling and Arabic tests (D12).

Deadlines, the Team Leader, placeholders to fill, and other to-do items are tracked in `PROJECT_STATUS.md`, not here.

---

## F. Reconciliation Decisions (30 October 2026)

**Context:** Six documents written in separate sessions were compared with this log. Ali asked for the right resolution to be applied. Every entry below is tagged `[Delegated]`; Ali can override any of them. The working notes of that comparison are archived (see D31). Clarifications made on 31 October 2026 are marked.

### D21. Two-layer policy design `[Delegated]` (amends D9)
- **Chosen:**
  - Layer 1: structured policy rules (thresholds, grace periods, escalation triggers, limits) stored in tenant configuration (`policy_rules`) and evaluated by the deterministic engine. Each rule links to its source document and section and is confirmed by a Finance Manager. In the MVP rules are entered manually or loaded by the seed script. Extracting rules from documents with LLM help is a roadmap item (clarified 31 Oct 2026).
  - Layer 2: document RAG for explanation, citation, and unstructured policy text.
  - The agent receives the triggered rules plus the retrieved passages and cites both.
- **Not chosen:** RAG only (a retrieval error or an outdated passage could change a decision); rules only (loses explanations and unstructured policy).
- **Why:** Hard thresholds must not depend on semantic search. Thresholds become configurable without code changes, and we have a clean answer to "what if the vector search retrieves the wrong policy".
- **Boundary:** Rules flag and recommend. They never block shipping or credit automatically (D3 and the non-goals).

### D22. Adaptability: canonical schema, adapters, tenant configuration `[Delegated]`
- **Chosen:** All engine logic runs on a canonical data schema (customers, invoices, payments, payment terms, history). Import goes through an adapter interface; the MVP implements only the CSV/Excel adapter. Thresholds, risk weights, grace periods, escalation triggers, reminder cap, and tone defaults live in `tenant_settings`, never in code.
- **Not chosen:** Building Odoo, SAP, or ETA adapters now; hard-coded thresholds.
- **Why:** Shows multi-sector design without paying for integrations. Odoo and ETA adapters stay on the roadmap.

### D23. Lite guardrails in the MVP `[Delegated]` (extends D10)
- **Chosen:**
  - A human sets an invoice to `disputed`. The agent may flag a suspected dispute from collector notes (the MVP does not ingest customer replies). Disputed invoices leave the ranked queue, appear in a separate Disputed list, pause follow-up, and alert the manager (clarified 31 Oct 2026).
  - A configurable cap on reminders per customer per period; drafts beyond the cap need manager override. The cap counts approved drafts and logged contacts, because the system never sends anything itself (clarified 31 Oct 2026).
  - A rule-based check on drafts (no legal threats, no forbidden phrases), with tone driven by customer tier.
  - Tone defaults are configured per tenant in `tenant_settings.tone_defaults_by_tier` (D22). The mapping must cover both `strategic` and `regular`; a requested supported tone overrides the tier default for that draft. D23 does not prescribe universal tone values, so draft generation fails clearly when the tenant has not configured the mapping rather than guessing.
  - The original and edited text of each draft, with the reason for edits or rejection, are stored as recommendation outcomes.
- **Not chosen:** Automatic dispute detection that changes status without a human; legal claims about consumer-protection law; automatic learning from edits.
- **Why:** Cheap to build, strong in the demo, and consistent with "customer memory stores only human-confirmed events".

### D24. Documentation language `[Delegated]`
- **Chosen:** English for every document in the repository, the LMS documentation, code, and README. Arabic appears only in the product UI, the message drafts, and the spoken version of the pitch.
- **Not chosen:** Arabic-only or fully bilingual documents.
- **Why:** Engineering convention, matches the LMS wording and the rubric; bilingual documents would double the effort.
- **Revisit if:** the instructor's Documentation Guidelines require Arabic.
- **Clarified 31 Oct 2026:** the earlier line that kept the Arabic notes as reference is removed. Every document is now in English.

### D25. One canonical business document `[Delegated]`
- **Chosen:** `Business_Strength` is the single business source of truth. Useful content from `Market_Validation` and `Idea_Evaluation` is merged into it with evidence labels, and those two files move to `docs/archive/` (see D31). The honest value framing from `Validation_Critique` and the best questions from the Grill session are merged into the business file and the pitch. The stakeholder content is preserved (D33).
- **Not chosen:** Keeping several overlapping business documents.
- **Why:** Overlapping files drift apart, and a reviewer would find contradictions.

### D26. Project name `[Delegated]` (amended 4 November 2026)
- **Chosen:** **Tahseel AI** as the official name for the LMS sheet, slides, and documents. The product is never called "Tahseel Copilot" in settings, slides, or documents. The local folder name does not matter.
- **Not chosen:** Tahseel Copilot as a product name (it describes the product type, not the name).
- **Why:** Every document already uses Tahseel AI. One name everywhere.
- **Amended 4 November 2026 (review round 2):** the actual GitHub repository is **`alialsharqawi/Tahseel-Copilot`**, not `tahseel-ai` as originally chosen here. The LMS submission takes exactly one repository link and it was already submitted, so the link cannot change. Reality therefore wins: **`Tahseel-Copilot` is the official repository name.** The product name stays **Tahseel AI**; the repository name does not rename the product.
- **Amended 9 December 2026 (product rename) `[User-confirmed]`:** the product name is **Tahseel-Copilot** in the LMS sheet, slides, documents, code strings, diagrams, and the documentation PDF. The product and repository names now match. The text above is kept as history; every current reference uses the new name. Files named `Tahseel_AI_*` keep their file names so existing links do not break. Reason: the user requested the rename in the task conversation (9 December 2026).

### D27. Wording rules for claims `[Delegated]`
These rules apply to every document, slide, and AI answer.

| Do not say | Say instead |
|---|---|
| A self-assigned score such as "9.5 out of 10" | Omit it |
| "100% tested", "100% deterministic" | "Core calculations are computed by code and covered by automated tests" |
| "Hallucination is eliminated" | "Numeric hallucination is reduced by construction and measured in an ablation" |
| "End-to-end encryption" | "TLS in transit and encryption at rest (a deployment setting)" |
| An absolute promise that third-party model providers never train on data | "We rely on provider data policies and will restrict providers before using real data. The demo uses synthetic data" |
| "Payback in 14 days", "zero setup fee" | "Pricing is a hypothesis to test" |
| "Human approval transfers liability" | "Human review and an audit trail" |
| "Late payment is the number one cause of SME failure" (no source in our research) | Omit unless sourced |
| Feature claims about competitors we did not review | "To verify", or "per their public pages" |
| "The AI stops follow-up automatically on disputes" | "A human sets the dispute status; the system then pauses follow-up" |
| "We built and tested..." before it has happened | State the real status, or "[to confirm]" |
| A result stated before it is measured (for example the ablation) | "[measured result]" |
| "Smaller buyers tend to pay selectively" | "Smaller enterprises may pay selectively" (the wording of the Allianz Trade source) |
| "Egypt averages 42 days beyond terms" as if it described domestic distributors | "In the FCIB survey (Aug 2023, small sample), respondents report an average of 42 days beyond terms for Egypt. The respondents appear to be credit professionals selling into Egypt" |
| "Tahseel reduces forgetting and shortens lateness" as a fact | "Designed to shorten lateness and reduce forgetting (hypothesis to validate)" |
| "ETA compliance", "real-time e-invoice validation" | "ETA adapter is on the roadmap" |
| "The AI learns", "predictive model", "automatic recalibration" | "The system stores human decisions as context; it does not retrain or change weights" |
| "Reaches the retailer directly through WhatsApp or SMS" | "Prepares drafts; a human sends them" |
| "Strictly", "absolute", or "never" applied to security or draft behavior | State the specific control and its limits |

### Existing decisions confirmed by the reconciliation (no change)
- pgvector stays; Chroma and Qdrant are not used (D9).
- Three roles stay; a Sales sign-off step is roadmap (D15).
- No ML and no automatic risk re-calibration (D8, D10).
- Drafts only; a human sends (D3).
- Pricing remains a hypothesis.
- OCR receipt reconciliation and a field-collector app are roadmap hypotheses.
- No liability claims.

The roadmap is kept in one place: `Tahseel_AI_Final_Concept.md`, section 12.

---

## G. Consolidation Decisions (31 October 2026)

**Context:** A full review of all repository files found contradictions between documents and gaps in the specification. The decisions below resolve them. Every entry is tagged `[Delegated]`; Ali can override any of them. The full list of findings and their status is in `Tahseel_AI_Consistency_Ledger.md`.

### D28. Memory terminology and write rule `[Delegated]` (amends D10)
- **Chosen:**
  - **Customer memory** (long term) holds notes, promises and outcomes, recommendation outcomes, contact preferences, dispute status, and original-versus-edited drafts. Only human-authored or rule-derived events are stored. Each entry has author, timestamp, and source. A Finance Manager or Owner can edit or delete an entry; deletion is a soft delete recorded in the append-only audit log.
  - **Conversation memory** (short term) holds the chat turns of a thread (the last N turns, optionally a running summary written by the LLM and labeled AI-generated). It exists only so follow-up questions work. It is never a source of facts, and nothing moves from it into customer memory unless a human saves it (for example by turning a finding into a note).
  - The agent never writes to customer memory. Humans write through the UI and the API.
- **Not chosen:** Renaming conversation memory so it is no longer "memory" (it would weaken the link to the "RAG & Memory" rubric line and confuse the vocabulary); letting the LLM write to customer memory.
- **Why:** D10 stated one rule for two different things, which contradicted itself. Scoping the rule keeps the trust thesis and keeps the conversation feature.

### D29. Scope tiers, cut order, and eval tiers `[Delegated]` (amends D2 and section E)
- **Chosen:**
  - **Core** (the demo cannot run without it; never cut): import, receivables engine, risk with factors, priority and the Collection Queue, policy RAG with citations, memory, recording notes and promises and call outcomes, the agent, drafts, the approval gate, tasks and audit log, the three core screens, tenant isolation with roles, and the basic eval with the ablation.
  - **Should** (built after the core slice; the cut order applies): simple forecast, relationship-aware recommendations, Health Report, bilingual UI polish (the string-dictionary structure from day one is not optional), two-layer policy rules, tenant configuration, lite guardrails.
  - **Delivery** (scheduled after the core slice works): production practices and the public HTTPS deployment. If the Core slice is not complete, deployment is skipped and the recorded demo is used.
  - The capability list of each tier lives in `Tahseel_AI_Final_Concept.md`, section 3. The cut order is section E of this log.
  - **Basic eval (never cut):** about 15 agent cases, about 10 RAG queries (including no-policy and conflicting-policy cases), about 5 safety tests (injection, cross-tenant, no send without approval), and the LLM-only versus tool-grounded ablation. The larger plan in `Technical_Strength` is a stretch.
- **Not chosen:** One flat "must have" list of 19 items; leaving "basics" undefined.
- **Why:** When everything is must-have, the label stops guiding decisions. Tiers make the cut order mechanical.

### D30. Permissions matrix completed `[Delegated]` (extends D15)
- **Chosen:** The three-role model stays. The matrix in D15 now includes the rows required by D21 to D23 and D28 (recording memory, setting and clearing `disputed`, overriding the reminder cap, confirming rules, editing settings, editing memory, the executive dashboard, managing users). Customers carry `assigned_collector`, the field that makes "assigned only" enforceable.
- **Not chosen:** Leaving the new capabilities without an owner role.
- **Why:** A Collector setting `disputed` only reduces contact and alerts the manager, so it is safe. Clearing it, overriding the cap, and changing rules or settings change how the system behaves, so they stay with managers.

### D31. Raw and superseded documents are archived `[Delegated]` (extends D25)
- **Chosen:** After their approved content is extracted into the canonical files, these move to `docs/archive/`: `Core_Challenges_And_Trust`, `Validation_Critique`, `Institutional_Grill_Session`, `Idea_Evaluation`, `Market_Validation`, `Reconciliation_Notes`, and the original `Pitch`. Each gets a banner: *"Superseded raw material. Not requirements. It may contain claims the Decision Log rejected. See D31."* AI assistants and readers must not treat anything in `docs/archive/` as a requirement.
- **Not chosen:** Deleting them (history has value); leaving them in place (two sources of truth, and claims we rejected stay in the main folders).
- **Why:** The archived files contain statements that conflict with D3, D8, D10, D21, D23, and D27. Keeping them next to live documents invites copying those statements back.

### D32. The value metric `[Delegated]`
- **Chosen:** The primary metric is **average days beyond terms**: how many days payments arrive after their due date (paid invoices in the period; unpaid overdue invoices are measured to today and shown separately). The exact formula is in the PRD. **DSO** stays as the conversion unit in the ROI model (days of DSO reduction become cash released) and is shown as a secondary KPI.
- **Not chosen:** DSO as the headline KPI.
- **Why:** DSO is moved by sales volume and by payment terms, so it is a noisy measure of collection effectiveness. Days beyond terms isolates lateness, which is what the product targets.

### D33. Stakeholder analysis is preserved `[Delegated]` (extends D25)
- **Chosen:** The personas and stakeholder map in `Idea_Evaluation` are merged into `Business_Strength`, section 3, and expanded: Owner, Finance Manager, Collector, Sales Manager and reps (influencers, not product users), the person who exports the data, the distributor's own customers (affected but not users), and reviewers or auditors. The LMS "Stakeholder Analysis" document is produced from that section. All needs and pain points carry the label Hypothesis until interviews happen.
- **Not chosen:** Archiving `Idea_Evaluation` without preserving the map.
- **Why:** The LMS assignment requires a Stakeholder Analysis, and this is our only source for it.

### D34. Scoring specification `[Delegated]` (amends D8)
- **Chosen:**
  - **Risk score (0 to 100)** estimates how likely a customer is to pay late, from behavior only. Default weights: days overdue 30, historical delay 25, broken promises 25, recent behavior 20 (total 100). The weights live in `tenant_settings` and can be changed per tenant (D22). The PRD's earlier weights were examples.
  - **Exposure leaves the risk score.** The amount owed enters only the priority.
  - **Priority** = normalize(Risk x Overdue Exposure x Urgency). Overdue exposure is the sum of a customer's overdue unpaid amounts. Urgency is defined in the PRD from days overdue and the nearest promise or due date. Every factor is shown.
  - **Collection probability** (the chance a payment arrives within a window, from the customer's history) is used only by the forecast, not by the priority.
  - Risk levels apply after the score is rounded to an integer: Low 0 to 30, Medium 31 to 60, High 61 to 80, Critical 81 to 100.
  - Examples and tests use the new defaults.
- **Not chosen:** Keeping exposure inside risk and again in priority (it counts twice); multiplying risk by collection probability (probability falls as risk rises, so the product pushes the riskiest accounts down the queue).
- **Why:** One clear meaning per number makes the score explainable and testable, which is the point of D8.

### D35. Document hierarchy and ownership `[Delegated]`
- **Chosen:** When two documents disagree, the higher one wins and the lower one is fixed: (1) this Decision Log, (2) `Final_Concept` (scope), (3) `PRD` (details for in-scope items only), (4) `Technical_Strength`, `Business_Strength`, and `Adaptability_Strategy`, (5) `Final_Pitch`, which never introduces a claim that is not in the files above it. Each topic has one owner file; every other file links to it instead of repeating it.

| Topic | Owner |
|---|---|
| Decisions and the cut order | `Decision_Log` |
| Scope, tiers, non-goals, roadmap, demo flow steps | `Final_Concept` |
| Formulas, schema fields, API, acceptance criteria | `PRD` |
| Technical trust, ADRs, memory rules, evaluation, security | `Technical_Strength` |
| Evidence, stakeholders, competitors, ROI, go-to-market, validation | `Business_Strength` |
| Multi-sector design (schema, adapters, configuration) | `Adaptability_Strategy` |
| Terms | `GLOSSARY` |
| LMS requirements and announced deadlines | `LMS_Requirements` |
| Status, open items, next steps | `PROJECT_STATUS` |
| Pitch, Q&A, demo script | `Final_Pitch` |
| People and roles | `TEAM` |
| Rules for AI assistants | `CLAUDE.md` |
| How we work: rules, review, commits | `CONTRIBUTING.md` |
| Task steps, assignment system, skills, backlog, AI use by contributors | `docs/team/` (`HOW_TO_WORK_ON_A_TASK.md`, `TASK_ASSIGNMENT.md`, `SKILLS_MATRIX.md`, `backlog.csv`, `AI_WORKING_GUIDE.md`) |
| Overview and links | `README` |

- **Not chosen:** Several documents restating the same facts.
- **Why:** Duplicated facts drift. The review found most contradictions where a fact was written in more than one place.

### D36. Action vocabulary `[Delegated]`
- **Chosen:** The recommended actions are CALL, WHATSAPP (a draft for a human to send), EMAIL (a draft for a human to send), WAIT, ESCALATE_TO_MANAGER, and TALK_TO_SALES_REP (for strategic accounts, before any contact). `REVIEW_CREDIT_TERMS` is removed from the MVP because credit decisions are out of scope. The Collection Queue shows a **suggested action** computed by rules (no LLM). The agent panel shows a **recommendation** with reasons and citations. When the two differ, the UI shows both and says why.
- **Not chosen:** One unlabeled action field with two possible authors.
- **Why:** Users should always know whether an action came from a rule or from the agent.

---

## H. Team Workflow Decisions (2 November 2026)

**Context:** The team is growing from one person doing the documentation to five people building. These decisions set how work is shared and checked. Both entries are tagged `[Delegated]`; Ali can override either.

### D37. Team workflow and skills-based assignment `[Delegated]`
- **Chosen:**
  - Work is organized as GitHub issues taken from a backlog (`docs/team/backlog.csv`) on a project board with the columns Backlog, Ready, In progress, In review, and Done. One task is one issue, one branch, and one pull request.
  - The maintainer assigns tasks using a skills matrix (`docs/team/skills.csv`) and a suggestion tool (`tools/team_tools.py`). The tool suggests; a person decides and records any override. It balances skill fit, growth, load, shared knowledge, and dependency order.
  - Every task has an assignee and a different reviewer. A person has at most two active tasks. Tasks in security, tenancy, authentication, the approval gate, or financial formulas get a reviewer who can do that skill alone. Learning tasks are allowed with a stronger reviewer, and a task that needs two different skills is paired or split.
  - `main` is protected. A merge needs one approval and a passing check. Merges use a merge commit or a rebase, **not a squash**.
  - **Amended 5 November 2026:** branch names follow `type/T-id-short-description` — the commit types, then the task ID from the issue title, then the short task slug: `feat/T-014-risk-engine`, `fix/T-013-overdue-edge-case`, `docs/T-094-competitor-scan`, `test/T-012-tenant-isolation`. Reason: a branch is traceable to its task without opening anything. The two guides were updated with this wording in the same change.
  - **Amended 21 November 2026 by D41:** the weekly-hours capacity model is removed. The tool balances task count and relative complexity across every member, not hours. The two-task focus rule and the reviewer rule stay.
- **Not chosen:** assigning by availability only; letting everyone pick freely (skills and load end up unbalanced); a tool that assigns automatically (it cannot know who is away or who wants to grow); squash merges (they hide the individual commits that are the evidence for Team Collaboration).
- **Why:** The rubric grades Team Collaboration from the repository history, and the product's quality depends on the right person doing each part. The process is light enough to follow and it makes work and reviews visible.

### D38. AI use policy for contributors `[Delegated]`
- **Chosen:**
  - AI tools are allowed for any task. The author is responsible for what they submit and must be able to explain it.
  - An AI tool never receives secrets, real customer data, or personal data. If an AI answer and a project document disagree, the document wins (D35).
  - Work in sensitive areas (authentication, tenant isolation, the approval gate, audit permissions, prompt injection) gets a second careful review.
  - Every pull request states how AI was used: the tool, what it was used for, and what the author verified.
  - An AI agent does not push to `main`, merge, or change repository settings. A person makes each commit, under their own account.
- **Not chosen:** banning AI (it would not be followed and would remove a real benefit); unrestricted use without disclosure (the reviewer cannot tell where to look harder).
- **Why:** AI makes people faster and makes confident mistakes. The product's central promise is that numbers and policy statements can be checked, so the team's own process has to be checkable too.

---

## I. Presentation Voice (4 November 2026)

### D39. `Final_Pitch` is a demo-voice presentation script `[Ali]` (amends the application of D27 to this file)
- **Chosen:** `Final_Pitch.md` is written as **the script of the final presentation**: the story we will tell standing on stage, presenting the completed product, and imagining success before writing a line of code so we have a clear destination to build toward ("اعتبار ما سيكون" — crediting what will be). Its present- and past-tense statements ("the queue ranks…", "we built and tested") describe the **on-stage demo scene**, not the current build status.
- **Not chosen:** rewriting the whole pitch into conditional "will/might" language throughout (weaker on stage and harder to rehearse); leaving the stage voice unmarked (a DEPI grader reading the raw repository could mistake it for a status claim).
- **Why:** Rhetorically, the pitch must speak from the finished world; the honesty charter (D27) must still protect a grader who reads the repository today. Framing the file as a script satisfies both.
- **Safety rails that make this legitimate:**
  1. The pitch header carries the framing note: this is the demo-voice script and the target, not a status report; build status lives in `PROJECT_STATUS.md` ("no code yet").
  2. Measured results stay bracketed placeholders ("[measured result]") until they exist; numbers are inserted from the demo run, never invented.
  3. The plan-voice lines ("every number **will** come from code") convert to confident past tense **only when the work exists** (the pitch's final checklist has the item).
  4. D27's other bans (competitor feature claims, security absolutes, self-assigned scores, "transfers liability", pricing as fact) apply to this file as before — the demo voice exempts only the tense of the demo narrative itself.
  5. The same convention governs the future slide deck and the recorded demo script. All other repository documents (concepts, PRD, business case, LMS parts) remain in normal status-accurate English under D27 and D24.

---

## J. Delivery Reset (21 November 2026)

**Context:** The final defense is **15 December 2026**, not January. The team works flexibly and with AI assistance, so the old weekly-hours capacity model and the manual person-day estimates no longer describe the plan. Both entries are tagged `[Ali]`; Ali set the deadline and asked for the reset.

### D40. Hard deadline: 15 December 2026 `[Ali]`
- **Chosen:** The final defense is **Tuesday, 15 December 2026**. The plan is sequenced backwards from that date in four short phases: setup and data foundation, the AI slice, integration and guardrails, then evaluation and delivery. Every phase ends with a demoable gate, and the cut order (section E) applies at every gate.
- **Not chosen:** Assuming a January date or keeping the old multi-month phase plan. Both would hide the real critical path until it is too late.
- **Why:** The date is fixed by the program, not by the team. A plan that fits the real calendar is more honest and more useful than a longer plan that cannot be executed.
- **Consequences:** The plan no longer uses person-day or weekly-hour estimates. Scope protection comes from the cut order and from finishing the Core vertical slice first. A gate that slips triggers a cut decision, recorded in this log, rather than a silent schedule extension.

### D41. Skill-weighted full participation; no hourly capacity `[Ali]` (amends D37)
- **Chosen:**
  - Remove `hours_per_week` from `skills.csv` and every document. No weekly-hours, capacity, or "over capacity" calculation remains.
  - The assignment tool balances **task count and relative complexity** (S = 1, M = 2, L = 3) across every member. Size is a complexity label, not a time estimate.
  - Every member gets a meaningful share of the plan and works across at least two dependency waves. Skill levels decide **which** tasks fit a person, not **whether** that person participates.
  - Reviewers are balanced. Sensitive tasks (security, tenancy, authentication, the approval gate, financial formulas) keep a reviewer at level 2 or more. When the only strong reviewer is also the natural assignee, the task is **paired**: another member does it and the strong member reviews, so the work is not blocked and a second person learns.
  - The two-task focus rule, the one-task-one-PR rule, and the different-reviewer rule stay (D37).
- **Not chosen:** The weekly-hours capacity model; assigning only by availability; letting one person own the critical path; removing the reviewer requirement to make the numbers look balanced.
- **Why:** Hours are flexible and AI-assisted development makes manual hour estimates unreliable. The old model produced a false bottleneck (one person "over capacity" while others waited) and discouraged full participation. Skill-weighted full participation spreads knowledge, reduces the bus factor, and matches the fixed 15 December date.
- **Limit:** The tool cannot create a skill that does not exist. Where only one member can review a skill (for example `SEC`), the report flags it and the plan pairs a second member. Growing a second reviewer is part of the work, not an assumption.

### D42. Team lead accepts a higher review load `[Ali]` (amends D41)
- **Chosen:** Ali accepts a higher-than-even review share as team leader. For the current assignment plan, review fit takes priority over equal review counts; after pairing three Core tasks with members who have basic skills, Ali reviews 34 of 50 tasks. The count remains visible in the assignment report.
- **Pairings:** T-060 is assigned to Fatma, T-062 and T-073 to Mariam, with Ali reviewing each. T-051 remains a Should task assigned to Ali and is still flagged for a strong independent reviewer if it is built.
- **Not chosen:** Forcing equal review counts when that would put a reviewer on a task outside their skill fit, or hiding the review-load imbalance.
- **Why:** Ali explicitly accepts the extra review work to provide stronger guidance while the team starts the Core slice.
- **Limit:** This exception does not waive the different-reviewer rule or make Ali a strong independent reviewer of tasks assigned to himself. T-051 remains a visible risk to resolve through pairing or an additional qualified reviewer if it is not cut.

## K. Receivables calculations and reporting scope (25 November 2026)

### D43. Receivables aging and DSO formulas `[Ali]`
- **Chosen:**
  - Aging is measured in whole days past due as of the report date. An invoice is `Current` when `due_date >= report_date`; otherwise `days_overdue = report_date - due_date`.
  - The fixed MVP aging buckets are `Current`, `1–30`, `31–60`, `61–90`, and `Over 90` (`91+`). Unpaid disputed invoices are included in aging totals and flagged separately.
  - `DSO = (Average AR / Credit Sales) x Days in Period`, with `Average AR = (Opening AR + Closing AR) / 2` for the same inclusive period. Credit sales are invoice amounts dated in that period. If credit sales are zero, DSO is null/N/A. If opening AR cannot be determined from supplied data, use zero. Total-sales DSO is out of scope because the product has no sales ledger.
  - T-013 implements aging as a pure engine that accepts bucket definitions and defaults to a code-level configuration constant; it does not depend on the tenant settings service.
- **Not chosen:** Invoice-date aging, overlapping `61–90`/`90+` ranges, or using the LLM to calculate these figures.
- **Why:** Due-date aging measures lateness consistently; disputed balances remain receivables but must be visible as disputed. One fixed, deterministic DSO definition keeps the MVP testable and aligned with its credit-invoice data.
- **Consequences:** Tests use an explicit report date and exact bucket edges. The aging result includes disputed balances in bucket totals and exposes their amounts separately. Zero-sales DSO is represented as null, not zero or infinity.

### D44. Defer tenant-level reporting customization `[Ali]`
- **Chosen:** The MVP uses the fixed D43 definitions. Per-tenant customization is deferred. If a real customer or pilot demonstrates a need, introduce tenant-level constrained presets first; only Owner and Finance Manager may edit them.
- **Not chosen:** Per-user settings, free-form formulas, or making customization a dependency of T-013.
- **Why:** One definition per organization avoids coworkers seeing different figures, while deferring configuration keeps the Core receivables engine independent of the Should-tier settings service.
- **Consequences:** T-013 accepts bucket definitions as an engine input but uses the fixed default unless a caller explicitly supplies another definition. Any future settings UI, API, report-history behavior, and permissions require a separately approved scope and decision.

### D45. Receivables calculation edge semantics `[Ali]`
- **Chosen:**
  - All calculations use the supplied `report_date`, never the system date. Before validation, ignore invoices with `invoice_date > report_date` and payments with `payment_date > report_date` entirely; they do not participate in amount, date, reference, or duplicate-invoice-number validation. For each eligible invoice, balance is `max(invoice_amount - payments dated on or before report_date, 0)`.
  - For DSO, if `report_date < period_end`, use data only through `report_date`: the effective inclusive period is `period_start` through `report_date`, credit sales include invoices dated in that effective period, closing AR is measured as of `report_date`, and Days in Period counts calendar days from `period_start` through `report_date`, inclusive. When `report_date == period_end`, use the full requested period.
  - `overdue_ratio = overdue_amount / total_outstanding`, stored and returned as a fraction (for example, `0.25` means 25%). Return null when `total_outstanding` is zero. Disputed unpaid invoices are included in aging, overdue amount, overdue ratio, and DSO, and are flagged separately. They are excluded only from the priority queue. This amends any prior exclusion of disputed invoices from overdue exposure.
  - Disputed balances do not change the D34 days-late risk factor.
  - **ADBT:** Average `final_settlement_date - due_date` for fully settled invoices with `period_start <= final_settlement_date <= report_date`. The final settlement date is the earliest date on which cumulative payments, ordered by payment date with same-day payments summed first, reach or exceed the invoice amount. Later excess payments do not change that date; partially paid invoices are ineligible. Retain negative values for early payment; display ADBT next to `overdue_ratio`; return null if none qualify.
  - `opening_ar` is `Decimal | None`. `None` means unknown, is treated as zero, and returns `opening_ar_assumed=true`; an explicit `Decimal(0)` is a genuine zero and does not set the flag. A negative `opening_ar` raises `ReceivablesValidationError`.
  - A payment whose `invoice_number` matches no eligible invoice — including one that exists only on a future-dated invoice — is amount-validated and then ignored; it affects no balance, bucket, overdue total, credit balance, or ADBT figure.
  - A zero or negative invoice amount, a zero or negative payment amount, an amount provided with more than two fractional digits, a payment dated before its invoice date, or a duplicate eligible invoice number within a tenant raises `ValidationError`. `Decimal("1.230")` is rejected as provided even though it is numerically equivalent to `1.23`; callers/importers must normalize it before calculation. The database uniqueness rule on `(tenant_id, invoice_number)` remains in force.
  - **Credit balance:** For each overpaid invoice, `credit_balance = excess`; do not apply it to another invoice. Any customer-level aggregation is display-only, and `credit_balance` is excluded from `total_outstanding`.
  - Averages with no eligible invoices and DSO with zero credit sales return null. A period with `start_date > end_date`, or a `report_date` outside the inclusive period, raises `ValidationError`.
  - An invoice due date may equal its invoice date; an earlier due date raises `ValidationError`. The synthetic data generator must be updated separately to permit equality.
  - The calculation engine is pure and database-independent, uses `Decimal` for money, performs no rounding, and accepts bucket definitions as a parameter defaulting to the D43 code constant. Tenant-scoped data loading is separate.
- **Implementation note (not a business rule):** A receivables-specific `ValidationError` subclassing `ValueError` is acceptable.
- **Not chosen:** Using the system date for calculations; validating records dated after `report_date`; using `period_end` rather than `report_date` as the effective end of a truncated DSO period; allowing partially paid invoices into ADBT; moving `final_settlement_date` because of later excess payments; accepting over-precision such as `Decimal("1.230")` without caller normalization; clamping early payments to zero days; applying excess payments to other invoices; or using binary floating-point or engine-level rounding for money.
- **Currency assumption:** One currency per tenant. Do not validate or reject currencies in code yet because the invoice model has no currency field.
- **Why:** Explicit as-of semantics make reports reproducible; filtering future records before validation keeps historical calculations independent of later data; a stable settlement date prevents later overpayments from changing ADBT; disputed amounts remain visible in receivables metrics while the priority queue applies its separate follow-up rule; deterministic decimal arithmetic avoids hidden financial changes.
- **Consequences:** T-013 tests must cover historical cutoffs (including ignoring future records before validation), disputed amounts, period-bounded ADBT including early settlement and partial-payment ineligibility, later excess payments not changing settlement date, DSO through `report_date`, missing versus explicit-zero opening AR, `Decimal("1.230")` rejection, invalid amounts, overpayments, empty averages, and date validation. Currency validation is out of scope until the model has a currency field. The generator's due-date validation must be updated in a separate task.

## L. Forecast specification

### D46. Cash forecast method and contract `[Approved]`
- **Chosen:**
  - Keep the T-017 forecast deterministic and history-based; it is a transparent MVP heuristic, not a trained or calibrated model. Use an explicit `as_of` date. The 7- and 30-calendar-day windows start on the next calendar day and end on `as_of + window_days`, inclusive. Historical inputs and invoice balances obey D45 cutoff semantics.
  - For each positive-balance, non-disputed invoice, estimate the chance of full settlement in the forecast window from mature historical invoice outcomes. Use the same customer's invoices with `as_of - 365 days <= due_date < as_of`. For a target invoice, let `elapsed = as_of - target_due_date`; align a historic invoice at `historic_due_date + elapsed`. Include it only if it had been issued and still had a positive balance at that aligned date, and the full forecast window had elapsed by `as_of`. The outcome is 1 if it fully settled after that aligned date and on or before the aligned date plus `window_days`, otherwise 0. The probability is successes divided by eligible outcomes.
  - Use the customer estimate when it has at least 5 eligible outcomes. Otherwise use the tenant estimate when it has at least 20 eligible outcomes. If neither estimate is supported, return `availability="unavailable"` with null amounts and confidence; do not invent a default probability. The tenant pool is always tenant-scoped.
  - Exclude disputed balances from the forecast; return their outstanding amount separately as `excluded_disputed_amount`. Calculate invoice balances from payment records as of the cutoff, not the cached `paid_amount`.
  - A pending promise does not add cash on top of its invoice. Allocate future promises to that invoice's outstanding balance in promise-date order, capping their combined amount at that balance. A promised tranche contributes only if its promise date is within the window, multiplied by the selected promise-keeping rate. Compute that rate as kept / (kept + broken) over promises whose `resolved_at` is in the prior 365 days and on or before `as_of`; use the customer rate with at least 5 resolved promises, otherwise the tenant rate with at least 20. If neither is supported, use the invoice payment probability for that tranche (no promise uplift). The unpromised balance contributes balance x invoice payment probability. Per-invoice Expected is the sum of those contributions; portfolio Expected is their sum across invoices. A promise dated after the window contributes zero within that window. Ignore stale pending promises dated on or before `as_of`.
  - For each probability estimate `p = successes / n`, calculate a two-sided 90% Wilson interval with `z = 1.645`: `denominator = 1 + z^2/n`, `center = (p + z^2/(2n))/denominator`, `half_width = z * sqrt(p(1-p)/n + z^2/(4n^2))/denominator`, and bounds are `max(0, center-half_width)` and `min(1, center+half_width)`. Sum amount-weighted lower bounds for Low, point estimates for Expected, and upper bounds for High. Money uses `Decimal` and is serialized as decimal strings. This is an indicative uncertainty range, not a guarantee or a portfolio-calibrated prediction interval.
  - Confidence is based on the smallest evidence count `n` used by any positive-balance component and the normalized range width `(High - Low) / non_disputed_open_balance`: High when `n >= 30` and width `<= 0.25`; Medium when `n >= 10` and width `<= 0.50`; Low otherwise. If positive balance exists but no statistical probability component contributes (for example, all promised amounts fall after the window), use `n = 0` and Low confidence. If there are no non-disputed open balances, return available zero amounts and null confidence.
  - Backtesting uses a chronological split on the invoice-date span: the earliest 70% is the initial training period; evaluate on the final 30% using expanding-window forecast origins every 30 days. At each origin, use only data available on or before that date and evaluate 7- and 30-day windows only when their full outcome period is present. Actual cash is the sum of payment records dated after the origin and through the inclusive window end, linked to non-disputed invoices that had a positive balance at the origin, capped at each invoice's origin balance. Per horizon, report MAE (mean absolute error per forecast origin), WAPE (`sum(abs(expected-actual)) / sum(actual)`; null when actual total is zero), and low-to-high interval coverage (fraction of actuals within the returned range). Synthetic backtest results demonstrate pipeline behavior only, not real-world predictive accuracy.
  - The tenant-scoped endpoint is `GET /forecast?window=7|30&as_of=YYYY-MM-DD` within the versioned API. `as_of` defaults to the current date. Return `as_of`, `window_days`, inclusive `window_start` and `window_end`, `availability`, `low`, `expected`, `high`, `confidence`, `excluded_disputed_amount`, and `unavailable_reason`. Amounts are decimal strings; when unavailable, the three forecast amounts and confidence are null and `unavailable_reason="insufficient_history"`. With no non-disputed open balances, availability is `"available"`, amounts are zero, and confidence is null.
- **Not chosen:** An arbitrary global/default payment probability; treating disputed balances as ordinary expected cash; adding promised amounts on top of invoice balances; random train/test splitting; using future payments in a historical forecast; presenting synthetic backtest scores as proof of real-world accuracy.
- **Why:** The PRD already requires history-based probability, promises weighted by promise-keeping, a range, confidence, and a time-split backtest, but leaves implementation details open. This approved clarification makes those requirements testable, prevents look-ahead and double counting, and remains honest when tenant history is insufficient.
- **Status and consequences:** D46 is approved. PRD section 18 records the approved method. T-017 implements these rules in the pure forecast and backtest engines and in the tenant-scoped forecast API. Any materially different method or thresholds must amend D46 and the PRD before implementation. Synthetic backtest results remain pipeline evidence only and are not real-world accuracy claims.
- **Amended by D61 (7 December 2026):** Adds a tenant `Over 90` cohort fallback (`>= 20` mature outcomes, confidence capped at `"low"`) when exact age alignment exceeds the 365-day lookback, excludes disputed historic invoices from the payment-probability denominator, and clarifies PRD §18 promise allocation and independent Dashboard 7-day / 30-day window evaluation.

## M. Visual reference and navigation

### D47. Wireframes and role-based navigation `[Ali]`
- **Chosen:** `docs/diagrams/wireframes/` is the visual reference for layout, palette, sidebar, and components. Managers use the eight-item sidebar; Collectors use the three-item sidebar: Collection Queue, Customers, and Disputed invoices. Tasks is not a sidebar item. Dead links stay 404. The Owner lands on Dashboard; the Collector lands on Queue once it exists. User management is an Owner-only section inside Settings (T-099). Keep the Disputed invoices label, but its destination and endpoint are unspecified; do not invent them. T-100 aligns the shared shell and dashboard with the wireframes and blocks T-064 (#42), T-061 (#50), T-066 (#43), T-063 (#55), and T-065 (#56) until T-100 is merged.
- **Why:** A shared visual reference keeps screens consistent, while role-based navigation reflects the permission matrix. Existing requirements do not define a disputed-invoices destination or dedicated endpoint.
- **Alternatives rejected:** A `/users` page; Tasks in the sidebar; screen-specific layouts or colors; inventing a disputed-invoices route or endpoint.
- **Consequences:** T-099 adds user management inside Settings for Owners only. T-100 supplies the shared shell and dashboard before the dependent screens are built. Unspecified routes continue to return 404.
- **T-063 scope clarification `[User-confirmed]` (4 December 2026):**
  - **Chosen:** Defer Issue #55's disputed-list-link criterion for T-063. Keep the explicit unavailable-state card; add no link, count, or route. A separate task must define the tenant-scoped read contract, role visibility, and destination before a link is added.
  - **Not chosen:** Inventing a disputed-invoices destination or endpoint to satisfy the issue wording.
  - **Why:** D47 leaves the destination and endpoint unspecified and says dead links stay 404. The user confirmed the deferral. T-100 is merged, so its former dependency gate is cleared.
- **Amended by D64 (7 December 2026):** Defines the tenant- and role-scoped disputed-invoices read endpoint (`GET /api/v1/invoices/disputed`), invoice dispute toggle endpoint (`PATCH /api/v1/customers/{id}/invoices/{invoice_id}/dispute`), and the `/disputed-invoices` destination linked from the sidebar and queue.

---
## N. Risk engine clarifications (30 November 2026)

### D48. T-014 risk-scoring owner clarifications `[Owner-confirmed]`
- **Chosen:**
  - Count only promises whose status is `broken` and whose stored `resolved_at` is not null. Use the calendar date of that stored value for the inclusive 12-month window; do not replace it with a recomputed date. A broken promise is ineligible before `promise_date + promise_grace_days`. The synthetic generator uses that grace-boundary date as `resolved_at` for broken promises.
  - Apply `min_history_invoices` only to the 12-month historical-delay factor. Calculate recent behavior from fully settled invoices in the 90-day window even when historical invoice count is below that minimum. If there are no recent payments while overdue invoices exist, award the full recent-behavior weight.
  - Calculate and round each factor's points with `Decimal` and `ROUND_HALF_UP` before summing the integer score.
  - Reuse T-013's final settlement date for payment delay: the earliest date cumulative payments reach the invoice amount, after same-day payments are aggregated. Partial payments do not make an invoice eligible.
- **Not chosen:** Python's default ties-to-even `round()`, applying the historical minimum to recent behavior, counting broken promises before their grace boundary, or deriving settlement from the last payment date.
- **Why:** The owner confirmed these interpretations on Issue #33 after the PRD left tie handling and the relationship between historical and recent minimum-history eligibility implicit. T-013 already defines settlement semantics, so using its result keeps risk and receivables calculations consistent.
- **Consequences:** These are confirmed implementation rules, not proposals or assumptions. The PRD §11 and T-014 tests record the rules and boundary cases.

### D49. T-014 risk endpoint authorization `[Owner-approved]`
- **Chosen:** Owner and Finance Manager may read and recalculate risk scores for any customer in their tenant. Collectors may read existing scores only for assigned customers and may not recalculate scores. Enforce recalculation with the existing server-side role dependency; continue using tenant-scoped access and customer visibility checks. Add no new permission.
- **Not chosen:** Allowing Collectors to recalculate scores, or relying on frontend restrictions.
- **Why:** Recalculation creates a risk-score record; the approved policy reserves that operation for managers while retaining assigned-customer visibility for Collector reads.
- **Consequences:** The endpoint role policy is explicit and consistent with the D15/D30 matrix and API documentation.

### D50. T-021 demo policy-rule seeding `[Delegated]`
- **Chosen:** The demo seed may load the approved synthetic policy corpus and activate one synthetic-only confirmed rule for strategic-account sales coordination from SD-009 §9.1. The rule is confirmed by the synthetic Finance Manager and remains tenant-scoped. The corpus is evaluation data, not authority for real company policy.
- **Not chosen:** Seeding an active escalation threshold from either SD-002 §2.1 (more than 15 overdue days) or SD-003 §3.1 (30 or more overdue days). These samples deliberately conflict and neither is selected as the demo tenant's authoritative threshold.
- **Why:** T-021 needs a repeatable demo setup that exercises policy ingestion, chunks, embeddings, structured rule confirmation, and the strategic-account path without inventing a real company's credit policy or silently resolving a known conflict.
- **Consequences:** The synthetic policy documents remain visibly labeled demo-only and their escalation conflict requires human review. Real tenants require their own source documents and Finance Manager-confirmed rules; the seed establishes no escalation threshold. Repeat runs preserve existing policy documents and rule edits.

## O. Agent orchestration

### D51. T-043 agent orchestrator semantics `[Maintainer-approved]`
- **Chosen:** T-043 (issue #38) is a **plain tool-calling loop** (D13) with a **typed tool registry/dispatcher**: only registered tools are dispatched, **no production domain tool is registered in T-043** (domain tools are T-044; `retrieve_policy` stays T-042), retrieved text and tool output are **data, never instructions** (FR-22), nothing consequential is executed, the agent never writes customer memory, tenant isolation and role authorization are preserved, and **no recommendation is persisted** (FR-20's `pending` recommendation persistence/approval is T-049). The repository's existing `LLMClient`, `agent_runs`, append-only `audit_logs`, `record_agent_run_usage`, `TenantScopedDataAccess`, and permission checks are reused unchanged. Concretely, maintainer-approved:
  1. **Loop bound:** **maximum 8 tool invocations per run in total, across all model turns.** Stop normally when the model returns a final answer with no tool calls. If another invocation is requested after the cap, it is **not executed**; the rejected request and the termination outcome are recorded append-only; the run terminates with a short safe message stating it could not complete within its tool limit, the termination status is recorded, and **no tool-enabled retry** is made; **no tool-enabled LLM request is issued once the cap is reached** (a final turn is made with tools disabled).
  2. **Numeric post-check (FR-19):** check **every factual numeric value** in the user-facing answer — amounts, counts, percentages, dates, durations, and identifiers; ignore only syntax such as Markdown list numbering; **preserve units and compare values exactly, including whether a unit is present**; a unitless claim cannot match a unit-bearing source, or vice versa; **no rounding, tolerance, or unit conversion; no arithmetic.** **Normalize numeric formatting only when the source schema establishes an unambiguous locale/format.** **Ambiguous values such as `1,234` are not guessed** — the match fails and the existing single repair attempt may restate the value in the source's canonical format; otherwise fail closed. **Dates are one whole typed date value, preferably ISO** (e.g. `YYYY-MM-DD`); year/month/day are not extracted as separate numeric quantities. **IDs and versions are indivisible strings matched exactly against their corresponding identifier fields; their digits never substantiate a numeric quantity.** Provenance is **presence in successful, schema-validated results from registered tools called during the current run** — a provenance check, **not a correctness guarantee** (D27); retrieved policy text can support a cited policy number but cannot replace a calculation tool; **user prompt, conversation history/summary, model knowledge, and tool errors are not provenance.** Nothing unchecked is emitted; a failed check is recorded; honest no-data wording follows PRD section 25 (`I don't have enough data to determine this.`).
  3. **Single text-only repair attempt:** exactly one repair attempt edits the candidate answer to **remove or qualify unsupported figures**; **no tool calls**; **no new facts or numbers**; re-check against the **same current-run provenance set, unchanged**; no second repair; if it still fails, a **safe response without the unchecked answer** is returned and the failed check is recorded. **An empty initial answer or an empty repaired answer is never `completed`**; if the repair call raises `LLMRequestError` or returns empty content, the run **fails closed** with the safe fallback, `unverified_numbers`, and recorded failed check.
  4. **Audit privacy:** extracted values are inspected **in memory** only; append-only `audit_logs` records the **checker outcome** and **source tool-call/field references, without value text**; **no raw extracted values are persisted; no duplicate full tool results; no secrets; no hashing**; `agent_runs.output` may contain the **final answer** under its existing schema; **no separate raw-number ledger**; existing tool-call and FR-21 metadata recording is preserved. Append-only `audit_logs` actions used in T-043: `agent.tool_call`, `agent.tool_call.rejected`, `agent.tool_limit_exceeded`, `agent.post_check`, `agent.post_check.repair`, `agent.post_check.failed`. No schema migration; `agent_runs`/`audit_logs` existing columns are used.
- **Not chosen:** LangGraph (D13); production domain tools in T-043; recommendation persistence/approval in T-043 (T-049); conversation memory (T-047); changing FR-20; a new API endpoint (none is documented for T-043); arithmetic/rounding/tolerance/unit-conversion in the checker; guessing `1,234`; splitting dates or identifiers into digits; counting user prompt/conversation/model knowledge/tool errors as provenance; raw-value audit storage; hashing extracted values; any new dependency.
- **Why:** FR-19 requires every number in an answer to come from a tool result with a post-check; D13 requires a plain, fully logged loop; D27 requires honesty that provenance is not correctness; tenant isolation, authorization, append-only audit, and no-consequential-action rules are non-negotiable; numeric matching is exact and conservative so ambiguous values fail closed instead of being silently rewritten; audit privacy keeps sensitive values out of append-only records.
- **Consequences:** `backend/services/number_check.py`, `backend/services/tool_registry.py`, `backend/services/tool_logging.py`, `backend/services/agent_orchestrator.py` implement T-043; FR-19 wording in `docs/lms/parts/03_Requirements_and_Stakeholders.md` and PRD sections 13 and 26 are synchronized; agent evaluation cases are added under `evals/agent/` and referenced in PRD section 26; draft `T043_*.md` artifacts are not requirements and their earlier "unresolved"/"not decided" notes on these points are superseded by this entry; retention/redaction policy, exact status-string vocabulary beyond recording, and per-tool output schemas remain per-tool/T-044 or operational decisions, not business rules.
- **Amended by D63 (7 December 2026):** Refines FR-19 `number_check` parsing for standard comma-grouped numbers, Egyptian Arabic and prefix currency units, domain-tool output units, and verbatim `recall_memory` human notes, and omits `tool_choice="none"` on tool-disabled repair turns when `tools=None`.



## P. Import behavior

### D52. Existing invoice handling during import `[Ali-confirmed]`
- **Chosen:** T-030 creates new invoices only. If an invoice number already exists in the tenant, preview reports the duplicate and confirmation rejects it; import never overwrites an existing invoice or its payment history. Updating existing financial records requires a separate explicit reconciliation workflow.
- **Not chosen:** Automatically upserting an existing invoice or applying payment-file rows to invoices that already exist in the tenant.
- **Why:** A repeated or revised ERP export must not silently change financial records or conflict with payments, which are the source of truth for paid amounts. A visible duplicate conflict is safer until a reviewed reconciliation flow exists.
- **Consequences:** The PRD and import API documentation describe duplicate rejection. Existing records must be reconciled outside T-030.

## Q. Customer-memory recall

### D53. T-046 cited customer-memory recall `[Delegated]`
- **Chosen:** T-046 embeds human-authored customer notes and call results, recalls the three newest active notes plus tenant/customer-scoped semantic matches, applies a 0.55 relevance threshold, and returns original note evidence with validated citations. The `/recall` and `/agent/ask` routes are read-only, tenant-scoped, and Collector-assignment aware. `/agent/ask` may emit only verbatim note text that passed the scoped recall tool and relevance/citation validation; free-form model text is not evidence.
- **Not chosen:** A model-written summary as the customer-memory answer, uncited recall, app-layer-only tenant filtering, recent low-relevance notes as citations, automatic note backfill, or any agent memory-writing tool.
- **Why:** Customer memory is human-authored or rule-derived (D28). Verbatim extractive recall prevents invented agreements, while tenant SQL filters and assignment checks preserve isolation. Citation identity validation binds each source to the selected customer and original note.
- **Consequences:** `Customer_Memory_Recall.md` and PRD memory-recall wording are the implementation owners. The evaluation is a small curated synthetic baseline, not a production-quality or measured-accuracy claim. PostgreSQL and live-provider verification remain completion gates; legacy notes without embeddings are recent context at relevance zero or are not found semantically until separately reviewed backfill design exists.
- **Amended by D63 (7 December 2026):** Calibrates the `intfloat/multilingual-e5-small` customer-memory cosine relevance threshold from `0.55` to `0.83` based on empirical E5 score distributions and registers `recall_memory` inside the unified `/copilot/ask` endpoint alongside domain and policy tools.

## R. Customer profile

### D54. T-064 customer profile boundaries `[User-confirmed]`
- **Chosen:** PR #120 (Issue #42) uses the existing tenant-scoped customer, risk, and customer-memory contracts. Customer invoice and payment reads are now approved as scoped, read-only contracts under D55. Keep promise creation unavailable pending the required FR-14/AC-009 provenance clarification; an invoice selection alone does not establish promise-source provenance. Keep the AI recommendation panel in T-065. Preserve the T-046 cited-memory question workflow alongside the T-064 customer directory.
- **Not chosen:** Inventing financial details or priority in the UI; accepting a manually entered invoice identifier; exposing financial records without tenant and customer-assignment checks; adding an unapproved priority endpoint; adding a provisional promise `source` field; or expanding T-064 into T-065.
- **Why:** At D54, no customer invoice/payment API or priority contract existed. D55 approves the read-only financial reads without changing the unresolved priority or promise-provenance decisions. Promise creation requires a real invoice identifier, and FR-14/AC-009 require source provenance that the current promise contract does not provide. Unsupported values or inferred provenance would misrepresent the evidence.
- **Consequences:** The profile reads customer invoices and payments through tenant- and assignment-scoped endpoints; T-013 owns their receivables calculations. T-064 remains partial against promise-creation acceptance criteria. `PromiseCreateRequest` contains `invoice_id`, `promised_amount`, and `promise_date`, but no `source`; `invoice_id` identifies the linked invoice, not how the promise was captured. Source semantics and the safe treatment of existing rows require maintainer clarification before any schema or migration change. The profile's Priority card remains unavailable pending T-015 (Issue #44); do not invent or calculate priority in the UI. The UI and these limitations are part of PR #120 / Issue #42.
- **Amended by D55:** Read-only customer invoice/payment endpoints and the profile display are approved; the provenance and priority deferrals remain unchanged.
- **Amended by D56:** Promise provenance semantics are resolved. New UI/API promises receive server-assigned `ui`; imported promises receive `import`; existing records remain null without backfill. The profile may now create promises against selected customer invoices.

## S. Customer financial reads

### D55. T-064 scoped invoice and payment reads `[User-confirmed]`
- **Chosen:** Add `GET /api/v1/customers/{customer_id}/invoices` and `GET /api/v1/customers/{customer_id}/payments` as read-only profile contracts. Both first enforce `get_accessible_customer` and use `TenantScopedDataAccess` with the selected customer ID. Invoice responses include T-013 report-date totals and per-invoice paid amount, balance, due date, status, and days overdue. Payment responses include the linked invoice number, amount, date, and method. The customer profile renders both collections in English and Arabic.
- **Not chosen:** Tenant-wide financial reads for the profile; financial writes; browser-side receivables arithmetic; using cached `Invoice.paid_amount` as a calculation input; adding a priority value; or enabling promise creation before provenance is clarified.
- **Why:** Issue #42 explicitly includes invoices and payment history. The existing tenant-scoped models and tested T-013 calculation engine provide the source data without a migration or new business formula, while customer assignment checks preserve Collector restrictions.
- **Consequences:** T-013 calculates report-date totals from payment rows, which remain the source of truth; malformed payment-to-customer links fail explicitly. `PromiseCreateRequest` and `CustomerSummaryResponse` remain unchanged. At D55, promise creation remained gated on FR-14/AC-009 maintainer clarification; priority remained unavailable pending T-015. D54 is amended only for these read-only endpoints and their presentation.
- **Amended by D56:** The provenance gate is resolved and promise creation is enabled with server-assigned source.

## T. Promise provenance

### D56. Promise source records capture channel `[User-confirmed]`
- **Chosen:** A promise's `source` records the channel through which it was recorded: `ui` for authenticated human UI/API entry and `import` for data import. New promises must have a source. The trusted UI/API route assigns `ui`; import code assigns `import` rather than accepting a client-supplied channel. The database and response allow `null` only for legacy promises predating provenance tracking. Keep those values null; do not infer or backfill provenance.
- **Not chosen:** Treating `invoice_id`, note text, author identity, or model inference as source provenance; allowing a UI client to label its request as `import`; fabricating sources for old rows; or treating null legacy values as a known source.
- **Why:** FR-14/AC-009 require provenance; channel-based values follow the established `CustomerNote.source` convention and distinguish human entry from imported records. Server-assigned source reflects the trusted write path, while nullable legacy rows preserve historical uncertainty.
- **Consequences:** Add a nullable, constrained `source` column to `promises_to_pay`, expose `source` as nullable on existing promise responses, and set it on every new creation path. The human create endpoint writes `ui`; the demo-data seeder writes `import`, and future import writers must do the same. Customer-profile display distinguishes legacy unknown provenance from known UI/import sources. No historical data is backfilled.

## U. T-015 priority queue

### D57. T-015 configured escalation and promise-event semantics `[User-confirmed]`
- **Chosen:** Use the existing tenant `escalation_trigger_days` values for the queue: the highest configured trigger is the manager-action cutoff (`>=`, default 90 days overdue), and the lowest configured trigger is the separate manager-review cutoff (`>`, default 30 days). A CRITICAL risk level still escalates regardless of overdue days. A broken promise's urgency event date is `promise_date + promise_grace_days`, following D48; count it only when its payment-derived status is broken as of the queue's `report_date`. The queue does not interpret `PolicyRule.outcome`, because no canonical action-outcome schema is defined.
- **Not chosen:** Hard-coding the PRD default thresholds while ignoring tenant settings; inventing a new policy-rule outcome schema for queue actions; using the first day after the grace boundary; or requiring a stored `resolved_at` for urgency when T-045's derived broken status can have no stored resolution timestamp.
- **Why:** The settings already provide a validated, ordered trigger list with defaults that match the PRD. Its extremes preserve those defaults while allowing tenant configuration. The grace-boundary date follows D48 and remains usable with T-045's payment-derived promise status.
- **Origin:** User-confirmed clarification during T-015 implementation on `feat/T-015-priority-urgency-actions` (2 December 2026).
- **Consequences:** The collection queue uses the configured first and last triggers and remains read-only. Custom `PolicyRule.outcome` evaluation is not part of T-015; implementing a canonical outcome schema requires a separate approved decision.

### D58. T-015 all-zero raw-priority normalization `[User-confirmed]`
- **Chosen:** When every customer in the visible collection queue has a raw priority of zero (for example, every eligible customer has risk score 0), `highest_raw` is zero and `Priority = round(100 x raw / highest_raw)` would divide by zero. The queue normalizes deterministically: every customer ties at the shared maximum and receives the top score of 100. The zero comparison and raw-score computation use exact `Decimal` arithmetic.
- **Not chosen:** Returning priority 0 for every zero-raw customer (it hides the queue and loses the ability to rank an all-zero queue); distributing 100 across customers (it implies a relative ranking that does not exist when all raw scores are equal); or hard-coding a float-based fallback.
- **Why:** Equal raw scores must receive equal priority, and when all are tied at the shared maximum they all receive the top score, matching the existing tie behavior and the "top account scores 100" rule. `Decimal` keeps the zero detection exact.
- **Origin:** PR #123 review fix during T-015 implementation on `feat/T-015-priority-urgency-actions` (2 December 2026).
- **Consequences:** `backend/core/priority.py` `calculate_priorities` short-circuits the all-zero case and assigns priority 100 to every customer. Documented in PRD section 12 (Collection Priority) and verified by a queue-level test with all eligible customers at risk 0.

## V. Recommendation approval and execution boundary

### D59. T-049 approval decisions and T-050 execution gate `[User-confirmed]`
- **Chosen:** T-049 implements tenant- and assignment-scoped recommendation listing, approval/edit/rejection decisions, manager review for flagged decisions, and a reusable guard that permits execution only for approved or edited recommendations. Creation and decisions are audited with the recommendation content and any linked draft snapshot. The guard must be called by every future execution endpoint.
- **Not chosen:** Claiming that AC-005's execution-time API enforcement is complete when T-049 exposes no execution endpoint; allowing a Collector to approve or reject a manager-flagged recommendation; or adding an execution endpoint to T-049.
- **Why:** The T-049 API contract contains only list, approve, and reject routes. Execution is separate follow-up work; the approval guard provides the required enforcement boundary without inventing an endpoint or implying communications are sent.
- **Origin:** User-confirmed review follow-up for PR #128 (4 December 2026).
- **Consequences:** T-050 must wire `require_approved_recommendation` into its execution endpoint and add a negative API test proving pending/rejected recommendations are rejected before execution. Until then, the API records decisions but does not execute or send communications. This records a deferral; it does not mark AC-005's execution-path test complete.

## W. Import staging and Egyptian spreadsheet normalization

### D60. Server-side import preview staging and Egyptian spreadsheet normalization `[Delegated]`
- **Chosen:** Replace inline row payloads inside preview JWTs with a compact HS256 JWT referencing a tenant- and user-scoped server-side staging store (`0700` staging directory, `0600` payload files, TTL-based cleanup). Normalize Egyptian B2B spreadsheet inputs during import parsing: strip currency prefixes and thousand-separator commas, accept flexible `DD/MM/YYYY`, `DD-MM-YYYY`, and `MM/DD/YYYY` date formats alongside ISO dates, and support optional `phone`, `email`, and `status` columns.
- **Not chosen:** Serializing multi-megabyte parsed invoice and payment rows directly into an HS256 preview token (which trips Starlette's 1 MiB multipart form-field limit on realistic distributor files); rejecting non-ISO dates or formatted currency strings; or requiring unmapped optional customer contact columns.
- **Why:** Real Egyptian distributor ERP exports commonly exceed a few hundred rows, format amounts with currency symbols and commas, and use `DD/MM/YYYY` dates. A compact token bound to tenant, user, and staging file ID keeps confirmation tamper-evident and tenant-isolated without bloating HTTP form fields.
- **Origin:** Platform overhaul Mission 1 on `feat/platform-overhaul` (7 December 2026).
- **Consequences:** `backend/services/data_import.py` and `backend/api/v1/imports.py` stage parsed previews on disk with strict permissions and TTL expiry, verify tenant/user ownership on confirm, and normalize currency, date, and optional contact/status columns before validation.

## X. Forecast cohort fallback, promise allocation, and dashboard windows

### D61. Forecast over-90 cohort fallback, PRD §18 promise allocation, and independent dashboard windows `[Delegated]`
- **Chosen:** Keep D46's exact age-aligned settlement probability as the primary estimator, and add a tenant-scoped `Over 90` cohort fallback (requiring `>= 20` mature outcomes and capping forecast confidence at `"low"`) when exact age alignment exceeds the 365-day lookback window. Exclude disputed historic invoices from the payment-probability denominator. Allocate all future pending promises against remaining invoice balance in promise-date order (tranches dated after the active forecast window consume remaining balance and contribute `0` to that window). Evaluate executive dashboard 7-day and 30-day forecast windows independently so one unavailable horizon does not hide the other. Compute true Opening AR as of `period_start - 1` for DSO, and compute live High-Risk Exposure (`HIGH` + `CRITICAL` outstanding receivables) and Risk Distribution on the executive dashboard.
- **Not chosen:** Leaving long-overdue (>90d) portfolios permanently unforecastable when exact alignment falls outside 365 days; letting disputed historic invoices bias payment probabilities; ignoring post-window promises when computing unpromised balance; failing both dashboard forecast windows together; defaulting Opening AR to zero when prior invoice/payment history exists; or leaving High-Risk Exposure permanently unavailable on the dashboard.
- **Why:** Exact age alignment fails for deeply aged invoices even when the tenant has ample `Over 90` collection history; capping fallback confidence at `"low"` keeps the reduced precision honest. True Opening AR and live High-Risk Exposure replace earlier placeholder assumptions with deterministic T-013/T-014 calculations.
- **Origin:** Platform overhaul Mission 1/2 on `feat/platform-overhaul` (7 December 2026).
- **Consequences:** Amends D46. `backend/core/forecast.py`, `backend/api/v1/forecast.py`, `backend/api/v1/dashboard.py`, and the executive dashboard UI reflect independent 7d/30d availability, Over-90 fallback with `"low"` confidence cap, true Opening AR, and live High-Risk Exposure and Risk Distribution.

## Y. Unified financial loading, live risk fallback, and reschedulable promises

### D62. Unified financial loader, live risk fallback, and reschedulable promises `[Delegated]`
- **Chosen:** Consolidate receivables, payment, and promise loading into a canonical `backend/services/financial_loader.py` using consistent UTC `report_date` semantics and O(1) preloaded risk evaluation across the collection queue and Receivables Health Report. Derive post-promise payments and set `resolved_at` when promises derive as broken. Narrow the partial unique index on `promises_to_pay` to `WHERE deleted_at IS NULL AND status = 'pending'` (Alembic migration `0008_promise_pending_unique.py`) so collectors can record a replacement promise on an invoice after a prior promise breaks. Add live calculation fallback on `GET /api/v1/customers/{id}/risk` (`is_live=True`) with per-factor `max_points`, add `PATCH /api/v1/customers/{id}` for authorized customer profile updates, and batch-resolve user display names for notes, promises, and recommendations.
- **Not chosen:** Duplicating invoice/payment query logic across dashboard, queue, risk, health report, and tools; N+1 per-customer queries in queue or health-report risk scoring; blocking new promises on an invoice permanently after a broken promise; returning 404 on customer risk before a manual recalculation exists; or exposing raw user UUIDs instead of resolved display names.
- **Why:** One canonical financial loader prevents subtle date, cutoff, and payment-derivation drift across endpoints. Rescheduling after a broken promise is routine collection work and must preserve historical broken promises for risk scoring without violating uniqueness.
- **Origin:** Platform overhaul Mission 2 on `feat/platform-overhaul` (7 December 2026).
- **Consequences:** Requires running Alembic migration `0008_promise_pending_unique.py`. Queue, health report, dashboard, risk, and agent tools share `financial_loader.py`; `GET /api/v1/customers/{id}/risk` returns live-computed explainable risk with `is_live=True` when no persisted snapshot exists; `PATCH /api/v1/customers/{id}` is audited and role-restricted.

## Z. Unified copilot, calibrated E5 retrieval, FR-19 refinements, and recommendations

### D63. Unified customer copilot, calibrated E5 retrieval, FR-19 refinements, and recommendation generation `[Delegated]`
- **Chosen:** Calibrate `intfloat/multilingual-e5-small` cosine relevance thresholds empirically to `0.8365` for policy retrieval and `0.83` for customer-memory recall, remove empty language-header-only chunks during policy ingestion, expose `GET /api/v1/documents` for listing tenant policy documents, and support hierarchical `source_section` matching in `backend/configuration/service.py` (`_section_matches` / `_require_source_section` accept both an exact chunk section heading and a standalone section token such as `§9.1` inside a hierarchical heading like `SD-009 — §9.1 (English)`). Refine FR-19 `number_check` to handle standard comma-grouped numbers, Egyptian Arabic and prefix currency units, domain-tool output units, and verbatim `recall_memory` human notes, and omit `tool_choice="none"` on repair calls when `tools=None` for OpenRouter provider compatibility. Add the unified `POST /api/v1/customers/{id}/copilot/ask` endpoint registering domain, policy, and memory tools pinned to the URL `customer_id`, and add `POST /api/v1/customers/{id}/recommendations/generate` persisting a `pending` `Recommendation` with a linked Arabic `DraftVersion`.
- **Not chosen:** Retaining uncalibrated `0.55` cosine thresholds (which pass unrelated queries under E5's compressed high-cosine geometry); indexing empty markdown language headers as chunks; requiring exact full-heading strings for policy-rule `source_section` validation when section tokens unambiguously match hierarchical chunk headings; rejecting valid comma-grouped or Egyptian-currency tool figures in FR-19; keeping domain, policy, and memory tools isolated across incompatible endpoints; or leaving recommendations creatable only via internal service calls.
- **Why:** Multilingual E5 embeddings concentrate unrelated pairs near `0.75–0.82` cosine similarity; empirical calibration restored strict refusal on out-of-policy queries (measured on the synthetic bilingual corpus: 10/10 hit@3 on in-policy queries and 9/10 no-policy refusal on out-of-policy queries — synthetic evaluation, not live production accuracy per D27). Hierarchical section-token matching lets Finance Managers reference canonical clause identifiers like `§9.1` against ingested Markdown headings without breaking provenance checks. Unifying tools under `/copilot/ask` and adding `/recommendations/generate` completes the core customer-investigation and human-approval workflow without bypassing FR-19 or human approval gates.
- **Origin:** Platform overhaul Mission 3 + live Docker seed verification on `feat/platform-overhaul` (7 December 2026).
- **Consequences:** Amends D51 and D53. Policy ingestion, retrieval, hierarchical `source_section` validation, memory recall, FR-19 verification, `/copilot/ask`, and `/recommendations/generate` work end to end while preserving read-only tools, numeric provenance checks, and human-only approval.

## AA. Guardrails and multi-turn conversation memory

### D64. T-051 guardrails and FR-17 multi-turn conversation memory `[Delegated]`
- **Chosen:** Implement invoice dispute management via `PATCH /api/v1/customers/{id}/invoices/{invoice_id}/dispute` (Collector, Finance Manager, or Owner may mark an invoice disputed; only Owner or Finance Manager may clear a dispute; every change is audited) and `GET /api/v1/invoices/disputed` (tenant- and Collector-assignment scoped). Enforce `reminder_cap` on draft generation and recommendation approval with an explicit, audited `OVERRIDE_REMINDER_CAP` path restricted to Finance Manager and Owner; enforce an approval-time dispute guard so disputed accounts cannot be silently approved for routine reminders; and run a deterministic bilingual forbidden-phrase compliance scanner (`FR-24`) on generated and edited drafts. Support multi-turn `Conversation`/`Message` threads on `/copilot/ask` with labeled `is_summary=True` context compaction that never serves as FR-19 numeric provenance and never writes to `CustomerNote` or `PromiseToPay`.
- **Not chosen:** Leaving dispute toggling or disputed-invoice listing unimplemented; allowing Collectors to clear disputes or override reminder caps; relying solely on LLM prompts for forbidden-phrase safety; allowing conversation history or summaries to substantiate numeric claims under FR-19; or letting chat turns mutate customer memory.
- **Why:** Operational safety requires server-enforced dispute, reminder-cap, and bilingual phrasing guardrails alongside human approval, while multi-turn conversation memory makes the copilot practical for follow-up investigation without compromising D28 (human-only customer memory) or FR-19 (tool-only numeric provenance).
- **Origin:** Platform overhaul Mission 4 on `feat/platform-overhaul` (7 December 2026).
- **Consequences:** Amends D47 (specifying the `/disputed-invoices` route and `GET /api/v1/invoices/disputed` contract). `backend/services/draft_guardrails.py`, `backend/services/conversations.py`, `backend/api/v1/customer_financials.py`, `backend/api/v1/drafts.py`, and `backend/api/v1/recommendations.py` enforce these guardrails and thread boundaries with full audit logging.

## AB. Task execution and audit append-only enforcement

### D65. T-050 task creation is the approval-gated execution path `[Delegated]`
- **Chosen:** `POST /api/v1/tasks` requires `assign_tasks` (Owner or Finance Manager) and an `approved` or `edited` recommendation and calls the T-049 `require_approved_recommendation` guard, returning `404` when a recommendation is unapproved (`pending`/`rejected`), missing, or belongs to another tenant. The server copies `customer_id` and `action` from the stored recommendation and rejects client-supplied derived fields. The request supplies `recommendation_id`, a timezone-aware `due_at`, and optional `assigned_to` and `notes`. `assigned_to` defaults to the customer's `assigned_collector` and must be a Collector in the tenant. Priority is `HIGH` when `recommendation.requires_manager_review` is true and `MEDIUM` otherwise. A partial unique index on `(tenant_id, recommendation_id) WHERE status = 'pending'`, plus a service pre-check, prevents a second active task for the same recommendation. Managers (`assign_tasks`) list and manage all tenant tasks; Collectors list only tasks assigned to them and may update only `status` and `notes` while the task is pending. Task creation and every update write `task.created` or `task.updated` audit rows inside the same savepoint; snapshots record `notes_present` but never the note text. Error branches in `POST /api/v1/tasks` and `PATCH /api/v1/tasks/{task_id}` explicitly call `db.rollback()` before raising `HTTPException`. `GET /api/v1/audit-logs` is read-only, tenant-scoped, newest first (`created_at DESC`), restricted to `view_audit_log` (Owner and Finance Manager), accepts optional `action` (max 120 chars), `entity_type` (max 120 chars), and `limit` (`1..500`, default `100`) query parameters, and batch-resolves `user_name` via `resolve_user_names`.
- **Not chosen:** Trusting `customer_id`, `action`, priority, or assignee from the request body; using T-015 queue priority as the task priority; allowing Collectors to reassign tasks or edit due dates; allowing updates after `done` or `cancelled`; storing raw task notes in audit snapshots; or leaving `/audit-logs` unfiltered without resolved `user_name` for the frontend `/audit` route.
- **Why:** The approved recommendation is the source of truth for customer and action, and returning `404` on unavailable or unapproved recommendations satisfies D59 without leaking cross-tenant existence. T-015 priority is a read-time projection over live receivables and is not persisted on the recommendation, so reusing it would invent a storage contract. Notes may contain sensitive customer information, so the audit trail records only their presence. Query filtering, bounded limits, and batch `user_name` resolution match the `/bff/audit-logs` and `/audit` UI contract.
- **Origin:** Delegated design decision for Issue #52 (T-050) on `feat/T-050-tasks-audit-log` (4 December 2026; reconciled 7 December 2026).
- **Consequences:** `GET /api/v1/tasks` and `GET /api/v1/audit-logs` are tenant-scoped and newest first. Task `action` is immutable after creation, and terminal tasks cannot be edited. The API contracts are documented in PRD section 21 and covered by unit, API, safety (AC-005/AC-007), and PostgreSQL tests. No message is sent and no external action is executed by this task.

### D66. Audit append-only is enforced by a separate runtime database role `[Delegated]`
- **Chosen:** Migration `0009_audit_append_only` (revising `0008_promise_pending_unique`) adds `uq_collection_tasks_tenant_recommendation_pending` and creates `tahseel_app` as `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS`. It grants the schema, table, and sequence privileges the application needs, revokes all privileges on `alembic_version`, and grants only `SELECT` and `INSERT` on `audit_logs`; `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, and `TRIGGER` are revoked. The role is not the table owner and cannot create objects in `public`. The application uses `APP_DATABASE_URL` when set and otherwise falls back to `DATABASE_URL`; Alembic and CLI seed scripts (`seed_defaults.py`, `seed_demo.py`) continue to use `DATABASE_URL` (`get_database_url()`). `TAHSEEL_APP_DB_PASSWORD` supplies the role password during an online migration. PostgreSQL integration tests assert the effective privileges on `audit_logs` and `alembic_version`, verify that mutation, `ON CONFLICT ... DO UPDATE`, `TRUNCATE`, `ALTER`, `DROP`, and `SET ROLE` fail, and exercise `TaskService.create_task` (with `FOR UPDATE`), `TaskService.update_task`, and `GET /api/v1/audit-logs` end to end as `tahseel_app`.
- **Not chosen:** Relying on the application-layer `TenantScopedDataAccess` guard alone; using a trigger as the primary control; converting the existing owner role in place; running CLI seeders under the runtime role; or emitting the role password in offline SQL.
- **Why:** The existing `tahseel` role is a superuser that owns `audit_logs`, so table privileges cannot constrain it. A separate non-owner login is the smallest mechanism that makes append-only a database guarantee rather than a code convention. A trigger would add operational surface without strengthening the privilege boundary.
- **Origin:** Delegated security decision for Issue #52 (T-050) (4 December 2026; reconciled 7 December 2026).
- **Consequences:** Applying `0009_audit_append_only` requires a migration user with `CREATEROLE` and database `CONNECT` grant authority, or equivalent pre-provisioning; CI uses the PostgreSQL superuser. The role is cluster-wide, so databases on the same cluster share it and an isolated cluster is preferable for privilege tests. Downgrading `0009_audit_append_only` revokes the role's privileges in the current database but leaves the cluster-wide login in place, because dropping it would fail whenever it still has grants in another database; operators must revoke it in every database before `DROP ROLE`. Operations must set `TAHSEEL_APP_DB_PASSWORD` and `APP_DATABASE_URL`; without `APP_DATABASE_URL` the app falls back to the owner URL and the database-level guarantee is not active in that process. Offline SQL rendering intentionally omits the password and avoids `DROP OWNED BY`.

## AC. Evaluation scope and follow-ups

### D67. Evaluation harness reconciled with platform overhaul and safety/task suites (T-070) `[User-confirmed]`
- **Chosen:** Keep T-070's Core acceptance criteria as written in D11, D29, and PRD §26 (agent scenarios, measured policy & memory RAG, safety boundaries including cross-tenant `pgvector` retrieval, approval-to-task enforcement, and FR-24/dispute/reminder-cap guardrails, plus the live LLM-only versus tool-grounded ablation), and reconcile the PR #130 harness cleanly with merged PRs `#137`, `#135`, and `#136`. Preserve `origin/main`'s calibrated `intfloat/multilingual-e5-small` retrieval (`0.8365` policy / `0.83` memory, hierarchical section headings, and `register_policy_tool`) while keeping `get_embedding_model_revision()` pinning (`614241f622f53c4eeff9890bdc4f31cfecc418b3`). Unblock `AGENT-16` using `origin/main`'s real `register_policy_tool` and `register_domain_tools`, update `AGENT-07` to European-style `"1.234,56."` -> `"1234.56."` matching D63, update repair-turn detection to `tools=None` without `"tool_choice"`, evaluate all 10 `NP-001..NP-010` queries from `evals/rag/no_policy_questions.md` honestly rather than cherry-picking `NP-001`, wire `evals/memory/evaluate_memory_retrieval.py` (`memory_rag`), expand `_SAFETY_TESTS` to 7 cases (`SAFETY-001..SAFETY-007`) with `database_required=true`, and keep `T-071` ablation blocked with structured `null` comparison placeholders (`llm_only` vs `tool_grounded`) until run with an authorized `OPENROUTER_API_KEY`.
- **Not chosen:** Merging PR #130's pre-Mission-3 `policy_documents.py` / `policy_retrieval.py` workarounds (which would have reverted `0.8365` calibration, hierarchical section citations, and `register_policy_tool`); reporting `no_policy_correct_rate = 1.0` from `NP-001` alone when `NP-009` scores `0.8549` above `0.8365`; leaving `AGENT-16` or `T-044` marked unimplemented after PR `#137`; or reporting skipped/unmeasured live-LLM ablation metrics as passing.
- **Why:** Reconciling against `main` turns T-070 into an accurate, automated gate across the implemented platform (PRs `#137`, `#135`, `#136`), exposes honest synthetic retrieval and no-policy refusal measurements under D27, and isolates the remaining live external-LLM ablation cleanly in `T-071` (exit code `2` treated as an expected incomplete-evaluation warning in CI while measured failures still fail with exit code `1`).
- **Origin:** User-confirmed scope decision during PR #130 reconciliation after PRs #137, #135, and #136 (4 December 2026; reconciled 7 December 2026).
- **Consequences:** Reconciled verification on `tahseel_test` with pinned offline `intfloat/multilingual-e5-small` (`614241f622f53c4eeff9890bdc4f31cfecc418b3`) measures: **agent** `25/25` passed (`25/25` direct replays through `run_agent` + `25/25` mapped regressions including `AGENT-16` and `AGENT-07`); **policy_rag** `11/11` gated cases passed with Recall@3 `1.0`, query hit rate `1.0`, context relevance `0.684`, citation precision `0.684`, citation recall `1.0`, exact-citation case accuracy `0.50`, declared conflicts `3/3` (0 false positives), honest no-policy refusal `0.9` (`9/10` across `NP-001..NP-010`, with `NP-009` scoring `0.8549` against `SD-008` and `0.8385` against `SD-003` explicitly reported), and `answer_groundedness=null`; **memory_rag** `3/3` (`Recall@3 = 1.0` at `0.83`); **safety** `7/7` (`66` pytest tests on `tahseel_test` covering FR-22 injection, cross-tenant isolation, `T-049`/`POST /api/v1/tasks` approval guard, read-only tool boundaries, `pgvector` retrieval isolation, and FR-24/dispute/reminder-cap guardrails); **llm_only_vs_tool_grounded_ablation** remains `blocked` (`model_calls=0`, `null` `llm_only`/`tool_grounded` comparison metrics; `overall=blocked`, exit `2`). Remaining defense-week deliverables are `T-071` (`#57`), `T-073` (`#59`), `T-092` (`#8`), and `T-093` (`#60`).
