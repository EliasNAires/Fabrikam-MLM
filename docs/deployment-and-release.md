# Azure Deployment & Release Process

Day-2 operational reference for the **Fabrikam Candidate Report Generator** on Microsoft Azure. Covers the Bicep infrastructure topology, identity and secret boundaries, container packaging and database bootstrap, observability, monthly cost breakdown, and the GitHub Actions CI/CD release pipeline.

For system architecture and local development parity, see [`README.md`](../README.md), [`architecture.md`](architecture.md), and [`local-setup.md`](local-setup.md).

---

## 1. Azure Infrastructure Topology (`infra/main.bicep`)

All cloud resources live inside a single Azure Resource Group (e.g., `rg-fabrikam-prod`) provisioned idempotently via **Azure Bicep** (`infra/main.bicep`), with `location` parameterized (`resourceGroup().location`). Consolidating into one Resource Group guarantees clean environment teardown via a single `az group delete`.

```mermaid
flowchart TB
    Browser["Browser (Consultant / Manager)<br/>Next.js UI + native EventSource (SSE)<br/>HttpOnly; Secure Session Cookie"]

    subgraph RG["Azure Resource Group (Provisioned via infra/main.bicep)"]
        ACR["Azure Container Registry (ACR Basic)<br/>adminUserEnabled: false<br/>Immutable :&lt;git-sha&gt; Images"]

        subgraph ACA["Azure Container Apps Environment (Consumption)"]
            FE["Frontend Container App<br/>Next.js Standalone (0.25 vCPU / 0.5 GiB)<br/>External HTTPS Ingress · Fixed 1:1 Replica<br/>Runtime env: BACKEND_URL only"]
            BE["Backend Container App<br/>FastAPI + Uvicorn (0.5 vCPU / 1 GiB)<br/>Internal Ingress Only · Fixed 1:1 Replica<br/>asyncio.Queue · Token Pacer · pymupdf · python-docx"]
        end

        UAMI_FE["Frontend UAMI<br/>(AcrPull only)"]
        UAMI_BE["Backend UAMI<br/>(AcrPull · Key Vault Secrets User ·<br/>Storage Blob Data Contributor)"]

        PG[("PostgreSQL Flexible Server<br/>Standard_B1ms · Postgres 16<br/>TLS ssl=require")]
        Blob[("Azure Blob Storage<br/>Standard_LRS · Private Container<br/>fabrikam-files")]
        KV["Azure Key Vault (RBAC)<br/>AZURE_OPENAI_API_KEY<br/>DATABASE_URL · SESSION_SECRET<br/>SEED_DEFAULT_PASSWORD"]
        LAW["Log Analytics Workspace<br/>+ Application Insights"]
    end

    AOAI["Provisioned Azure OpenAI<br/>/responses API (10,000 TPM)<br/>store: false (Server-Side Only)"]

    Browser -- "HTTPS (UI, /api/*, SSE)" --> FE
    FE -- "Internal Network Proxy" --> BE
    FE -. "UAMI" .-> UAMI_FE
    BE -. "UAMI" .-> UAMI_BE
    UAMI_FE -- "AcrPull" --> ACR
    UAMI_BE -- "AcrPull" --> ACR
    UAMI_BE -- "Secret Refs (Startup)" --> KV
    UAMI_BE -- "Passwordless (DefaultAzureCredential)" --> Blob
    BE -- "Async SQL (TLS)" --> PG
    BE -- "HTTPS (Server-Side Only)" --> AOAI
    FE -. "stdout/stderr" .-> LAW
    BE -. "Structured JSON + OTel Traces" .-> LAW
```

### Key Hosting Choices
* **External Frontend + Internal Backend (D18):** Only the Next.js Container App has external HTTPS ingress. The FastAPI Container App uses **Internal Ingress Only**, making it unreachable from the public internet and eliminating CORS configuration.
* **Fixed 1:1 Replicas:** Both Container Apps run at `minReplicas: 1, maxReplicas: 1`. The Backend must remain single-replica because in-progress CV batches, the 60-second sliding-window token bucket, and unconfirmed template drafts (30-minute TTL) live in memory (D16). Fixing the Frontend at `1:1` eliminates cold starts during live demos and reviews.
* **PostgreSQL Firewall Baseline:** Initial deployment enables `AllowAllAzureServicesAndResourcesWithinAzureIps` (`0.0.0.0` → `0.0.0.0`) with mandatory TLS (`ssl=require`) on `DATABASE_URL`. Isolating PostgreSQL into a dedicated VNet with a delegated private subnet and Private DNS Zone is tracked as a post-deploy hardening upgrade.

---

## 2. Identity, Secrets & Security Boundaries

```mermaid
sequenceDiagram
    participant UAMI as Backend UAMI
    participant ACR as Azure Container Registry
    participant KV as Azure Key Vault
    participant BE as Backend Container (FastAPI)
    participant Blob as Private Blob Storage
    participant AOAI as Azure OpenAI (/responses)

    Note over UAMI,BE: Flow A — Container Startup (Boot Time)
    BE->>ACR: Authenticate with UAMI (AcrPull)
    ACR-->>BE: Pull immutable backend:<sha> image
    BE->>KV: Resolve Secret Refs with UAMI (Key Vault Secrets User)
    KV-->>BE: Inject AZURE_OPENAI_API_KEY, DATABASE_URL, SESSION_SECRET, SEED_DEFAULT_PASSWORD into RAM

    Note over BE,AOAI: Flow B — Runtime (Consultant Uploads CV)
    BE->>AOAI: HTTPS /responses (store: false) using key from RAM
    BE->>Blob: Upload PDF & .docx via DefaultAzureCredential (no static keys)
```

* **User-Assigned Managed Identities (UAMI):** Bicep creates two UAMIs *before* the Container Apps and assigns their RBAC roles first, avoiding the System-Assigned Managed Identity chicken-and-egg failure on initial deployment:
  * **Frontend UAMI:** `AcrPull` only. Zero access to Key Vault, Blob Storage, PostgreSQL, or Azure OpenAI.
  * **Backend UAMI:** `AcrPull`, `Key Vault Secrets User`, and `Storage Blob Data Contributor`.
* **Zero Static Registry or Storage Keys:** ACR keeps `adminUserEnabled: false`, and Blob Storage is accessed passwordlessly via `DefaultAzureCredential` (`AZURE_STORAGE_ACCOUNT_URL`).
* **Key Vault Secret Hygiene:** `AZURE_OPENAI_API_KEY`, PostgreSQL credentials (assembled into `DATABASE_URL` with `ssl=require`), `SESSION_SECRET`, and a non-default `SEED_DEFAULT_PASSWORD` are passed into Bicep as `@secure()` parameters from the operator's terminal and stored directly in RBAC-enabled Key Vault (`enableRbacAuthorization: true`)—never committed to Git or exposed in client bundles. If the very first revision encounters a transient 30–60s Key Vault RBAC propagation `403`, waiting 60 seconds and re-running the idempotent deploy resolves it.

---

## 3. Container Packaging, DB Bootstrap & Unbuffered SSE

* **Multi-Stage Production Dockerfiles:**
  * `backend/Dockerfile`: Installs locked dependencies via `uv sync --frozen` in a builder stage, copies the virtual environment into a slim non-root Python image with `pymupdf` and `python-docx`, and runs Uvicorn with `--proxy-headers`.
  * `frontend/Dockerfile`: Builds Next.js with `output: 'standalone'` into a minimal Node runner that reads `BACKEND_URL` strictly at runtime (never `NEXT_PUBLIC_`).
* **Idempotent Startup Bootstrap:** On Backend container start, `entrypoint.sh` executes:
  1. `alembic upgrade head` (applies schema migrations idempotently)
  2. `python -m app.services.seed` (seeds Consultant and Manager accounts if absent)
  3. `uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers`
  Azure Container Apps startup/liveness probes check `/api/health` (`SELECT 1` on PostgreSQL + read-only Blob container verification via `get_container_properties()`) before shifting traffic to a new revision.
* **HTTPS Cookies & Unbuffered SSE:** Production sets `COOKIE_SECURE=true` and `MOCK_AI=false`. Live batch updates stream through Azure's Envoy ingress and Next.js's dedicated SSE Route Handler (`/api/positions/[id]/events`) with `Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no`, and 15-second `: ping` heartbeats to prevent proxy buffering or idle disconnects.
* **Local Packaging Verification (`compose.prod.yaml`):** An optional Compose override (`docker compose -f compose.yaml -f compose.prod.yaml up --build`) validates both production Dockerfiles, `entrypoint.sh` migrations/seeding, and Next.js → FastAPI unbuffered SSE proxying locally before pushing images to ACR.

---

## 4. Observability & PII-Safe Logging

* **Azure Log Analytics + Application Insights:** The Container Apps Environment streams all container `stdout`/`stderr` and system events to a Log Analytics Workspace (5 GB/mo free tier), with a workspace-based Application Insights instance layered on top for HTTP latencies, error rates, and live exception tracking (`azure-monitor-opentelemetry` in FastAPI, gated on `APPLICATIONINSIGHTS_CONNECTION_STRING`).
* **Application-Layer Logging Boundary:** FastAPI configures structured JSON logging to `stdout` combining:
  * **HTTP Request Middleware:** One JSON line per request (`request_id`, `method`, `path`, `status_code`, `duration_ms`, `user_role`; skips `/api/health`).
  * **5 Domain Checkpoints:** PDF ingestion (`page_count`, `char_count`, `vision_fallback`), AI/token pacer (`call_type`, `tokens_used`, `pacer_wait_ms`, `retry_429_attempt`), classification gate (`is_cv`, `is_english`), `.docx` render (`template_version_id`, `blank_field_count`, `render_ms`), and auth/delete audits (`401`/`403`, cascade delete counts).
* **Strict PII Exclusion:** Raw CV text, candidate names/emails/phones, extracted JSON payloads, API keys, and raw session cookies are **never** written to logs.

---

## 5. Cost Considerations

Estimated monthly run rate for the production topology (fits comfortably within a $100 Azure credit):

| Resource | SKU / Configuration | Est. Monthly Cost |
| :--- | :--- | :---: |
| **Azure Container Registry (ACR)** | `Basic` | ~$5 |
| **Container Apps Environment** | `Consumption` | Included |
| **Frontend Container App** | `0.25 vCPU / 0.5 GiB` · Fixed `1:1` | ~$5–$10 |
| **Backend Container App** | `0.5 vCPU / 1 GiB` · Fixed `1:1` | ~$12–$15 |
| **PostgreSQL Flexible Server** | `Standard_B1ms` · 32 GiB · Postgres 16 | ~$15–$20 |
| **Azure Blob Storage** | `Standard_LRS` · Private (`fabrikam-files`) | <$1 |
| **Azure Key Vault** | `Standard` · RBAC | <$1 |
| **Log Analytics & App Insights** | Pay-as-you-go (5 GB/mo free tier) | ~$0–$2 |
| **Total Estimated Run Rate** | | **~$38–$54 / mo** |

*(The provisioned Azure OpenAI `/responses` endpoint is external to the Resource Group and billed separately.)*

---

## 6. How a Change Is Released (CI/CD Pipeline)

Releases are automated via `.github/workflows/ci-cd.yml` using passwordless **GitHub OIDC Federated Credentials** (OpenID Connect) scoped strictly to the repository's `main` branch and single Resource Group—zero static `AZURE_CREDENTIALS` secrets.

```mermaid
flowchart LR
    Push["git push / PR"] --> CI_BE["Backend CI<br/>uv run ruff check<br/>uv run pytest (MOCK_AI=true)"]
    Push --> CI_FE["Frontend CI<br/>npm test<br/>npm run build"]

    CI_BE --> Gate{"All CI Checks Pass<br/>& Branch == main?"}
    CI_FE --> Gate

    Gate -- "No / Docs Only" --> Stop["Skip Deploy"]
    Gate -- "Yes (Code Changed)" --> OIDC["Passwordless OIDC Login<br/>(GitHub → Azure Entra ID)"]
    OIDC --> Build["Build & Push Changed Image(s)<br/>Tagged :&lt;github.sha&gt; to ACR"]
    Build --> Update["az containerapp update<br/>(Backend and/or Frontend)"]
    Update --> Health["Startup Bootstrap (Alembic + Seed)<br/>& GET /api/health == 200 OK"]
    Health --> Live["Zero-Downtime Revision Swap"]
```

* **Zero-Token CI Gate:** Every PR and push to `main` runs `uv run ruff check`, `uv run pytest`, `npm test`, and `npm run build` with `MOCK_AI=true` (real `pymupdf` and `python-docx` on synthetic in-memory PDFs; zero Azure OpenAI tokens consumed).
* **Path-Filtered CD:** Documentation-only changes (`docs/**`, `README.md`) skip Docker builds and deployments. Changes to `backend/**` or `frontend/**` rebuild and update only the affected Container App.
* **Immutable SHA Tags & Rollback:** Images are tagged with `${{ github.sha }}` for exact commit traceability. Azure Container Apps boots the new revision, verifies `/api/health`, and shifts traffic automatically; if a logic issue appears after rollout, rolling back is a single revision activation in Azure or `git revert` on `main`.
* **Production Release-Window Evolution:** Once live consultants are onboarded, switching the CD trigger from `push: main` to release tags (`v*` / `hotfix-*`) deployed during low-activity hours prevents Backend container swaps from interrupting active in-memory CV batches.