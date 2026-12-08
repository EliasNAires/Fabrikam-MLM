# System Architecture

High-level system architecture for the **Fabrikam Candidate Report Generator**. Behavioral requirements are defined in [`functional-spec.md`](functional-spec.md), the data model in [`erd.md`](erd.md), the batch processing flow in [`sequence.md`](sequence.md), the CV extraction and `.docx` rendering pipeline in [`cv-to-reports.md`](cv-to-reports.md), template ingestion/versioning in [`template_management.md`](template_management.md), and Azure infrastructure, identity boundaries, observability, and CI/CD in [`deployment-and-release.md`](deployment-and-release.md).

## Component & Deployment Diagram

```mermaid
flowchart TB
    Browser["Browser (Consultant / Manager)<br/>Next.js UI + native EventSource (SSE)"]

    subgraph Azure["Microsoft Azure (Single Resource Group · infra/main.bicep)"]
        ACR["Azure Container Registry (Basic)<br/>adminUserEnabled: false · Immutable :&lt;git-sha&gt; Images"]

        subgraph ACA["Azure Container Apps Environment (Consumption)"]
            Frontend["Frontend Container App<br/>Next.js Standalone + Tailwind + shadcn/ui (Fixed: 1 Replica)<br/>External HTTPS Ingress (Single Entry Point)"]
            Backend["Backend Container App<br/>FastAPI + Uvicorn (Fixed: 1 Replica)<br/>Internal Ingress Only<br/>asyncio.Queue · Token Pacer · Draft Store · pymupdf · python-docx"]
        end

        PG[("Azure Database for PostgreSQL<br/>Flexible Server (Standard_B1ms)<br/>SQLAlchemy 2.0 + asyncpg")]
        Blob[("Azure Blob Storage<br/>Private Container (fabrikam-files)<br/>CV PDFs · Templates · Reports")]
        KV["Azure Key Vault (RBAC)<br/>AZURE_OPENAI_API_KEY · DATABASE_URL · SESSION_SECRET<br/>SEED_CONSULTANT_PASSWORD · SEED_MANAGER_PASSWORD"]
        Monitor["Log Analytics Workspace +<br/>Application Insights"]
    end

    AOAI["Azure OpenAI (/responses API)<br/>Provided Deployment (10,000 TPM)<br/>store: false"]

    Browser -- "HTTPS (UI, /api/*, SSE + HttpOnly; Secure Cookie)" --> Frontend
    Frontend -- "Internal Proxy (/api/* & SSE)" --> Backend
    Frontend -. "Frontend UAMI (AcrPull)" .-> ACR
    Backend -. "Backend UAMI (AcrPull)" .-> ACR
    Backend -- "Async SQL (TLS ssl=require)" --> PG
    Backend -- "Backend UAMI (No Static Keys)" --> Blob
    Backend -. "Backend UAMI (Secret Refs)" .-> KV
    Backend -- "HTTPS (Server-Side Only)" --> AOAI
    Frontend -. "stdout/stderr" .-> Monitor
    Backend -. "Structured JSON + OTel Traces" .-> Monitor
```