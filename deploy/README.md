# Deployment

Docker Compose and production deployment configuration. The public deployment uses
the same services as the local stack, with Caddy as the HTTPS reverse proxy.

## Local stack

The root `compose.yaml` starts PostgreSQL with pgvector, the FastAPI backend, and the
Next.js frontend. Before starting the stack, set `POSTGRES_PASSWORD` in your shell or
in a local, untracked `.env` file.
`POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PORT` can also be set; defaults are
`tahseel`, `tahseel`, and host port `5433` (container port `5432`). The non-standard
host default avoids collisions with a native PostgreSQL installation. If 5433 is busy,
choose a free loopback port in `.env`.

```bash
docker compose up --build -d
docker compose ps
```

Compose starts the backend after the database is healthy, the frontend after the
backend is healthy, and Caddy after both app services are healthy. The database health
check uses `pg_isready`; the backend, frontend, and proxy check their health endpoints.
The backend and database share the `database` network. Caddy bridges the
`backend_proxy` and `frontend_proxy` networks to reach each app, and the frontend
joins both `frontend_proxy` and `backend_proxy` so its server-side BFF routes can
reach `http://backend:8000` over the internal Docker network (`BACKEND_INTERNAL_URL`). On first database initialization, the SQL file in `database/init/` enables `vector`.
PostgreSQL only runs initialization files and sets the initial `POSTGRES_PASSWORD` when
its data directory is empty; if `POSTGRES_PASSWORD` is changed later in `.env`, sync
the database role password manually instead of deleting `postgres_data`.

### Volume safety

`docker compose down` preserves named volumes. Do not use `docker compose down -v`,
`docker volume rm`, or `docker volume prune` on a deployment unless you intentionally
want to delete stored data and have verified an independent backup. Removing
`postgres_data` permanently deletes the PostgreSQL database; removing `caddy_data`
deletes Caddy's persisted certificate/account state. `docker volume prune` can also
remove unrelated unused volumes on the host.

## Public deployment

The project has not selected a hosting provider. Use a Linux VPS that can run Docker
Compose, with a DNS name pointed at its public IP address. Allow inbound TCP ports 80
and 443; UDP port 443 is optional and enables HTTP/3. Do not publish database or
application ports to the public network.

1. Copy `.env.example` to `.env` on the server and set a strong, unique
   `POSTGRES_PASSWORD`. Set `DOMAIN` to the DNS name for the deployment (not
   `localhost`).
2. Point the domain's DNS A/AAAA records to the server. Ensure the firewall and any
   provider firewall allow ports 80 and 443.
3. From the repository root, start the stack:

   ```bash
   docker compose up --build -d
   docker compose ps
   ```

Caddy routes `/` to `frontend:3000`, `/health` directly to `backend:8000`, and
`/api/*` to `backend:8000` while preserving the `/api` prefix (only `/api/health`
rewrites to `/health`). Upload routes enforce explicit request-body size limits
(`6MiB` on `/api/v1/documents` policy uploads and `22MiB` on `/api/v1/imports/*`
and `/bff/imports/*` receivables imports, returning HTTP `413` if exceeded), and
Caddy sets standard security response headers (`X-Content-Type-Options: nosniff`,
`X-Frame-Options: DENY`, and `Referrer-Policy: strict-origin-when-cross-origin`).
Requests on HTTP are redirected to HTTPS. For a public DNS name, Caddy obtains and renews a publicly trusted certificate
automatically. Certificate/account state is persisted in the `caddy_data` volume;
keep that volume when updating the stack. For local use, the default `DOMAIN=localhost`
uses Caddy's local CA and may require trusting that CA in the client.

Check `https://<DOMAIN>/`, `https://<DOMAIN>/api/health`, and
`https://<DOMAIN>/health`. The backend and frontend ports remain bound to loopback for
local diagnostics; only Caddy's ports 80 and 443 should be reachable externally.

Keep passwords and other secrets in environment variables or local, untracked files.
Do not add live credentials, certificate files, or backups to source control. The
database backup and restore commands are documented in the root `README.md`.
