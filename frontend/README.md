# Frontend

Next.js and React application for the executive dashboard, collection queue, customer profile, and AI approval panel.

## Run locally

Use Node.js 24.15 or newer (the repository `.nvmrc` and CI use the same baseline). From
this directory, install the locked dependencies and start the development server:

```bash
npm ci
npm run dev
```

With nvm, run `nvm use` from the repository root to select the pinned Node 24.15 line.
The `engines` field also makes unsupported Node versions visible during npm install.

The app listens on `http://localhost:3000`. The starter page has English and Arabic
labels from centralized dictionaries with a persistent language toggle. The locale
provider updates the document language and direction (`en`/LTR or `ar`/RTL). Use CSS
logical properties for layouts that must work in both directions.

The role-based navigation (`app/navigation.ts`, rendered by `app/components/shell.tsx`)
uses the `Role` from the authenticated user; it does not select or establish a user's
identity. After `AuthProvider` verifies a session, Owners and Finance Managers land on
the executive dashboard (`/dashboard`) and Collectors land on the Collection Queue
(`/queue`), as specified by D47. Per D47, Owners and Finance Managers see an 8-item
sidebar (`/dashboard`, `/queue`, `/customers`, `/disputed-invoices`, `/import`,
`/policies`, `/settings`, `/audit`) and Collectors see a 3-item sidebar (`/queue`,
`/customers`, `/disputed-invoices`). Tasks is intentionally not a sidebar item (D47),
and Owner-only user management lives inside `/settings` (T-099). All eight sidebar
routes are implemented, including the live `/audit` screen connected to
`GET /api/v1/audit-logs?action=...&entity_type=...&limit=...` with resolved
actor names (`user_name`) and filter controls. Customer data remains assigned-only for
Collectors. These are navigation conventions, not authorization: the backend enforces
record scoping and every protected operation.

The shared application shell provides sign-out on every authenticated screen.

Use the shared `formatNumber`, `formatDate`, and `formatCurrency` utilities for
localized values. They use `Intl` with the `latn` numbering system so Arabic output
retains Western digits.

## Executive dashboard

Authentication is implemented through `AuthProvider` and the same-origin
`/bff/auth/login`, `/bff/auth/me`, and `/bff/auth/logout` routes. The access token is
stored in an HttpOnly cookie and is not exposed to browser JavaScript or stored in
`sessionStorage`. `AuthProvider` restores the session through the BFF and provides
the authenticated user to the UI.

The `/dashboard` page requests live data from `/bff/dashboard/executive`, including
the report date and reporting-period dates. The BFF reads the HttpOnly cookie and
forwards the token to the backend as a Bearer token; the browser does not send a
tenant identifier or role. The backend remains authoritative for tenant isolation
and Owner/Finance Manager authorization.

The executive dashboard renders live High-Risk Exposure (`HIGH` + `CRITICAL`),
Expected Cash for independent 7-day and 30-day windows (with an indicative low-to-high
range bar and confidence badge), Risk Distribution, a Receivables Aging chart, Top
Overdue Accounts, and the Receivables Health Report. DSO displays N/A when credit sales
are zero, and forecast windows show an explicit unavailable state when history is
insufficient; all financial values are rendered from backend-provided decimal strings.

`GET /api/health` returns `{"status":"ok"}` for the Compose health check.

To create a production build, run `npm run build`; `npm start` serves that build.

## Lint and tests

Run ESLint and the frontend tests with:

```bash
npm run lint
npm test
npx tsc --noEmit
npm run build
```

The tests (`50` files, `382` passing tests via Vitest; `29/29` routes built
cleanly by Next.js 16.4.6 Turbopack with zero 404 sidebar links) cover the
language toggle, document direction and preference persistence, role-specific
navigation, Intl formatting and BiDi-safe Western digits, logical CSS, the
health API route, AuthProvider and cookie-backed BFF behavior, dashboard
loading/empty/error/success states and charts, bilingual Collection Queue,
Customer Profile, unified Copilot chat, AI recommendation generation and
guardrails, Disputed Invoices, Import, Policies, Settings, Owner user
management, and Audit screens.
