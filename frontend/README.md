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

The role navigation is a reusable component that requires a `Role` from the
authenticated user; it does not select or establish a user's identity. After
`AuthProvider` verifies a session, Owners and Finance Managers land on the executive
dashboard and Collectors land on the Collection Queue, as specified by D47. The
Collection Queue remains accessible to all roles.
The generic Tasks link is visible to all roles; D15 permits task assignment only
to the Owner and Finance Manager, so a future task screen must distinguish task
access from assignment actions. Customer data remains assigned-only for Collectors.
These are navigation conventions, not authorization. The backend must enforce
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

Expected Cash and high-risk exposure remain explicitly unavailable pending their
backend dependencies. DSO displays N/A when credit sales are zero; financial values
are rendered from backend-provided decimal strings.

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

The tests cover the language toggle, document direction and preference persistence,
role-specific navigation, Intl formatting and Western digits, logical CSS, and the
health API route, AuthProvider and cookie-backed BFF behavior, dashboard
loading/empty/error/success states, and bilingual dashboard rendering.
