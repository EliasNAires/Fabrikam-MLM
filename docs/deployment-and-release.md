# Azure Deployment & Release Process

Day-2 operational reference for the **Fabrikam Candidate Report Generator** on Microsoft Azure. Covers the Bicep infrastructure topology, identity and secret boundaries, container packaging and database bootstrap, observability, monthly cost breakdown, and the GitHub Actions CI/CD release pipeline.

> **Deactivated:** This environment was taken down on 12 December 2026 (resource group deleted, Key Vault purged), and `.github/workflows/ci-cd.yml` is disabled on GitHub. This page describes the deployment as it ran and was verified live. Rerunning Section 7 against a new resource group recreates it.

For system architecture and local development parity, see [`README.md`](../README.md), [`architecture.md`](architecture.md), and [`local-setup.md`](local-setup.md).

---

## 1. Azure Infrastructure Topology (`infra/main.bicep`)

All cloud resources live inside a single Azure Resource Group (e.g., `rg-fabrikam-prod`) provisioned idempotently via **Azure Bicep** (`infra/main.bicep`), with `location` parameterized (`resourceGroup().location`). Consolidating into one Resource Group guarantees clean environment teardown via a single `az group delete`.

```mermaid
flowchart TB
    Browser["Browser (Consultant / Manager)<br/>Next.js UI + native EventSource (SSE)<br/>HttpOnly; Secure Session Cookie"]

    subgraph RG["Azure Resource Group (Provisioned via infra/main.bicep)"]
        ACR["Azure Container Registry (ACR Basic)<br/>adminUserEnabled: false<br/>Immutable :&lt;git-sha&gt; Images"]

        subgraph ACA["Azure Container Apps Environment (Workload Profiles · Consumption)"]
            FE["Frontend Container App<br/>Next.js Standalone (0.25 vCPU / 0.5 GiB)<br/>External HTTPS Ingress · Fixed 1:1 Replica<br/>Runtime env: BACKEND_URL, HOSTNAME, PORT (zero secrets)"]
            BE["Backend Container App<br/>FastAPI + Uvicorn (0.5 vCPU / 1 GiB)<br/>Internal Ingress Only · Fixed 1:1 Replica<br/>asyncio.Queue · Token Pacer · pymupdf · python-docx"]
        end

        UAMI_FE["Frontend UAMI<br/>(AcrPull only)"]
        UAMI_BE["Backend UAMI<br/>(AcrPull · Key Vault Secrets User ·<br/>Storage Blob Data Contributor)"]

        PG[("PostgreSQL Flexible Server<br/>Standard_B1ms · Postgres 16<br/>TLS ssl=require")]
        Blob[("Azure Blob Storage<br/>Standard_LRS · Private Container<br/>fabrikam-files")]
        KV["Azure Key Vault (RBAC)<br/>AZURE_OPENAI_API_KEY · DATABASE_URL<br/>SESSION_SECRET · SEED_CONSULTANT_PASSWORD<br/>SEED_MANAGER_PASSWORD"]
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
* **Workload Profiles (Consumption) Environment:** `infra/main.bicep` explicitly configures `environmentMode: 'WorkloadProfiles'` (`Microsoft.App/managedEnvironments@2026-07-01`) with a `Consumption` workload profile so Azure Container Apps support Key Vault secret references (`keyVaultUrl`), which are disallowed on Azure's streamlined `Express` environment mode.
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
    KV-->>BE: Inject AZURE_OPENAI_API_KEY, DATABASE_URL, SESSION_SECRET, SEED_CONSULTANT_PASSWORD, SEED_MANAGER_PASSWORD into RAM

    Note over BE,AOAI: Flow B — Runtime (Consultant Uploads CV)
    BE->>AOAI: HTTPS /responses (store: false) using key from RAM
    BE->>Blob: Upload PDF & .docx via DefaultAzureCredential (no static keys)
```

* **User-Assigned Managed Identities (UAMI):** Bicep creates two UAMIs *before* the Container Apps and assigns their RBAC roles first, avoiding the System-Assigned Managed Identity chicken-and-egg failure on initial deployment:
  * **Frontend UAMI:** `AcrPull` only. Zero access to Key Vault, Blob Storage, PostgreSQL, or Azure OpenAI.
  * **Backend UAMI:** `AcrPull`, `Key Vault Secrets User`, and `Storage Blob Data Contributor`.
* **Zero Static Registry or Storage Keys:** ACR keeps `adminUserEnabled: false`, and Blob Storage is accessed passwordlessly via `DefaultAzureCredential` (`AZURE_STORAGE_ACCOUNT_URL`).
* **Key Vault Secret Hygiene:** `AZURE_OPENAI_API_KEY`, PostgreSQL credentials (assembled into `DATABASE_URL` with `ssl=require`), `SESSION_SECRET`, `SEED_CONSULTANT_PASSWORD`, and `SEED_MANAGER_PASSWORD` are passed into Bicep as `@secure()` parameters from the operator's terminal and stored directly in RBAC-enabled Key Vault (`enableRbacAuthorization: true`)—never committed to Git or exposed in client bundles. Consultant, Manager, and PostgreSQL admin credentials must be three distinct secrets (never reused across roles or infrastructure). If the very first revision encounters a transient 30–60s Key Vault RBAC propagation `403`, waiting 60 seconds and re-running the idempotent deploy resolves it.

---

## 3. Container Packaging, DB Bootstrap & Unbuffered SSE

* **Multi-Stage Production Dockerfiles:**
  * `backend/Dockerfile`: Installs locked dependencies via `uv sync --frozen` in a builder stage, copies the virtual environment into a slim non-root Python image with `pymupdf` and `python-docx`, and runs Uvicorn with `--proxy-headers`.
  * `frontend/Dockerfile`: Builds Next.js with `output: 'standalone'` into a minimal Node runner that reads `BACKEND_URL` strictly at runtime (never `NEXT_PUBLIC_`).
* **Idempotent Startup Bootstrap:** On Backend container start, `entrypoint.sh` executes:
  1. `alembic upgrade head` (applies schema migrations idempotently)
  2. `python -m app.services.seed` (strictly insert-only: seeds missing Consultant and Manager accounts with their distinct role passwords without overwriting existing hashes on restart)
  3. Conditional local Azurite container bootstrap (`ensure_container_exists`) when `AZURE_STORAGE_CONNECTION_STRING` is non-empty (e.g., `compose.prod.yaml`; skipped in Azure, where Bicep pre-provisions `fabrikam-files` and Backend authenticates via UAMI)
  4. `uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --no-access-log --no-server-header` (structured JSON request logs are emitted by FastAPI's ASGI middleware while skipping `/api/health` noise and hiding the server banner)
  Azure Container Apps Startup and Liveness probes on the Backend check `/api/health` (`SELECT 1` on PostgreSQL + read-only Blob container verification via `get_container_properties()`) before shifting traffic to a new revision.
* **HTTPS Cookies, Security Headers & Unbuffered SSE:** Production sets `COOKIE_SECURE=true` and `MOCK_AI=false`. Next.js sets strict response security headers (`Strict-Transport-Security`, `Content-Security-Policy` with `frame-ancestors 'none'`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Permissions-Policy`), disables `X-Powered-By`, and applies `Cache-Control: no-store` to proxied `/api/*` responses (including error responses on the SSE route handler). Live batch updates stream through Azure's Envoy ingress and Next.js's dedicated SSE Route Handler (`/api/positions/[id]/events`) with `Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no`, and 15-second `: ping` heartbeats to prevent proxy buffering or idle disconnects.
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

*(The provisioned Azure OpenAI `/responses` endpoint is external to the Resource Group and billed separately. Calibration measured ~2,650 tokens per CV on average — about **$0.0093 per CV** (~$9.30 per 1,000 CVs) and up to ~$0.043 for the densest 5%, at `gpt-5.1` list price of $1.25 / 1M input and $10 / 1M output tokens; rejecting a non-CV costs ~$0.0014. Verify against the active Azure price sheet. See [`pipeline-calibration.md`](pipeline-calibration.md#2-cost-speed--capacity-10000-tpm-quota).)*

---

## 6. How a Change Is Released (CI/CD Pipeline)

> **Disabled:** The workflow is turned off on GitHub, so pushes and PRs trigger neither CI nor deploys. Re-enable it with `gh workflow enable "CI/CD"` only after recreating the Azure environment and its Actions variables and secrets (Section 7).

Releases are automated via `.github/workflows/ci-cd.yml` using passwordless **GitHub OIDC Federated Credentials** (OpenID Connect) scoped strictly to the repository's `main` branch and single Resource Group—zero static `AZURE_CREDENTIALS` secrets.

```mermaid
flowchart LR
    Push["git push / PR"] --> CI_BE["Backend CI<br/>uv run ruff check<br/>uv run pytest (MOCK_AI=true)"]
    Push --> CI_FE["Frontend CI<br/>npm test · npm run lint<br/>npm run build"]

    CI_BE --> Gate{"All CI Checks Pass<br/>& Branch == main?"}
    CI_FE --> Gate

    Gate -- "No / No App Code Changed" --> Stop["Skip Deploy"]
    Gate -- "Yes (Code Changed)" --> OIDC["Passwordless OIDC Login<br/>(GitHub → Azure Entra ID)"]
    OIDC --> Build["Build & Push Changed Image(s)<br/>Tagged :&lt;github.sha&gt; to ACR"]
    Build --> Update["az containerapp update<br/>(Backend and/or Frontend)"]
    Update --> Health["Startup Bootstrap (Alembic + Seed)<br/>& GET /api/health == 200 OK"]
    Health --> Live["Zero-Downtime Revision Swap"]
```

* **Zero-Token CI Gate:** Every PR and push to `main` runs `uv run ruff check`, `uv run pytest` (with a PostgreSQL 16 service container so concurrency tests also execute), `npm test`, `npm run lint`, and `npm run build` with `MOCK_AI=true` (real `pymupdf` and `python-docx` on synthetic in-memory PDFs; zero Azure OpenAI tokens consumed).
* **Path-Filtered CD:** Only changes under `backend/**` or `frontend/**` trigger Docker builds and deployments (rebuilding and updating only the affected Container App); docs-only (`docs/**`, `README.md`), IaC, or workflow-only commits skip image builds and deploys.
* **Immutable SHA Tags & Rollback:** Images are tagged with `${{ github.sha }}` for exact commit traceability. Azure Container Apps boots the new revision, verifies `/api/health`, and shifts traffic automatically; the CD workflow confirms `latestReadyRevisionName` matches `${{ github.sha }}` before running the public `GET /api/health` check. If a logic issue appears after rollout, rolling back is a single revision activation in Azure or `git revert` on `main`.
* **Production Release-Window Evolution:** Once live consultants are onboarded, switching the CD trigger from `push: main` to release tags (`v*` / `hotfix-*`) deployed during low-activity hours prevents Backend container swaps from interrupting active in-memory CV batches.

---

## 7. Operator Deployment & GitHub OIDC Runbook

Run all live `az` commands from an authenticated operator terminal (`az login`) so live Azure credentials and `@secure()` secrets never pass through an automated agent or commit history.

### 7.1 Pre-Deploy Region Policy & PostgreSQL SKU Availability Check

Confirm your target region is permitted by any subscription region policy (common on Azure for Students / Free subscriptions) and supports `Standard_B1ms` before creating the Resource Group:

```bash
# Optional: check subscription region policy allow-list (empty if unrestricted)
az policy assignment list \
  --query "[].parameters.listOfAllowedLocations.value[]" -o tsv | sort -u

LOCATION="mexicocentral"
RG="rg-fabrikam-prod"

az postgres flexible-server list-skus --location "$LOCATION" \
  --query "[?contains(supportedServerEditions[].supportedServerSkus[].name, 'Standard_B1ms')].name" \
  -o table
```

### 7.2 Provision Infrastructure & Roll Out Initial Images

Create the Resource Group and run a clean two-pass idempotent Bicep deployment:
1. **Pass 1 (`deployContainerApps=false`):** Provisions ACR, both UAMIs + RBAC role assignments (giving Azure RBAC propagation a head start), Key Vault + secrets, PostgreSQL 16, private Blob Storage (`fabrikam-files`), Log Analytics + Application Insights, and the Container Apps Environment (`WorkloadProfiles`).
2. **Build & push initial images** via `az acr login` + local `docker build --platform linux/amd64` + `docker push` (works on all Azure subscriptions, including Student/Free subscriptions where remote ACR Tasks / `az acr build` is restricted).
3. **Pass 2 (`deployContainerApps=true`):** Provisions the Backend (internal, with `/api/health` Startup/Liveness probes) and Frontend (external, port `3000`) Container Apps wired to the freshly pushed images.

```bash
az group create --name "$RG" --location "$LOCATION"

# Set @secure() values in your local shell (never commit to Git)
export AZURE_OPENAI_ENDPOINT="https://<your-resource>.openai.azure.com/openai/v1/"
export AZURE_OPENAI_API_KEY="<your-azure-openai-api-key>"
export POSTGRES_ADMIN_PASSWORD="<strong-distinct-postgres-password>"
export SESSION_SECRET="$(openssl rand -hex 32)"
export SEED_CONSULTANT_PASSWORD="<strong-distinct-consultant-password>"
export SEED_MANAGER_PASSWORD="<strong-distinct-manager-password>"

# Pass 1: Core infrastructure, ACR, UAMIs, RBAC, Key Vault, DB, Storage, Monitoring
az deployment group create \
  --resource-group "$RG" \
  --template-file infra/main.bicep \
  --parameters \
    location="$LOCATION" \
    deployContainerApps=false \
    azureOpenAiEndpoint="$AZURE_OPENAI_ENDPOINT" \
    azureOpenAiApiKey="$AZURE_OPENAI_API_KEY" \
    postgresAdminPassword="$POSTGRES_ADMIN_PASSWORD" \
    sessionSecret="$SESSION_SECRET" \
    seedConsultantPassword="$SEED_CONSULTANT_PASSWORD" \
    seedManagerPassword="$SEED_MANAGER_PASSWORD"

ACR_NAME=$(az deployment group show -g "$RG" -n main --query properties.outputs.acrName.value -o tsv)
ACR_LOGIN_SERVER=$(az deployment group show -g "$RG" -n main --query properties.outputs.acrLoginServer.value -o tsv)
INIT_TAG=$(git rev-parse HEAD)

# Build and push immutable commit-SHA images to ACR
az acr login --name "$ACR_NAME"
docker build --platform linux/amd64 -t "${ACR_LOGIN_SERVER}/backend:${INIT_TAG}" ./backend
docker push "${ACR_LOGIN_SERVER}/backend:${INIT_TAG}"
docker build --platform linux/amd64 -t "${ACR_LOGIN_SERVER}/frontend:${INIT_TAG}" ./frontend
docker push "${ACR_LOGIN_SERVER}/frontend:${INIT_TAG}"

# Pass 2: Provision Backend + Frontend Container Apps on the built images
az deployment group create \
  --resource-group "$RG" \
  --template-file infra/main.bicep \
  --parameters \
    location="$LOCATION" \
    deployContainerApps=true \
    backendImage="${ACR_LOGIN_SERVER}/backend:${INIT_TAG}" \
    frontendImage="${ACR_LOGIN_SERVER}/frontend:${INIT_TAG}" \
    azureOpenAiEndpoint="$AZURE_OPENAI_ENDPOINT" \
    azureOpenAiApiKey="$AZURE_OPENAI_API_KEY" \
    postgresAdminPassword="$POSTGRES_ADMIN_PASSWORD" \
    sessionSecret="$SESSION_SECRET" \
    seedConsultantPassword="$SEED_CONSULTANT_PASSWORD" \
    seedManagerPassword="$SEED_MANAGER_PASSWORD"
```

> **Key Vault RBAC Propagation Note:** If the very first Backend revision hits a transient 30–60 second `403 Forbidden` while Azure propagates the Backend UAMI's `Key Vault Secrets User` role, wait 60 seconds and re-run the idempotent Pass 2 `az deployment group create` command.
>
> **Re-running Bicep & Teardown Notes:**
> - Always pass the currently running `backendImage` and `frontendImage` tags if you re-run `infra/main.bicep` after CI/CD rollouts so Container Apps do not revert to `:latest`.
> - Key Vault uses a 7-day soft-delete retention window; if you delete and recreate the same Resource Group within 7 days, purge the deleted vault first (`az keyvault purge --name <kv-name> --location "$LOCATION"`).

Read the remaining deployment outputs needed for GitHub Actions and smoke testing:

```bash
az deployment group show -g "$RG" -n main --query properties.outputs -o table
```

### 7.3 One-Time GitHub Actions OIDC Setup

Create a Resource-Group-scoped **User-Assigned Managed Identity (UAMI)** with an OIDC Federated Credential scoped strictly to `main` and grant `Contributor` strictly on the single Resource Group (`$RG`). Using a UAMI requires zero Entra ID Directory admin permissions (works on university and locked-down enterprise tenants) and tears down cleanly with `az group delete`:

```bash
GITHUB_ORG="<github-owner-or-org>"
GITHUB_REPO="<github-repo-name>"
SUBSCRIPTION_ID=$(az account show --query id -o tsv)
TENANT_ID=$(az account show --query tenantId -o tsv)
OIDC_UAMI="fabrikam-uami-github-oidc"

az identity create --name "$OIDC_UAMI" --resource-group "$RG" --location "$LOCATION"
APP_ID=$(az identity show -g "$RG" -n "$OIDC_UAMI" --query clientId -o tsv)
SP_OBJECT_ID=$(az identity show -g "$RG" -n "$OIDC_UAMI" --query principalId -o tsv)

az identity federated-credential create \
  --name "github-main-deploy" \
  --identity-name "$OIDC_UAMI" \
  --resource-group "$RG" \
  --issuer "https://token.actions.githubusercontent.com" \
  --subject "repo:${GITHUB_ORG}/${GITHUB_REPO}:ref:refs/heads/main" \
  --audiences "api://AzureADTokenExchange"
# Note: newer GitHub repositories emit immutable owner/repo IDs in the OIDC subject
# (e.g., repo:<owner>@<owner_id>/<repo>@<repo_id>:ref:refs/heads/main). If azure/login
# reports AADSTS700213, re-run the command above with the exact subject shown in the error.

az role assignment create \
  --assignee-object-id "$SP_OBJECT_ID" \
  --assignee-principal-type ServicePrincipal \
  --role Contributor \
  --scope "/subscriptions/${SUBSCRIPTION_ID}/resourceGroups/${RG}"

echo "AZURE_CLIENT_ID=$APP_ID"
echo "AZURE_TENANT_ID=$TENANT_ID"
echo "AZURE_SUBSCRIPTION_ID=$SUBSCRIPTION_ID"
```

### 7.4 GitHub Repository Secrets & Variables

Configure these in **Settings → Secrets and variables → Actions** for `.github/workflows/ci-cd.yml`:

| Type | Name | Value Source |
| :--- | :--- | :--- |
| **Secret** | `AZURE_CLIENT_ID` | GitHub OIDC UAMI `clientId` from Section 7.3 |
| **Secret** | `AZURE_TENANT_ID` | Azure Tenant ID from Section 7.3 |
| **Secret** | `AZURE_SUBSCRIPTION_ID` | Azure Subscription ID from Section 7.3 |
| **Variable** | `AZURE_RESOURCE_GROUP` | Resource Group name (e.g., `rg-fabrikam-prod`) |
| **Variable** | `AZURE_ACR_NAME` | Bicep output `acrName` |
| **Variable** | `AZURE_BACKEND_APP_NAME` | Bicep output `backendAppName` (e.g., `fabrikam-backend`) |
| **Variable** | `AZURE_FRONTEND_APP_NAME` | Bicep output `frontendAppName` (e.g., `fabrikam-frontend`) |
| **Variable** | `AZURE_FRONTEND_FQDN` | Bicep output `frontendPublicFqdn` |

### 7.5 Rotating Account & PostgreSQL Passwords

Normal Backend container startups run `python -m app.services.seed` (insert-only), so updating Key Vault secrets alone never silently overwrites existing user hashes. When `COOKIE_SECURE=true`, backend configuration also rejects dev default passwords and any password reused across Consultant, Manager, and `DATABASE_URL`. Rotate credentials explicitly from an authenticated operator terminal:

```bash
set -euo pipefail
RG="rg-fabrikam-prod"
KV_NAME=$(az keyvault list -g "$RG" --query "[0].name" -o tsv)
BACKEND_APP="fabrikam-backend"

# 1. Generate 3 distinct secrets (Consultant, Manager, and PostgreSQL admin)
export SEED_CONSULTANT_PASSWORD="<new-distinct-consultant-password>"
export SEED_MANAGER_PASSWORD="<new-distinct-manager-password>"
export POSTGRES_ADMIN_PASSWORD="<new-distinct-postgres-password>"

# 2. Preserve existing unchanged Azure OpenAI + session secrets (never pass empty values!)
#    Requires Key Vault Secrets User on your operator identity (or export them from your local secret store).
export AZURE_OPENAI_ENDPOINT=$(az containerapp show -g "$RG" -n "$BACKEND_APP" \
  --query "properties.template.containers[0].env[?name=='AZURE_OPENAI_ENDPOINT'].value | [0]" -o tsv)
export AZURE_OPENAI_API_KEY=$(az keyvault secret show --vault-name "$KV_NAME" --name "azure-openai-api-key" --query value -o tsv)
export SESSION_SECRET=$(az keyvault secret show --vault-name "$KV_NAME" --name "session-secret" --query value -o tsv)
BACKEND_IMAGE=$(az containerapp show -g "$RG" -n "$BACKEND_APP" --query "properties.template.containers[0].image" -o tsv)
FRONTEND_IMAGE=$(az containerapp show -g "$RG" -n "fabrikam-frontend" --query "properties.template.containers[0].image" -o tsv)

for var in AZURE_OPENAI_ENDPOINT AZURE_OPENAI_API_KEY SESSION_SECRET \
           BACKEND_IMAGE FRONTEND_IMAGE \
           POSTGRES_ADMIN_PASSWORD SEED_CONSULTANT_PASSWORD SEED_MANAGER_PASSWORD; do
  : "${!var:?Missing required value for $var}"
done

# 3. Update Key Vault + PostgreSQL via Bicep (preserving the currently running image tags)
az deployment group create \
  --resource-group "$RG" \
  --template-file infra/main.bicep \
  --parameters \
    deployContainerApps=true \
    backendImage="$BACKEND_IMAGE" \
    frontendImage="$FRONTEND_IMAGE" \
    azureOpenAiEndpoint="$AZURE_OPENAI_ENDPOINT" \
    azureOpenAiApiKey="$AZURE_OPENAI_API_KEY" \
    postgresAdminPassword="$POSTGRES_ADMIN_PASSWORD" \
    sessionSecret="$SESSION_SECRET" \
    seedConsultantPassword="$SEED_CONSULTANT_PASSWORD" \
    seedManagerPassword="$SEED_MANAGER_PASSWORD"

# 4. Restart the active Backend revision so Key Vault secret refs reload cleanly
REV=$(az containerapp show -g "$RG" -n "$BACKEND_APP" --query "properties.latestReadyRevisionName" -o tsv)
az containerapp revision restart -g "$RG" -n "$BACKEND_APP" --revision "$REV"

# 5. Opt-in hash rotation inside the Backend container (updates existing bcrypt rows)
az containerapp exec \
  -g "$RG" -n "$BACKEND_APP" \
  --command "python -m app.services.seed --reset-passwords"
```

Verify post-rotation that Consultant (`clara.whitfield@fabrikam.example`) authenticates only with `SEED_CONSULTANT_PASSWORD` (rejecting `SEED_MANAGER_PASSWORD` with `401`) and Manager (`daniel.okafor@fabrikam.example`) authenticates only with `SEED_MANAGER_PASSWORD` (rejecting `SEED_CONSULTANT_PASSWORD` with `401`).
