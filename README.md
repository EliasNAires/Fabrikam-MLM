# Fabrikam Candidate Report Generator

Internal web application for **Fabrikam Executive Search** that converts batches of candidate CVs (PDF) into formatted Word (`.docx`) candidate reports using Fabrikam's own Word templates—while allowing Managers to upload, review, and version templates without developer involvement.

> **Project Status:** Architecture and specs are locked (Batch 1 clarifications D1–D5 incorporated). Local dev scaffolding, authentication/role separation, Position management, Template Management & Versioning, the full CV Extraction & `.docx` Report Rendering pipeline, finishing workflows (authenticated `.docx`/`.zip` downloads, rollback-aware regeneration, validated CV replacement, duplicate-candidate indicators, and Manager cascading deletions), reliability/SSE/concurrency hardening, Azure Bicep IaC, Docker packaging, security headers, and GitHub Actions OIDC CI/CD are implemented and deployed (Track 1 automated tests + PostgreSQL multi-session concurrency suite + Track 2 live `/responses` check verified); Track 3 calibration and unseen-template benchmarking remain.

## 1. Overview (What This System Does)

Fabrikam Executive Search fills senior roles (**Positions**) for hiring companies. For each open position, a consultant prepares a shortlist of candidates and presents a formatted Word report for every candidate together to the hiring client.

Today, consultants copy candidate data from PDF CVs into Fabrikam's Word template by hand—a slow, inconsistent, and error-prone process.

**Target workflow:**

1. A **Consultant** creates a **Position** (job title and hiring company) and uploads a batch of candidate CVs (PDF).
2. The system extracts the fields requested by the active Word template, populates the template while preserving Fabrikam's exact styling and layout, and tracks each report's status live.
3. The consultant downloads the generated `.docx` reports (individually or as a batch ZIP), fills in the candidate comments placeholder and any final edits directly in Microsoft Word, and sends the shortlist to the hiring company.
4. A **Manager** can upload a new human-written `.docx` template, review and confirm it before activation, switch back to any earlier version, and delete positions or candidate data.

## 2. Users & Roles (Permissions Matrix)

All authenticated users share read visibility across Positions so consultants can collaborate on shortlists. Template governance and destructive deletions are restricted to Managers. See [`docs/functional-spec.md`](docs/functional-spec.md) for the full specification.

| Action | Consultant | Manager |
| :--- | :---: | :---: |
| Sign in / Sign out | ✅ | ✅ |
| View all Positions, Candidates, and live Report statuses | ✅ | ✅ |
| Create a Position (Job Title + Hiring Company) | ✅ | ✅ |
| Upload candidate CVs (single or batch PDF) & update an existing candidate's CV | ✅ | ✅ |
| Regenerate a report (single or bulk) & retry failed jobs | ✅ | ✅ |
| Download individual `.docx` reports & Position batch `.zip` | ✅ | ✅ |
| Upload, review, confirm, cancel, or reactivate Template versions | ❌ | ✅ |
| Configure default missing-field rules during Template Review & Confirm | ❌ | ✅ |
| Delete Positions or Candidate data (cascading wipe of CVs & Reports) | ❌ | ✅ |

## 3. Architecture & Design

### How the Components Fit Together

*Full Functional & Non-Functional Requirements, Permissions Matrix, and Edge-Case Decision Table live in [`docs/functional-spec.md`](docs/functional-spec.md). The data model lives in [`docs/erd.md`](docs/erd.md), the CV processing flow in [`docs/sequence.md`](docs/sequence.md), the CV extraction and `.docx` rendering pipeline in [`docs/cv-to-reports.md`](docs/cv-to-reports.md), the template ingestion and versioning workflow in [`docs/template_management.md`](docs/template_management.md), the System Architecture Diagram in [`docs/architecture.md`](docs/architecture.md), the Azure infrastructure, security boundaries, cost breakdown, and CI/CD release guide in [`docs/deployment-and-release.md`](docs/deployment-and-release.md), and the synthetic calibration and evaluation methodology in [`docs/pipeline-calibration.md`](docs/pipeline-calibration.md).*

### Key Technical Decisions & Rationale

* **Dual Storage (Relational DB + Blob Storage):** Structured state, metadata, template schemas, and extracted data are stored in PostgreSQL, while binary artifacts (uploaded CV PDFs, template `.docx` files, and generated report `.docx` files) are stored in Azure Blob Storage. Persisting original CVs enables on-demand report regeneration when a new template adds fields; persisting generated reports enables instant individual and batch ZIP downloads.
* **Text-First PDF Extraction (with Vision Fallback):** Extract raw text and PDF metadata first rather than defaulting to base64 page images, keeping token consumption low and latency fast under the 10,000 TPM Azure OpenAI limit. Vision (`input_image`) is reserved strictly as a fallback when a PDF is scanned/image-only and yields near-empty text.
* **Two-Call CV Pipeline (`Classify` → `Extract`):** Uses the provisioned `/responses` API with Structured Outputs (`"store": false`) — probing `/openai/v1/decisions` on the provisioned Azure deployment returned `400 ("The requested operation is unsupported.")`, so all AI calls standardize on `/responses`. Each CV runs two focused calls: **Call 1 (Classify)** checks `is_cv` and prose-only `is_english` using only the first ~2,000 characters (or Page 1 only for scanned PDFs, `max_output_tokens=150`, or `500` for reasoning models) so non-CVs never burn extraction or multi-page Vision tokens; **Call 2 (Extract)** extracts dynamically against `TEMPLATE.schema` plus `full_name`, `current_role`, and `current_company` (dynamic `max_output_tokens`: CV size + 500, min 1,000, max 6,000, and always small enough that `estimated_input + max_output_tokens` fits the 10k deployment quota; one retry at that ceiling if the JSON comes back truncated).
* **Live Processing Experience as a Centerpiece:** Batch progress is where consultants spend their waiting time, so status changes are pushed live (Server-Sent Events with 15s `: ping` heartbeats, bounded per-user job replay + `sync` framing, initial-open and reconnect `GET /api/positions/{id}` reconciliation, `401`/backoff recovery, and heartbeat session-expiry checks) and rendered as a signature three-step stage line (*Checking → Reading CV → Building report*) across both uploads and bulk `Regenerate all`. Progress only advances on real events (no fabricated progress or early completion; ETA calibration is deferred to Track 3), and files waiting for AI capacity show `Waiting for AI capacity` and resume their active stage once capacity frees up (D15).
* **Document Pipeline (`pymupdf` + `python-docx`):** `pymupdf` performs pre-AI file checks (`%PDF-`, 10 MB, readable/unencrypted), fast text-first PDF extraction (`>= 100` chars), and 150 DPI PNG Vision fallback capped at 5 pages for scanned PDFs. `python-docx` walks each uploaded `.docx` into a numbered XML outline that Azure OpenAI maps into `TEMPLATE.schema` across four Word fill patterns, multi-anchor `targets[]`, and five element buckets. At render time, `python-docx` pre-resolves XML pointers up front, executes clones and deletions in reverse document order (cloning before deleting on overlapping instruction/prototype anchors), edits text runs in place (including run-split inline replacements), strips generator instructions, applies template-scoped bolding and `date_format` fallback (`%-d %B %Y`), and enforces missing-field rules and locks deterministically with zero LLM calls (D17; see [`docs/template_management.md`](docs/template_management.md) and [`docs/cv-to-reports.md`](docs/cv-to-reports.md)).
* **Backend (`FastAPI` + `SQLAlchemy 2.0` + `asyncpg`):** Async Python API on Uvicorn with SQLAlchemy 2.0 (`asyncpg`) and Alembic async migrations. CPU-bound PDF and `.docx` work runs in worker threads (`asyncio.to_thread`). Batch concurrency uses a fixed-size `asyncio.Queue` worker pool with startup recovery of stuck busy reports (`lifespan` resets interrupted `queued`/`validating`/`extracting`/`generating` rows to `failed` before starting workers), batch-level active-template snapshotting, an in-memory 60-second sliding-window token bucket (`OPENAI_TPM_LIMIT`, reserving `est_input + max_output_tokens` up front and reconciling with `usage.total_tokens`), a 3-try `429` retry loop (`AsyncOpenAI(max_retries=0)`, honoring `Retry-After` / `retry-after-ms`), atomic conditional-`UPDATE` concurrent regeneration guards, commit-on-success Blob→DB write ordering (with PII-free `report.docx` blob paths and post-commit cleanup isolation), prefix-based Manager deletions with 3-attempt transient blob retries, RFC 5987 / cross-platform sanitized `.docx` & deduplicated `.zip` exports, a single per-Position SSE stream (with bounded job replay, `sync` framing, and stateless heartbeat session validation), and an owner-scoped in-memory template draft store (30-minute TTL).
* **Frontend (`Next.js` + `Tailwind CSS` + `shadcn/ui`):** Next.js (App Router, TypeScript) serves a light-mode UI built on Tailwind v4 design tokens (single navy accent `#1e3a5f`, WCAG AA contrast, Inter, `lucide-react`) with pre-upload CV staging, multi-select bulk regeneration/download, a right-hand candidate detail sheet, custom in-app leave confirmation modals (with `beforeunload` fallback) for unsaved session states, and resilient native `EventSource` SSE updates (`401` session-expiry detection, exponential-backoff reconnect, and unreplayed-upload recovery via `Lost connection — Retry`). It also acts as a thin Backend-for-Frontend proxy (`/api/*` → FastAPI, with the unbuffered SSE Route Handler returning `503` if FastAPI is unreachable) on a single domain without CORS complexity.
* **Azure Hosting & IaC (`Bicep`):** Provisioned in a single Resource Group with Azure Container Registry (`Basic`, `adminUserEnabled: false`), two Azure Container Apps in one Consumption Environment (Next.js external HTTPS ingress; FastAPI internal-only ingress; both fixed at `1:1` replicas), User-Assigned Managed Identities (Frontend: `AcrPull` only; Backend: `AcrPull`, `Key Vault Secrets User`, `Storage Blob Data Contributor`), Azure Database for PostgreSQL Flexible Server (`Standard_B1ms`, TLS enforced), private Azure Blob Storage, RBAC-enabled Azure Key Vault, Log Analytics / Application Insights, and passwordless GitHub Actions OIDC CI/CD (see [`docs/deployment-and-release.md`](docs/deployment-and-release.md)).

### Core Workflows

#### 3.1 Preparing the Reports of a Position

```mermaid
flowchart TD
    A[Consultant creates Position<br/>Job Title + Hiring Company] --> B[Upload batch of PDF CVs]
    B --> C[Queue jobs & extract PDF text/metadata<br/>Vision fallback if scanned]
    C --> D{Valid CV &<br/>in English?}
    D -- No --> E[Show as 'Not a CV' or 'Not in English'<br/>in post-batch summary - not saved]
    E -. Process anyway .-> F
    D -- Yes --> F[Extract fields per Active Template]
    F --> I[Render .docx report]
    I --> J[Apply missing-field rules & locks,<br/>remove empty sections, auto-fill Cover metadata]
    J --> K[Save Candidate & Report<br/>Status: Ready<br/>List blank fields if any]
    K --> G{Deterministic name match<br/>on Position view?}
    G -- Yes --> H[Show non-blocking<br/>Possible duplicate badge on demand]
    G -- No --> M[Download individual .docx<br/>or Batch .zip]
    H --> M
    M --> N[Consultant adds comments & final edits<br/>in Microsoft Word]
    K -. Update CV / Regenerate .-> C
```

#### 3.2 Changing the Template

```mermaid
flowchart TD
    A[Manager uploads human-written .docx<br/>as Fabrikam writes it] --> B[System parses template<br/>& detects fields/structure]
    B --> B2[Match fields to Active version<br/>exact label first, then AI suggestion]
    B2 --> C[Review & Confirm Screen<br/>Manager inspects grouped items,<br/>dismisses false positives & corrects matches]
    C --> D[Manager configures missing-field toggles<br/>Keep blank / Remove line · Keep / Remove section]
    D --> E{Manager decision}
    E -- Cancel / 30m TTL --> F[Evict Draft from RAM<br/>No DB/Blob writes]
    E -- Confirm --> G[Upload .docx to Blob & atomically<br/>set Active / archive previous]
    G --> H[New uploads use Active template]
    G --> I[Existing reports stay as-is showing<br/>their template version; Regen uses Active]
    G -. Rollback anytime .-> J[Manager reactivates any<br/>earlier Archived version]
```

### Core State Lifecycles

#### Report Generation Lifecycle

```mermaid
stateDiagram-v2
    [*] --> Queued: CV uploaded
    Queued --> Validating: New upload / Updated CV
    Queued --> Extracting: Regenerate / Process anyway
    Validating --> Extracting: Valid English CV
    Validating --> Flagged: Not a CV / Not in English (new upload)
    Validating --> Failed: Rejected CV replacement (prior report kept)
    Extracting --> Generating: Fields extracted
    Generating --> Ready: .docx saved
    Validating --> Failed: Parse or AI error
    Extracting --> Failed: AI error
    Generating --> Failed: Render or storage error

    Ready --> Queued: Updated CV / Regenerate
    Failed --> Queued: Retry (resend upload or retry regen)
    Flagged --> Queued: Process anyway
    Flagged --> [*]
```

#### Template Version Lifecycle

```mermaid
stateDiagram-v2
    [*] --> Draft: Manager uploads .docx (not saved)
    Draft --> Cancelled: Manager cancels (nothing saved)
    Draft --> Active: Manager confirms (saved)
    Active --> Archived: Another version activated
    Archived --> Active: Manager reactivates
    Cancelled --> [*]
```

## 4. Decision Log

### Stakeholder Clarifications (Batch 1 — Answered by Fabrikam)

| ID | Question / Ambiguity | Status | Confirmed Decision | Implementation Consequence |
| :--- | :--- | :--- | :--- | :--- |
| **D1** | **Missing CV fields (remove line vs. leave blank):** Is there a fixed firm-wide rule, or does it vary per position? | Answered | One rule per field, the same for every position (per-position overrides are not needed for this delivery). Contact details and hand-filled slots (e.g., `[Write your comments here]`) always stay even when empty. Empty sections can be removed. | Managers configure per-field rules (`remove_line` / `leave_blank`) on the template during Review & Confirm—no Position overrides. Contact fields are locked to `leave_blank`, hand-filled slots are locked to `keep_placeholder`, and empty sections are removed. |
| **D2** | **Mid-position template updates:** Should existing reports stay as-is when a new template activates, and which version applies to new uploads? | Answered | Each report is generated with the template active at that moment, including when regenerated. | Existing reports remain unchanged until manually regenerated; regeneration always uses the currently Active template. Each report displays the template version it used (no `Outdated Template` badge). |
| **D3** | **Ordering & emphasis defaults:** Current template drops the previous template's instructions for oldest-first order and bolding the main degree. | Answered | An instruction written in a template applies only to reports made with that template and never appears in the final report. The current template gives no ordering instruction. | Remove hardcoded oldest-first / bold-degree defaults. Detect generator instructions during template parsing, apply them only to that template version, and strip the instruction text from the rendered `.docx`. |
| **D4** | **Non-CV files in a batch (e.g., cover letters):** Skip without creating a candidate? | Answered | A document that is not a CV gets no report; handling is up to us. | Keep the pre-extraction classification gate flagging non-CVs as `Flagged (Not a CV)` without saving or creating a candidate, with `Discard` / `Process anyway` (override for false positives). Non-English handling remains a self-adopted default (see D12). |
| **D5** | **Cover details, Comments line & visibility:** Auto-fill `Date` and `Prepared by`? Leave Comments untouched? Can all consultants see all positions? | Answered | `Date` = generation date in the template's own format (e.g., `2 November 2026`), refreshed on regeneration. `Prepared by` = email of the consultant who generates the report. Comments placeholder (`[Write your comments on the candidate here.]`) stays verbatim in the report for Word. *(Shared visibility was not addressed and remains a self-adopted default.)* | Store `date_format` in `TEMPLATE.schema` and `generated_by` on `REPORT`; recompute `Date` and `Prepared by` on every (re)generation. Drop in-app comments and keep `keep_placeholder` slots verbatim. Share position read visibility across both roles while restricting template and delete actions to Managers. |

### Self-Adopted Requirement Decisions

| ID | Ambiguity / Edge Case | Adopted Decision | Implementation Consequence |
| :--- | :--- | :--- | :--- |
| **D6** | **Updating an existing candidate's CV** (e.g., newer CV with changed role, phone, or family status) | Treat the newly uploaded CV as the sole source of truth (full replacement, no field-level merging with prior data). | Re-extract cleanly from the latest uploaded PDF on candidate update so stale personal details never leak into regenerated reports. |
| **D7** | **Processing status granularity & incomplete reports** | Expose explicit per-report statuses (`Queued`, `Validating`, `Extracting`, `Generating`, `Ready`, `Flagged (Not a CV / Non-English)`, `Failed`) mapped to plain UI labels (*Checking*, *Reading CV*, *Building report*, *Not a CV*, *Not in English*, *Couldn't read*), and surface any blank fields on ready reports. For new uploads, in-progress, `Flagged`, and `Failed` states live only in the uploader's session. | Track structured job states, record `blank_fields[]` (including missing contact details) to drive the `N blank field(s)` indicator and candidate detail sheet, and keep the post-batch decision panel open until every flagged/failed file is decided. |
| **D8** | **Batch report downloads** | Support both individual `.docx` downloads and a single "Download all (.zip)" action per position. | Provide an authenticated endpoint to stream a ZIP archive of all `Ready` reports for a position. |
| **D9** | **Candidate scoping (per-position vs. global pool)** | Scope candidates strictly to a single Position (`Position 1 → N Candidates`). | Prevents consultants from causing side effects on positions they aren't working on, keeps deletion boundaries clean, and matches the brief's rule that each uploaded CV creates a new candidate. |
| **D10** | **Duplicate-candidate detection** | Detect potential duplicates using deterministic/mechanical rules (e.g., matching name/surname within the same position post-extraction) rather than AI matching, and surface a non-blocking warning so the consultant decides. | Avoids unnecessary LLM token cost and false auto-merges; keeps candidate creation explicit while showing a `Possible duplicate` badge with a tooltip listing matching candidates (`duplicate_of[]`, computed on demand). |
| **D11** | **Manager missing-field configuration UX** | Place the firm-wide missing-field configuration inside the Template **Review & Confirm** phase as per-field (`Keep blank` / `Remove line`) and section-level (`Keep section` / `Remove section`) toggles, pre-filled with smart defaults. Contact fields and hand-filled slots are shown as locked (`Always kept`). Detected fields, manual slots, and generator instructions are grouped separately, and Managers can **Dismiss** false positives (with **Undo** before Confirm). | Gives Managers a single, developer-free place to govern firm-wide field importance and reject parser false positives (omitted from `TEMPLATE.schema` and left as untouched boilerplate) while visually highlighting AI-suggested field matches. Confirm stays disabled if zero fields remain. |
| **D12** | **Non-English CVs** | Actively detect and flag non-English documents rather than silently attempting extraction. | Run a language check alongside the CV-classification gate and surface an explicit `Flagged (Non-English)` status so consultants can discard or override false positives. |
| **D13** | **Recognizing the same field across template versions** (so missing-field defaults carry over) | Match each new field to the Active version's fields in two passes: Pass 1 deterministic exact normalized-label match (skipping Pass 2 if 100% matched or on bootstrap with no Active template), then Pass 2 AI semantic suggestion for remaining unmatched fields vs. unclaimed Active fields. The Manager checks and corrects matches on Review & Confirm. | Each field has a permanent internal `key` (unique 1:1 per schema); matched fields reuse that `key` and inherit their missing-field policy automatically across versions and rollbacks while preserving the new template's visible label. |
| **D14** | **When a Candidate is created** | Create the Candidate and its Report together, only when the report is generated successfully. Flagged and failed uploads are not saved. | The stored PDF is kept only for successful candidates (used for regeneration); `Process anyway` and `Retry` resend the file from the browser. |
| **D15** | **Live processing experience** (batch progress is the centerpiece of the consultant's workflow) | The live status screen must impress when speed allows and never look broken in the worst case. Status changes are pushed live across a consistent stage line (*Checking → Reading CV → Building report*) for both uploads and bulk `Regenerate all`; progress advances strictly on real events (no fabricated percentages; ETA calibration is planned for Track 3), and queued files show `Waiting for AI capacity`. | Server-Sent Events from the backend drive stage indicators and batch completion bars; per-stage timing calibration for optional ETA estimates is tracked in Track 3. |
| **D16** | **Processing within the 10,000 TPM limit** | Run a single backend instance that keeps the job list, live statuses, and unconfirmed template drafts (30-minute TTL) in memory, processes several CVs at once, and paces AI calls by tokens used in the last minute (steady progress instead of bursts). On a 429, wait the suggested time and retry; mark `Failed` after 3 tries. | No separate queue or draft cache service; the instance count is fixed at one; the token limit is a configuration setting, so the same code runs faster on a larger quota. |
| **D17** | **`.docx` template engine for unseen human-written templates** | Use `python-docx` as a DOM-like XML walker/editor guided by an AI-generated anchor map (`TEMPLATE.schema`) covering four Word fill patterns, multi-anchor `targets[]` for repeated fields, and five element buckets, rather than injecting templating syntax (`docxtpl`/Jinja2) into the Word file. | Preserves Fabrikam's exact formatting automatically by cloning the template's own XML nodes, handles arbitrary unseen layouts, repeated field placements, and nested lists, strips generator instruction paragraphs, and keeps `.docx` rendering deterministic with zero LLM calls. |
| **D18** | **Container topology & API exposure** | Deploy as two Azure Container Apps in one Environment, both fixed at `minReplicas = maxReplicas = 1`: Next.js with external HTTPS ingress proxying `/api/*`, and FastAPI with internal-only ingress. | Provides a single public HTTPS entry point, eliminates CORS configuration and frontend cold starts during live demos, keeps Backend in-memory state intact (D16), and ensures the backend (holding the Azure OpenAI key) is never directly reachable from the internet. |
| **D19** | **Authentication mechanism (Entra ID vs. seeded accounts)** | Use app-managed authentication with seeded Consultant/Manager accounts and signed `HttpOnly` cookies (enforced via FastAPI `Depends`), rather than Entra ID Easy Auth for the challenge. | Reviewers can test both roles immediately without tenant or MFA friction, native `EventSource` sends cookies automatically, and swapping to Container Apps Built-in Entra ID Auth in production only changes `get_current_user`. |
| **D20** | **Secrets & Azure service access** | Use User-Assigned Managed Identities (Backend: `AcrPull`, `Key Vault Secrets User`, `Storage Blob Data Contributor`; Frontend: `AcrPull` only) and Azure Key Vault secret references for `AZURE_OPENAI_API_KEY`, `DATABASE_URL`, `SESSION_SECRET`, and `SEED_DEFAULT_PASSWORD`. | Avoids Bicep RBAC chicken-and-egg failures on first deploy, eliminates static ACR/Storage keys, and keeps all credentials strictly server-side in Azure Key Vault. |

## 5. Deployment & Release Process

*Full infrastructure topology, security boundaries, observability, and CI/CD diagrams live in [`docs/deployment-and-release.md`](docs/deployment-and-release.md).*

* **Hosting & Infrastructure:** Provisioned idempotently via Bicep (`infra/main.bicep`) in a single Azure Resource Group: Azure Container Registry (`Basic`, `adminUserEnabled: false`), Azure Container Apps Environment (`Workload Profiles · Consumption`; Next.js external HTTPS ingress and FastAPI internal-only ingress, both fixed at `1:1` replicas), Azure Database for PostgreSQL Flexible Server (`Standard_B1ms`, TLS enforced), private Azure Blob Storage (`fabrikam-files`), RBAC-enabled Azure Key Vault, and Log Analytics / Application Insights.
* **Authentication & Role Separation:** App-managed login with seeded Consultant and Manager accounts (non-default `SEED_DEFAULT_PASSWORD` from Key Vault), bcrypt password hashing, signed `HttpOnly; Secure` session cookies (`COOKIE_SECURE=true`), and per-route role enforcement via FastAPI `Depends` (`get_current_user`, `require_manager`). Designed for a clean swap to Container Apps Built-in Entra ID Auth in production.
* **Secrets Management:** User-Assigned Managed Identities grant passwordless ACR image pulls (`AcrPull`) and Backend Blob Storage access (`Storage Blob Data Contributor`), while pulling `AZURE_OPENAI_API_KEY`, `DATABASE_URL`, `SESSION_SECRET`, and `SEED_DEFAULT_PASSWORD` from Azure Key Vault via secret references (`Key Vault Secrets User`). Frontend holds zero secrets (runtime env: `BACKEND_URL`, plus standard `HOSTNAME`/`PORT`).
* **Cost Considerations:** Estimated steady-state run rate is **~$38–$54/month** (ACR Basic ~$5, Container Apps 1:1 FE/BE ~$17–$25, PostgreSQL `B1ms` ~$15–$20, Blob/Key Vault/Log Analytics free tier ~$1–$4), plus Azure OpenAI usage billed separately at roughly **$0.01 per CV on average** (≈$9 per 1,000 CVs at gpt-5.1 list price; see [`docs/pipeline-calibration.md`](docs/pipeline-calibration.md) §4b), fitting comfortably within a $100 Azure credit. The provisioned Azure OpenAI endpoint is external.
* **How a Change Is Released:** Automated via GitHub Actions (`.github/workflows/ci-cd.yml`). Stage 1 (`backend-ci` and `frontend-ci`) runs `uv run ruff check`, `uv run pytest` (backed by a PostgreSQL 16 CI service), `npm test`, `npm run lint`, and `npm run build` with `MOCK_AI=true` (zero AI tokens) on all PRs and pushes to `main`. Stage 2 (`deploy`, `main` only, path-filtered to deploy only when `backend/**` or `frontend/**` change) authenticates passwordlessly to Azure via **OIDC Federated Credentials**, builds and pushes immutable `:<github.sha>` images to ACR, updates the affected Container App(s) via `az containerapp update`, and verifies both the ready revision image SHA and `/api/health` (`200 OK`) after `entrypoint.sh` runs idempotent Alembic migrations and seeding.

## 6. Local Setup

**Prerequisites:** Docker, [`uv`](https://docs.astral.sh/uv/), and Node.js (`npm`).

```bash
cp .env.example .env
cp frontend/.env.local.example frontend/.env.local

# First-time setup (install deps, start Postgres/Azurite, migrate & seed DB)
(cd backend && uv sync) && (cd frontend && npm ci)
docker compose up -d
(cd backend && uv run alembic upgrade head && uv run python -m app.services.seed)

# Start local dev servers
./dev.sh
```

`./dev.sh` starts PostgreSQL 16 and Azurite (`compose.yaml`), syncs OpenAPI TypeScript types, and launches both apps: Frontend at `http://localhost:3000` and Backend health check at `http://localhost:8000/api/health`. For environment variables, resets, migrations, dev workflows, and testing gates, see [`docs/local-setup.md`](docs/local-setup.md).

## 7. Trade-offs & Known Limitations

* **Two-Role Model & Native Cloud Observability (No 3rd Admin Role):** Rather than building a custom in-app Admin panel for user provisioning and telemetry, the system sticks strictly to the two domain roles (**Consultant** and **Manager**) using seeded accounts / standard IdP-backed authentication and delegates operational observability, metrics, and logs to Azure-native tooling (Azure Monitor / Application Insights). This keeps scope focused on Fabrikam's core document pipeline while preserving production-grade monitoring.
* **Comments & Rich Edits in Microsoft Word (No Inline Editor):** Hand-filled consultant placeholders (e.g., `[Write your comments on the candidate here.]`) are kept verbatim in the generated `.docx` so consultants add comments and any rich formatting directly in Microsoft Word after download.
* **Flagged & Failed Uploads Are Not Saved:** They are visible only to the uploader and are lost if the browser tab is refreshed or closed, so a custom in-app leave confirmation modal (plus a native `beforeunload` fallback for tab close/reload) warns before navigating away while session-only files are uploading/in progress/undecided or a template draft is open.
* **Single Backend Instance:** Because in-progress upload jobs, the SSE replay buffer, and unconfirmed template drafts (30-minute TTL) live in memory, the backend runs as exactly one instance; a restart loses unfinished new-upload jobs and open template drafts (users re-upload or retry), and scaling out would require moving that state to a shared store. Persisted DB-backed regeneration and CV-replacement jobs interrupted by a restart are automatically recovered at startup (`lifespan` resets stuck busy `Report` rows to `failed` while keeping any previous `.docx` intact) so reports are never permanently trapped behind `409 Conflict`.
* **Manager Blob-Deletion Retries vs. Durable Outbox:** Manager Position and Candidate deletions commit PostgreSQL cascades first (immediate PII removal from the app) and then delete matching Azure Blob prefixes with up to 3 bounded retries and short exponential backoff. If Azure Blob Storage suffers a prolonged outage beyond those retries, the failure is logged without PII while the committed delete still succeeds (`204`); guaranteed cleanup across multi-minute storage outages is a Day-2 enhancement (persistent deletion outbox table or periodic storage reconciliation sweep).
* **Capacity Is Bounded by the 10k TPM Quota (Not Load-Tested):** At the calibrated average of ~2,650 tokens per CV, the provisioned 10,000 tokens-per-minute deployment allows roughly **3–4 CVs per minute (~180–230 per hour)**; larger batches queue behind `Waiting for AI capacity` rather than failing. This figure is calculated, not measured under production load. Typical AI time is ~5 s per CV, ~30 s for the densest 5%. AI cost is about **$0.01 per CV on average and up to ~$0.04** for the densest CVs at gpt-5.1 list price (see [`docs/pipeline-calibration.md`](docs/pipeline-calibration.md) §4b).
* **Template Reading Needs Manager Review:** Each template is read once by the AI at upload, and every report inherits that reading. A structural check re-reads the template (up to 3 sequential reads) when placeholders or the candidate-name slot are skipped, but **keep-blank vs. remove-line choices for optional fields can still vary between reads**. The Manager should check them on Review & Confirm before saving. Template upload calls run outside the CV token bucket, so uploading a template during a large batch can trigger `429` back-off on the shared quota.
* **Formatting Instructions Are Applied by the AI:** Only *bold* instructions map to a dedicated renderer effect (`is_primary`). Ordering instructions (e.g., *oldest first*) are applied by the extraction model and are not guaranteed for concurrent roles. Instructions the system does not recognise are not applied. A typed instruction-to-effect mapping is proposed for Day 2.
* **Scanned CVs:** Image-only PDFs are read from the **first 5 pages only**, and they are the one place where calibration observed a rare invented value (a phone number and marital status on a sparse scanned CV, once across all final runs). Consultants should check personal details on scanned CVs before sending a report.
* **English CVs Only:** The validation gate rejects non-English CVs by design; there is no translation path.
* **Synthetic-Heavy Evidence:** Accuracy figures come from deliberately adversarial synthetic CVs plus a manual review of six real Fabrikam CVs. Anonymised real CVs for automated regression (Golden CVs) and a production load test are still pending.
* **Stateless SSE Session Validation:** Long-lived SSE streams re-validate the signed session cookie on heartbeats and events (`deps.get_session_validator`), keeping authentication completely stateless across restarts; immediate server-side revocation of a second open tab on logout would require a shared session/revocation store (or Entra ID token revocation in production).
