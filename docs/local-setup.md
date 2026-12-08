# Local Development Setup

Day-2 reference for running, configuring, and resetting the **Fabrikam Candidate Report Generator** locally. For system architecture, specs, and Azure deployment/CI-CD, see [`README.md`](../README.md), [`architecture.md`](architecture.md), [`deployment-and-release.md`](deployment-and-release.md), [`erd.md`](erd.md), [`sequence.md`](sequence.md), [`cv-to-reports.md`](cv-to-reports.md), and [`template_management.md`](template_management.md).

## 1. Prerequisites & Quickstart

**Required tools:** Docker (with Compose v2), [`uv`](https://docs.astral.sh/uv/) (Python package & virtualenv manager), and Node.js (`npm`).

```bash
cp .env.example .env
cp frontend/.env.local.example frontend/.env.local

# First-time setup (install deps, start services, apply migrations, seed accounts)
(cd backend && uv sync)
(cd frontend && npm ci)
docker compose up -d
(cd backend && uv run alembic upgrade head && uv run python -m app.services.seed)

# Daily dev loop
./dev.sh
```

`./dev.sh` starts local stateful services (`docker compose up -d`), applies pending Alembic migrations (`uv run alembic upgrade head`), regenerates frontend API types from FastAPI's OpenAPI schema, and runs both servers together (`Ctrl+C` stops both; assumes dependencies are installed and initial accounts have been seeded on a fresh database):

- **Frontend (Next.js):** `http://localhost:3000`
- **Backend (FastAPI):** `http://localhost:8000`
- **Health check:** `http://localhost:8000/api/health` (and proxied at `http://localhost:3000/api/health`) — performs read-only checks against PostgreSQL (`SELECT 1`) and the Blob Storage container (`get_container_properties()`). On a brand-new local Azurite volume, the `fabrikam-files` container is created automatically on first blob upload (or via `backend/entrypoint.sh` when using `compose.prod.yaml`); until then `/api/health` returns `503` with `blob: "error"`.

## 2. Local Stateful Services (`compose.yaml`)

`compose.yaml` runs two stateful containers backed by named volumes (`postgres_data` and `azurite_data`):

| Service | Image | Port | Notes |
| :--- | :--- | :--- | :--- |
| `postgres` | `postgres:16-alpine` | `5432` | DB `fabrikam`, user `fabrikam`, `pg_isready` healthcheck |
| `azurite` | `mcr.microsoft.com/azure-storage/azurite` | `10000` | Blob emulator launched with `--skipApiVersionCheck` to prevent Azure SDK version-mismatch errors |

- **Start / stop (preserve data):** `docker compose up -d` / `docker compose down`
- **Clean reset (wipe DB & blobs together):** `docker compose down -v`

## 3. Configuration & Dev/Prod Parity

Environment behavior is strictly env-var driven—no `if dev:` branches in business logic:

- **Root `.env` (gitignored, template in `.env.example`):** Configuration file read by FastAPI (`pydantic-settings` fails fast on missing `DATABASE_URL`, `SESSION_SECRET`, active AI credentials when `MOCK_AI=false`, blank or reused Consultant/Manager/DB seed passwords, and dev default seed passwords when `COOKIE_SECURE=true`; Blob Storage credentials are validated on first storage access). `compose.yaml` uses matching local Postgres defaults (`fabrikam` / `fabrikam_dev` / `fabrikam`, with optional `POSTGRES_PORT` override); `BACKEND_URL` in `.env.example` is only consumed by Next.js via `frontend/.env.local` or container env.
- **`frontend/.env.local` (gitignored, template in `frontend/.env.local.example`):** Single line `BACKEND_URL=http://localhost:8000` (server-side only; never `NEXT_PUBLIC_`).

| Variable | Local Default | Azure Production | Purpose |
| :--- | :--- | :--- | :--- |
| `DATABASE_URL` | `postgresql+asyncpg://fabrikam:...@localhost:5432/fabrikam` | Key Vault secret (PostgreSQL Flexible Server, `ssl=require`) | Async SQLAlchemy connection |
| `AZURE_STORAGE_CONNECTION_STRING` | `UseDevelopmentStorage=true` | *(unset)* | Local Azurite auth |
| `AZURE_STORAGE_ACCOUNT_URL` | *(unset)* | `https://<account>.blob.core.windows.net` | Backend UAMI (`DefaultAzureCredential`) in Azure |
| `AZURE_STORAGE_CONTAINER` | `fabrikam-files` | `fabrikam-files` | Private container for CVs, templates, and reports |
| `MOCK_AI` | `true` | `false` | Uses local mock AI adapter instead of burning the 10k TPM quota |
| `AI_PROFILE` | `azure` | `azure` | Selects `azure` (provisioned deployment) or `personal` (`PERSONAL_OPENAI_*` for local dev/eval isolation) when `MOCK_AI=false` |
| `AZURE_OPENAI_*` / `OPENAI_TPM_LIMIT` | Placeholder / `10000` | Endpoint, Key Vault secret, deployment, TPM limit | Server-side Azure OpenAI `/responses` API (`store: false`) |
| `PERSONAL_OPENAI_*` | Optional (local only) | *(unset)* | Personal `/responses` key/model/base URL used only when `MOCK_AI=false` and `AI_PROFILE=personal` |
| `SESSION_SECRET` | Dev random string | Key Vault secret | Signs `HttpOnly` session cookies (`itsdangerous`) |
| `SEED_CONSULTANT_PASSWORD` | `fabrikam-consultant-dev` (default) | Key Vault secret (distinct, non-default) | Password used by `app.services.seed` for seeded Consultant accounts (must differ from Manager and `DATABASE_URL` passwords; dev default rejected when `COOKIE_SECURE=true`) |
| `SEED_MANAGER_PASSWORD` | `fabrikam-manager-dev` (default) | Key Vault secret (distinct, non-default) | Password used by `app.services.seed` for the seeded Manager account (must differ from Consultant and `DATABASE_URL` passwords; dev default rejected when `COOKIE_SECURE=true`) |
| `COOKIE_SECURE` | `false` (HTTP) | `true` (HTTPS) | Cookie `Secure` attribute parity |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | *(unset — no-op)* | App Insights connection string | Enables `azure-monitor-opentelemetry` telemetry export in Azure |
| `BACKEND_URL` | `http://localhost:8000` | Internal Container App FQDN | Server-side Next.js → FastAPI proxy target (never `NEXT_PUBLIC_`) |

### PII & Secret `.gitignore` Guardrails

Root `.gitignore` blocks `.env`, `.env.local`, and all `*.pdf` / `*.docx` files repo-wide so sample CVs, templates, and generated reports can never be committed accidentally.

## 4. Key Dev Workflows

- **Python dependencies (`uv`):** Managed via `backend/pyproject.toml` and `backend/uv.lock`. Run backend commands with `cd backend && uv run <cmd>` (e.g., `uv run pytest`, `uv run ruff check`).
- **Database migrations (`alembic`):** Async SQLAlchemy (`asyncpg`) migrations live in `backend/alembic/`.
  - Check status: `cd backend && uv run alembic current`
  - Apply migrations: `cd backend && uv run alembic upgrade head`
  - Generate a revision: `cd backend && uv run alembic revision --autogenerate -m "description"`
- **Seed local accounts & rotate passwords:** `cd backend && uv run python -m app.services.seed` (strictly insert-only; seeds Consultant accounts with `SEED_CONSULTANT_PASSWORD` and the Manager account with `SEED_MANAGER_PASSWORD`, defaulting to `fabrikam-consultant-dev` and `fabrikam-manager-dev`). To update existing seeded bcrypt hashes on demand after changing env passwords, run `cd backend && uv run python -m app.services.seed --reset-passwords`.
- **API contract type sync (`openapi-typescript` + `openapi-fetch`):** `./dev.sh` dumps FastAPI's OpenAPI spec to `backend/openapi.json` (gitignored, no server boot needed) and runs `npm --prefix frontend run gen:types` to regenerate `frontend/src/lib/api-types.d.ts` (never hand-edit). Frontend code calls the backend through the typed `openapi-fetch` client in `frontend/src/lib/api.ts`.
- **Proxy & unbuffered SSE:** Standard `/api/*` requests proxy to FastAPI at request time via `frontend/src/app/api/[...path]/route.ts` (reading `BACKEND_URL` at runtime, forwarding cookies/multipart streams, rewriting internal redirects to same-origin paths, and returning `503` JSON if FastAPI is unreachable). Live updates use the dedicated unbuffered SSE Route Handler at `frontend/src/app/api/positions/[id]/events/route.ts` (`Content-Type: text/event-stream`, `Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no`; `503` if unreachable, `204` on client abort).
- **Pre-deploy container packaging test (`compose.prod.yaml`):** Optional Compose override (`docker compose -f compose.yaml -f compose.prod.yaml up --build`) used strictly before Azure deploys—not for daily development—to verify both production Dockerfiles, `backend/entrypoint.sh` migrations/seeding, and Next.js → FastAPI unbuffered SSE proxying locally (see [`deployment-and-release.md`](deployment-and-release.md)).

## 5. Testing & Verification Gates

- **Backend (`cd backend && uv run pytest`):** Uses `pytest`, `pytest-asyncio`, and `httpx` (dev dependencies managed via `uv`).
  - *Unit tests:* Pure domain logic, document/template processing, rate-limiting/pacing rules, and edge-case rules.
  - *API tests:* Route behavior, auth, role boundaries, startup recovery, SSE replay/expiry, blob-delete retries, and core workflows using `MOCK_AI=true` (deterministic mock triggers `cover_letter`, `non_english`/`german`, `missing_contact`, and `rate_limit`) with real `pymupdf` on synthetic in-memory PDFs and real `python-docx` parsing/rendering. Live `MOCK_AI=false` checks run separately under `AI_PROFILE=personal` to protect the 10k TPM quota (see [`template_management.md`](template_management.md) and [`cv-to-reports.md`](cv-to-reports.md)).
  - *PostgreSQL concurrency integration tests (`tests/test_postgres_concurrency.py`):* Run against the local Compose PostgreSQL instance (`DATABASE_URL`) inside an isolated ephemeral schema dropped on teardown (auto-skipping if Postgres is unreachable), verifying `VARCHAR(255)` constraints, the partial unique `uq_templates_single_active` index, and multi-session `READ COMMITTED` races across regeneration, CV replacement, and Manager deletion.
- **Frontend (`cd frontend && npm test`):** Uses `vitest`, `@vitejs/plugin-react`, `jsdom`, `@testing-library/react`, and `@testing-library/jest-dom`.
  - *Behavioral runtime tests only:* High-signal user-facing logic—runtime warnings/indicators, live status transitions, SSE initial-open/reconnect reconciliation, `401`/backoff and proxy `503` handling, retry/override state handling, and role-based UI gating.
- **Build & lint gates:** `cd frontend && npm run lint` (ESLint), `cd frontend && npm run build` (strict TypeScript typecheck + standalone production build), and `cd backend && uv run ruff check`.
- **Out of scope:** Browser E2E automation (Playwright/Cypress), accessibility automation (`axe`), and brittle CSS/layout/component-internal assertions.
