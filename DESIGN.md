# Tahseel Copilot — Design System (`DESIGN.md`)

> **Visual Identity**: *Ledger Executive* — an authoritative, calm, bilingual (Arabic RTL / English LTR) B2B credit-control and receivables command workspace designed for CFOs, Owners, and Collectors managing multi-million EGP portfolios.

---

## 1. Core Design Principles

1. **Financial Clarity First**: Every number is backed by deterministic backend calculations, rendered with `font-variant-numeric: tabular-nums`, exact-value tooltips, and unmistakable accounting labels (e.g. *Collectible overdue* vs *Gross overdue* vs *Disputed*).
2. **Self-Explanatory Without Clutter**: Every non-obvious KPI or column carries an accessible `ⓘ` (`InfoTip`) popover using viewport-clamped `position: fixed` positioning so it never clips inside scrollable tables or cards.
3. **One Workflow, One Home**: Related actions belong together in a clear tabbed workspace — never scattered across 10 stacked boxes or duplicate AI panels.
4. **Native Arabic RTL & English LTR Parity**: 100% CSS logical properties (`margin-inline`, `padding-inline`, `border-inline-start`, `inset-inline-start`, `text-align: start`). Zero physical `left`/`right` properties. Proper Arabic pluralization (`حساب` / `حسابات` / `حساباً`) and Arabic compact currency units (`ألف` / `مليون` / `مليار ج.م.`).
5. **Restrained Authority**: Crisp white ledger surfaces on calm `#f5f7fa` canvas, anchored by a deep executive navy sidebar (`#0c1b2e`) and purposeful semantic accents. Never use loud decorative backgrounds (no `#fffde7` yellow AI blocks, no generic rainbow gradients, no ALL-CAPS eyebrow clutter).

---

## 2. Color Palette & Semantic Tokens

| Token | Hex | Role |
|---|---|---|
| `--canvas` | `#f5f7fa` | Page canvas (calm ledger paper) |
| `--surface` | `#ffffff` | Primary cards, tables, modals |
| `--surface-subtle` | `#f8fafc` | Table headers, secondary panels, inputs |
| `--sidebar-bg` | `#0c1b2e` | Deep executive navy navigation rail & tooltips |
| `--sidebar-hover` | `#142842` | Sidebar link hover |
| `--sidebar-active` | `#17304f` | Sidebar active route background |
| `--sidebar-accent` | `#38bdf8` | Active route inline-start indicator & focus accent |
| `--ink` | `#0f172a` | Primary headings, KPI values, customer names |
| `--ink-secondary` | `#334155` | Body prose, labels, secondary cells |
| `--ink-muted` | `#64748b` | Subtitles, metadata, captions |
| `--border` | `#e2e8f0` | Card borders, table row dividers |
| `--border-strong` | `#cbd5e1` | Input borders, interactive controls |
| `--accent` | `#1d4ed8` | Primary buttons, links, active tabs |
| `--accent-hover` | `#1e40af` | Primary hover |
| `--accent-soft` | `#eff6ff` | Active pills, subtle info banners, row hover |

### Domain Semantic Tokens
| Domain | Ink | Soft Fill | Border | Usage |
|---|---|---|---|---|
| **Strategic Tier** | `#5b21b6` | `#ede9fe` | `#ddd6fe` | Strategic accounts (never yellow — distinct from Medium risk) |
| **Disputed** | `#b45309` | `#fffbeb` | `#fde68a` | Disputed invoices & striped amber aging bars |
| **Risk: Critical** | `#b91c1c` | `#fef2f2` | `#fecaca` | Risk 81–100, Urgent (`×2.0`), Rejected |
| **Risk: High** | `#ea580c` | `#fff7ed` | `#fed7aa` | Risk 61–80, Follow up soon (`×1.5`), Manager Review |
| **Risk: Medium** | `#d97706` | `#fffbeb` | `#fde68a` | Risk 31–60, Pending status |
| **Risk: Low / Paid** | `#15803d` | `#f0fdf4` | `#bbf7d0` | Risk 0–30, Approved, Completed, Credit balance |

---

## 3. Typography & Numerals

- **Arabic (`lang="ar"`)**: `"IBM Plex Sans Arabic", "Cairo", system-ui, sans-serif`
- **English (`lang="en"`)**: `"Inter", system-ui, -apple-system, sans-serif`
- **Tabular Numerals**: Always apply `font-variant-numeric: tabular-nums` to KPIs, currency amounts, percentages, dates, priority scores, and table cells.
- **BiDi Safety**: Isolate numeric amounts with `<bdi>` and format Arabic compact currency as `\u2066{num}\u2069 {ألف|مليون|مليار} ج.م.`. Always round decimal day metrics cleanly (max 1 decimal place, e.g. `0.8 يوماً`).

---

## 4. Layout & Component Grammar

- **Full-Bleed Workspace**: Content pages use full available main width (`width: 100%`) with `1.5rem` inline padding — avoid arbitrary narrow caps that create dead whitespace beside tables.
- **KPI Strip**: 4–5 balanced cards at the top of command screens with semantic `3px` top accent border (`--sidebar-active`, `#d97706`, `#ea580c`, `#1d4ed8`), `InfoTip` beside heading, prominent tabular value, concise contextual subtitle, and optional drill-down link.
- **Toolbar Card (`.ds-toolbar-card`)**: White elevated container holding search, dropdown filters, status pills with live counts, and quick toggles.
- **Workspace Tabs (`.workspace-tabs`)**: Clean segmented/pill navigation separating distinct workflows (e.g. *Overview & Analytics*, *Invoices & Payments*, *Activity & Promises*, *AI Copilot*).
- **Shared Primitives (`frontend/app/components/ui/`)**:
  - `icons.tsx` — Monochrome `1.65px`-stroke SVG icons (`aria-hidden="true"`).
  - `info-tip.tsx` — Accessible, viewport-clamped `ⓘ` explanation popover.
  - `badge.tsx` — Unified `StatusBadge` pills (`critical`, `high`, `medium`, `low`, `info`, `strategic`, `disputed`, `neutral`).
  - `plurals.ts` — Grammar-accurate Arabic/English pluralizers for accounts, invoices, and days.
- **AI Panels**: Styled in the exact Ledger Executive white/navy/cobalt palette with a clean `AI` pill badge, localized plain-language reasons, **collapsed-by-default citations accordions**, and clear human-in-the-loop approval controls.

---

## 5. Accessibility & Quality Floor

- Every interactive control has a visible `focus-visible` ring (`contrastRatio >= 3:1`).
- Skip-to-content link, semantic landmarks (`<nav>`, `<main>`, `<aside>`, `<table>` captions), and keyboard-navigable scroll regions (`tabIndex={0}`).
- Responsive breakpoints (`64rem` tablet, `48rem` narrow, `40rem` / `32rem` mobile) + clean `@media print` for executive reports.
- Verified automatically by `frontend/app/globals.css.test.ts` (zero physical directional CSS properties).

---

## 6. AI & Self-Explanatory UX Charter

### Purpose of AI in Tahseel Copilot
> **Prepare the decision and message before the user acts, prevent policy and compliance mistakes, and always keep the human in control (`Prepare → Verify → Human Decides`).**

- **Deterministic Engines = Financial Truth**: Receivables, aging, risk scores, priorities, and cash forecasts are computed 100% deterministically in `Decimal`. AI never invents or alters financial numbers.
- **Contextual AI = 4 Focused Jobs** (never orphaned screens or redundant widgets):
  1. **Action & Message Preparation** — AI Recommendations + Arabic drafts grounded in live numbers, customer memory, and company policies (Queue Inbox for bulk review, Customer Profile for generation & approval).
  2. **Instant Account Q&A** — Customer Copilot Chat inside Customer Profile (8 read-only tools + numeric post-check).
  3. **Policy-to-Rule Extraction** — Extract structured rules from uploaded PDF/DOCX policies inside `/policies` for human confirmation.
  4. **Smart Import Column Mapping** — Suggest column mappings for Excel/CSV files inside `/import` with full PII masking.

### Five Self-Explanatory UX Rules
1. **Connected Workflow Loop**: `Dashboard` (portfolio health) → `Collection Queue` (who to call today, AI recommendations inbox, tasks) → `Customer Profile` (understand, decide, message, log, convert approved recommendation to follow-up task, advance to next customer) → `Disputed Invoices` (resolve paused balances) → Admin screens (`Import`, `Policies`, `Settings`, `Audit`).
2. **Instant Visual Distinction (Truth vs. AI Suggestion)**: Verified numbers use standard calm Ledger Executive semantics. All AI-generated surfaces carry a unified `ai` badge (`#4f46e5` on `#eef2ff`, `#c7d2fe` border) and explicit human-approval cue.
3. **Explain in Place Without Clutter**: Every primary page carries a concise 5–8 word subtitle under its topbar `<h1>`. Complex metrics carry `ⓘ` `InfoTip` popovers. Secondary/historical details (older recommendations, citations, standalone draft composer, task creator) stay collapsed in accordions or modals.
4. **Zero Dead Ends & Deep-Linking**: Every screen has one clear primary action, honest retry/recovery buttons on errors, and direct deep-links across steps (e.g., Queue Recommendation row → `/customers/[id]?tab=ai`, Approved Recommendation → "Convert to follow-up task" modal → `/queue?tab=tasks`).
5. **Role-Tailored Workspace**: Collectors see only daily collection work; Finance Managers see escalations, approvals, disputes, and policies; Owners see the full executive suite, team settings, and audit log.
