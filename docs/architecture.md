# System Architecture

High-level system architecture for the **Fabrikam Candidate Report Generator**. Behavioral requirements are defined in [`functional-spec.md`](functional-spec.md), the data model in [`erd.md`](erd.md), the batch processing flow in [`sequence.md`](sequence.md), the CV extraction and `.docx` rendering pipeline in [`cv-to-reports.md`](cv-to-reports.md), and template ingestion/versioning in [`template_management.md`](template_management.md).

## Component & Deployment Diagram

```mermaid
flowchart TB
    Browser["Browser (Consultant / Manager)<br/>Next.js UI + native EventSource (SSE)"]

    subgraph Azure["Microsoft Azure (Provisioned with Bicep)"]
        subgraph ACA["Azure Container Apps Environment"]
            Frontend["Frontend Container App<br/>Next.js (App Router) + Tailwind + shadcn/ui<br/>External HTTPS Ingress (Single Entry Point)"]
            Backend["Backend Container App<br/>FastAPI + Uvicorn (Fixed: 1 Replica)<br/>Internal Ingress Only<br/>asyncio.Queue · Token Pacer · Draft Store · pymupdf · python-docx"]
        end

        PG[("Azure Database for PostgreSQL<br/>Flexible Server (B1ms)<br/>SQLAlchemy 2.0 + asyncpg")]
        Blob[("Azure Blob Storage<br/>Private Container<br/>CV PDFs · Templates · Reports")]
        KV["Azure Key Vault<br/>AZURE_OPENAI_API_KEY<br/>DATABASE_URL · SESSION_SECRET"]
        Monitor["Azure Monitor /<br/>Application Insights"]
    end

    AOAI["Azure OpenAI (/responses API)<br/>Provided Deployment (10,000 TPM)<br/>store: false"]

    Browser -- "HTTPS (UI, /api/*, SSE + HttpOnly Cookie)" --> Frontend
    Frontend -- "Internal Proxy (/api/* & SSE)" --> Backend
    Backend -- "Async SQL (TLS)" --> PG
    Backend -- "Managed Identity (No Static Keys)" --> Blob
    Backend -. "Managed Identity (Secret Refs)" .-> KV
    Backend -- "HTTPS (Server-Side Only)" --> AOAI
    Backend -. "Logs & Telemetry" .-> Monitor