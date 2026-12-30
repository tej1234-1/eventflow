# EventFlow — Workflow Studio

A working portfolio implementation of durable, event-driven workflow automation. Create a workspace, draw a validated directed acyclic graph, receive JSON events, and follow each execution through asynchronous checkpoints.

## Quick start (Windows PowerShell)

Requires Python 3.12+ (3.13 recommended), uv and Node.js. From the extracted project directory, run `powershell -ExecutionPolicy Bypass -File .\start-local.ps1` and open http://127.0.0.1:8012. The script explicitly uses separate local SQLite storage rather than any configured cloud database.

Alternatively, from a fresh shell, run the individual commands:

```powershell
cd frontend
npm.cmd ci
npm.cmd run build
cd ..\backend
uv sync --locked
$env:STATIC_DIR = "../frontend/out"
uv run --locked uvicorn eventflow.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000. Create a fresh workspace. Choose **Create example workflow**, use **Run**, submit the supplied JSON, then inspect the execution timeline. No external API/model or database account is required in local mode. Local data lives in `backend/eventflow.db`. Leave the application running to execute queued events. Ctrl+C stops it.

If port 8000 is occupied, set `$env:ALLOWED_ORIGINS = "http://127.0.0.1:8012"` in the backend shell, launch with `--port 8012`, and open that address. Do not run multiple local workers against SQLite.

## Scope

- Session authentication (Argon2, opaque expiring HTTP-only cookies, hashed session tokens)
- Workspace isolation and owner/member access; token-based invitation
- Visual graph builder with trigger, transform, condition, delay, log, simulated failure, finish
- Manual, scheduled, and authenticated webhook entry points
- Idempotency keys, run snapshots, queue claims, fenced leases, checkpoint logs
- Retry backoff, dead-letter queue, cancellation, manual retry
- Dashboard, execution filtering, run inspector and audit log
- Database-backed rate limits and workspace quotas
- Same-origin production static UI + FastAPI, explicit CORS, bounded API request bodies

The worker advances one node per transaction, using PostgreSQL row locks and SKIP LOCKED for claims. Local SQLite is a single-worker development configuration. Actions are deterministic and intentionally do not send requests outside EventFlow. No email integration, connector marketplace, billing, arbitrary code, external HTTP actions, or guaranteed exactly-once distributed side effects are included.

## Tests

```powershell
cd backend
uv run --locked pytest -q
```

Tests use a temporary SQLite database, not your configured cloud database. See `docs/architecture.md` for the design and limitations.

## Deployment

A multi-stage Dockerfile builds the Next.js static frontend and installs locked Python packages. It is configured for one web process with one internal worker. The Docker build and hosted deployment still require verification. GitHub Actions includes a disposable PostgreSQL concurrency integration check.

Use a dedicated PostgreSQL database for EventFlow, never the Knowledge AI database. Supply the following confidential settings in your host's environment, not in Git. An example is in `backend/.env.example`.

| Variable | Cloud value |
|---|---|
| APP_ENV | cloud |
| DATABASE_URL | PostgreSQL connection URI with sslmode=require or sslmode=verify-full |
| COOKIE_SECURE | true |
| ALLOWED_ORIGINS | exact HTTPS origin of the deployed service |
| WORKER_ENABLED | true |
| STATIC_DIR | /app/frontend/out (Docker default) |

For cloud mode, provision the dedicated private schema and role using `deploy/supabase-setup.sql` in a **new EventFlow database project**. Do not reuse the Knowledge AI database. The cloud application qualifies every model table with the eventflow schema; do not add it to exposed Data API schemas. The service calls SQLAlchemy create_all on startup; this is initial schema creation, not a migration strategy. Cloud health endpoints: /health and /health/db.

The included `render.yaml` creates a single free Docker web service, with the database URL supplied as a secret during Blueprint setup. It disables automatic redeployment until a deliberate deploy is requested. On Render, the service uses its documented external URL for same-origin access when ALLOWED_ORIGINS is blank. On other providers, set the exact HTTPS origin explicitly.

Cloud demo defaults: 25 workspaces, 10 workflows per workspace, 20 newly accepted events/day/workspace and 60/day globally (UTC); 8 KiB event input/output limit, 16 KiB workflow graph limit, terminal execution and audit history pruned after seven days by the running worker. Idempotency records are only guaranteed while their runs are retained. User accounts/workflows remain. Scheduled, long-running or sleeping services can delay cleanup. These are demo guardrails, not a guarantee against hosting-provider cost or resource limits. Local mode retains history by default.

Free hosting can sleep, impose quotas, or change terms. A sleeping service cannot process scheduled or queued events until wake-up. The scheduler coalesces missed ticks instead of replaying all past work. The public demo must use synthetic data only. Review rate-limit proxy behavior, retention, DB permissions and PostgreSQL concurrency before making it public. Do not expose the DB or make its credentials public.

## Folder structure

- backend/src/eventflow: FastAPI, SQLAlchemy schema, graph validator, durable worker
- backend/tests: isolated test suite
- frontend/app: Next.js static dashboard, visual editor and authentication
- docs: architecture and demo walkthrough
