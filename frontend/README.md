# Frontend

Next.js and React application for the executive dashboard, collection queue, customer profile, and AI approval panel.

## Run locally

Use Node.js 24.15 or newer. From this directory, install the locked dependencies and
start the development server:

```bash
npm ci
npm run dev
```

The app listens on `http://localhost:3000`. The starter page has English and Arabic
labels from centralized dictionaries with a persistent language toggle. The locale
provider updates the document language and direction (`en`/LTR or `ar`/RTL). Use CSS
logical properties for layouts that must work in both directions.

The role navigation is a reusable component that requires a `Role` from the
authenticated user; it does not select or establish a user's identity. It is not
mounted on the public welcome page; mount it in an authenticated layout when the
auth integration and protected routes exist. The Collection Queue is Collector-only
because it is the Collector's home screen in the [UI/UX design](../docs/lms/parts/06_UI_UX_Design.md).
The generic Tasks link is visible to all roles; D15 permits task assignment only
to the Owner and Finance Manager, so a future task screen must distinguish task
access from assignment actions. Customer data remains assigned-only for Collectors.
These are navigation conventions, not authorization. The backend must enforce
record scoping and every protected operation.

Use the shared `formatNumber`, `formatDate`, and `formatCurrency` utilities for
localized values. They use `Intl` with the `latn` numbering system so Arabic output
retains Western digits.

## Executive dashboard

`/dashboard` requests the protected backend endpoint
`GET /api/v1/dashboard/executive` with a report date and the current month's start
and end dates. It sends the bearer token in the `Authorization` header and never
sends a tenant identifier; the backend derives tenant scope and enforces the
Owner/Finance Manager permission.

In local development, the same-origin Next.js route proxies only the dashboard
request to `TAHSEEL_API_URL` (or `NEXT_PUBLIC_API_URL`), defaulting to
`http://localhost:8000`. This avoids requiring backend CORS configuration. In
Compose/Caddy deployments, the browser uses the existing same-origin proxy at
`/api/api/v1/dashboard/executive`.

The frontend does not yet include a sign-in flow. The dashboard reads a bearer token
from `sessionStorage` under `tahseel-access-token`; the login integration must store
the `access_token` returned by `POST /api/v1/auth/login` there. Without a token the
page displays an authentication-required state. This is not a frontend authorization
boundary: the backend remains responsible for authorization and tenant isolation.
Expected cash and high-risk exposure are rendered from their API availability and
reason fields; unavailable values are not presented as zero or as estimates.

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
health API route, dashboard loading/empty/error/success states, bilingual dashboard
rendering, bearer-token API requests, and the same-origin dashboard proxy.
