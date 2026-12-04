# Fabrikam Candidate Report Generator

Internal web application for **Fabrikam Executive Search** that converts batches of candidate CVs (PDF) into formatted Word (`.docx`) candidate reports using Fabrikam's own Word templates—while allowing Managers to upload, review, and version templates without developer involvement.

> **Project Status (Day 2 — Functional Analysis & Architecture):** Stakeholder clarification questions (Batch 1) have been sent to Fabrikam's Head of Research. Core domain decisions, workflow diagrams, and state lifecycles are logged below; ERD, Permissions Matrix, stack finalization, and implementation are in progress.

---

## 1. Overview (What This System Does)

Fabrikam Executive Search fills senior roles (**Positions**) for hiring companies. For each open position, a consultant prepares a shortlist of candidates and presents a formatted Word report for every candidate together to the hiring client.

Today, consultants copy candidate data from PDF CVs into Fabrikam's Word template by hand—a slow, inconsistent, and error-prone process.

**Target workflow:**
1. A **Consultant** creates a **Position** (job title and hiring company) and uploads a batch of candidate CVs (PDF).
2. The system extracts the fields requested by the active Word template, populates the template while preserving Fabrikam's exact styling and layout, and tracks each report's status live.
3. The consultant downloads the generated `.docx` reports (individually or as a batch ZIP), adds final comments or follow-up details directly in Word, and sends the shortlist to the hiring company.
4. A **Manager** can upload a new human-written `.docx` template, review and confirm it before activation, switch back to any earlier version, and delete positions or candidate data.

---

## 2. Architecture & Design

### How the Components Fit Together

*To be completed with the System Architecture Diagram, Sequence Diagram, ERD, Permissions Matrix, and Edge-Case Decision Table.*

### Key Technical Decisions & Rationale

* **Dual Storage (Relational DB + Blob Storage):** Structured state, metadata, template schemas, and extracted data are stored in PostgreSQL, while binary artifacts (uploaded CV PDFs, template `.docx` files, and generated report `.docx` files) are stored in Azure Blob Storage. Persisting original CVs enables on-demand report regeneration when a new template adds fields; persisting generated reports enables instant individual and batch ZIP downloads.
* **Text-First PDF Extraction (with Vision Fallback):** Extract raw text and PDF metadata first rather than defaulting to base64 page images, keeping token consumption low and latency fast under the 10,000 TPM Azure OpenAI limit. Vision (`input_image`) is reserved strictly as a fallback when a PDF is scanned/image-only and yields near-empty text.
* **Azure OpenAI Decisions API (Classification & Routing Gates):** Leverage Microsoft Foundry's recently released **Decisions API** (GA) as a faster, lower-cost, type-enforced alternative for lightweight classification gates (`is_cv`, `is_english`) before invoking full structured extraction on `/responses` (pending endpoint verification on the provisioned deployment).
* **Target Cloud Platform:** Microsoft Azure (**Azure Container Apps** + Infrastructure as Code), with strict server-side isolation of the Azure OpenAI endpoint and credentials.

---

### Core Workflows

#### 4.1 Preparing the Reports of a Position

```mermaid
flowchart TD
    A[Consultant creates Position<br/>Job Title + Hiring Company] --> B[Upload batch of PDF CVs]
    B --> C[Queue jobs & extract PDF text/metadata<br/>Vision fallback if scanned]
    C --> D{Valid CV &<br/>in English?}
    D -- No --> E[Flag as 'Not a CV' or 'Non-English'<br/>Skip candidate creation]
    D -- Yes --> F[Create Position-scoped Candidate<br/>& extract fields per Active Template]
    F --> G{Deterministic name match<br/>within same Position?}
    G -- Yes --> H[Attach non-blocking<br/>Duplicate Warning badge]
    G -- No --> I[Render .docx report]
    H --> I
    I --> J[Apply missing-field rules,<br/>auto-fill Cover metadata & count blanks]
    J --> K[Status: Ready<br/>Show blank-field count if any]
    K --> L[Download individual .docx<br/>or Batch .zip]
    L --> M[Consultant adds Comments / blanks<br/>in Microsoft Word]
    K -. Update CV / Regenerate .-> C
```

#### 4.2 Changing the Template

```mermaid
flowchart TD
    A[Manager uploads human-written .docx<br/>as Fabrikam writes it] --> B[System parses template<br/>& detects fields/structure]
    B --> C[Review & Confirm Screen<br/>Manager inspects detected fields]
    C --> D[Manager configures missing-field toggles<br/>Keep blank vs. Remove line]
    D --> E{Manager decision}
    E -- Cancel --> F[Discard Draft<br/>No change to active template]
    E -- Confirm --> G[Save as new Active version<br/>Archive previous Active version]
    G --> H[New uploads use Active template]
    G --> I[Existing reports stay as-is with<br/>'Outdated Template' flag for manual regen]
    G -. Rollback anytime .-> J[Manager reactivates any<br/>earlier Archived version]
```

---

### Core State Lifecycles

#### Report Generation Lifecycle

```mermaid
stateDiagram-v2
    [*] --> Queued: CV uploaded
    Queued --> Processing: Worker starts

    state Processing {
        direction LR
        [*] --> Validating: Check CV & language
        Validating --> Extracting: Valid English CV
        Extracting --> Generating: Fields extracted
        Generating --> [*]
    }

    Validating --> Flagged: Not a CV / Non-English
    Processing --> Ready: .docx saved
    Processing --> Failed: Parse, AI, or render error

    Ready --> Queued: Updated CV / Regenerate
    Failed --> Queued: Retry
    Flagged --> [*]
```

#### Template Version Lifecycle

```mermaid
stateDiagram-v2
    [*] --> Draft: Manager uploads .docx
    Draft --> Cancelled: Manager cancels
    Draft --> Active: Manager confirms
    Active --> Archived: Another version activated
    Archived --> Active: Manager reactivates
    Cancelled --> [*]
```

---

## 3. Decision Log

### Open Clarifications Sent to Fabrikam (Batch 1 — Awaiting Reply)

| ID | Question / Ambiguity | Status | Default Adopted (Until Confirmed) | Implementation Consequence |
| :--- | :--- | :--- | :--- | :--- |
| **D1** | **Missing CV fields (remove line vs. leave blank):** Is there a fixed firm-wide rule, or does it vary per position? | Sent to Client | Managers set a default per template field on confirmation; consultants can override per position. | Store per-field policy (`remove_line` / `leave_blank`) on the template schema with optional position-level overrides. |
| **D2** | **Mid-position template updates:** Should existing reports stay as-is when a new template activates, and which version applies to new uploads? | Sent to Client | Keep existing reports as-is with an "outdated template" indicator for on-demand regeneration; new uploads use the active template. | Track `template_version_id` per report; compare against active template in UI rather than auto-regenerating in bulk. |
| **D3** | **Ordering & emphasis defaults:** Current template drops the previous template's instructions for oldest-first order and bolding the main degree. | Sent to Client | Default to oldest-first chronological order for Education, Courses, and Career, and bold the highest degree when not otherwise specified. | Apply deterministic sorting and emphasis defaults during extraction/rendering unless overridden by template instructions. |
| **D4** | **Non-CV files in a batch (e.g., cover letters):** Skip without creating a candidate? | Sent to Client | Flag clearly as `Not a CV` and skip without creating a candidate. | Classify document before extraction and surface explicit per-file status instead of silently discarding. |
| **D5** | **Cover details, Comments line & visibility:** Auto-fill `Date` and `Prepared by`? Leave Comments untouched? Can all consultants see all positions? | Sent to Client | Auto-fill `Date` and `Prepared by` from generation date and signed-in user; leave `[Write your comments...]` untouched; allow all consultants to view all positions. | Inject report metadata at render time; tag consultant-only instruction placeholders as protected (`keep_placeholder`) in the template schema during parsing/review so unseen templates preserve them verbatim and never treat them as missing CV fields; share position read access across roles while restricting template and delete actions to Managers. |

### Self-Adopted Requirement Decisions

| ID      | Ambiguity / Edge Case                                                                               | Adopted Decision                                                                                                                                                                                                                                                                                                | Implementation Consequence                                                                                                                                                                            |
| :------ | :-------------------------------------------------------------------------------------------------- | :-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **D6**  | **Updating an existing candidate's CV** (e.g., newer CV with changed role, phone, or family status) | Treat the newly uploaded CV as the sole source of truth (full replacement, no field-level merging with prior data).                                                                                                                                                                                             | Re-extract cleanly from the latest uploaded PDF on candidate update so stale personal details never leak into regenerated reports.                                                                    |
| **D7**  | **Processing status granularity & incomplete reports**                                              | Expose explicit per-report statuses (`Queued`, `Validating`, `Extracting`, `Generating`, `Ready`, `Flagged (Not a CV / Non-English)`, `Failed`) and display a count/indicator whenever a ready report contains blank fields left for manual completion.                                                        | Track structured job states and record the count of `leave_blank` fields during generation so consultants immediately spot which Word files need follow-up.                                           |
| **D8**  | **Batch report downloads**                                                                          | Support both individual `.docx` downloads and a single "Download All (.zip)" action per position.                                                                                                                                                                                                               | Provide an authenticated endpoint to stream a ZIP archive of all `Ready` reports for a position.                                                                                                      |
| **D9**  | **Candidate scoping (per-position vs. global pool)**                                                | Scope candidates strictly to a single Position (`Position 1 → N Candidates`).                                                                                                                                                                                                                                   | Prevents consultants from causing side effects on positions they aren't working on, keeps deletion boundaries clean, and matches the brief's rule that each uploaded CV creates a new candidate.      |
| **D10** | **Duplicate-candidate detection**                                                                   | Detect potential duplicates using deterministic/mechanical rules (e.g., matching name/surname within the same position post-extraction) rather than AI matching, and surface a non-blocking warning so the consultant decides.                                                                                  | Avoids unnecessary LLM token cost and false auto-merges; keeps candidate creation explicit while giving consultants a clear warning badge.                                                            |
| **D11** | **Manager missing-field configuration UX**                                                          | Place the default missing-field configuration inside the Template **Review & Confirm** phase as per-field toggles (`Keep blank if missing` vs. `Remove line if missing`), pre-filled with smart defaults. Consultants can override the missing-field configuration per position from the **Positions** section. | Gives Managers a single, developer-free place to govern firm-wide field importance whenever a new template is introduced, while letting consultants tailor field rules directly within each position. |
| **D12** | **Non-English CVs**                                                                                 | Actively detect and flag non-English documents rather than silently attempting extraction.                                                                                                                                                                                                                      | Run a language check alongside the CV-classification gate and surface an explicit flagged status so consultants can handle exceptions manually.                                                       |

---

## 4. Deployment & Release Process

*To be documented once infrastructure and CI/CD scaffolding are provisioned.*

* **Hosting & Infrastructure:** *TBD (Target: Azure Container Apps + Managed PostgreSQL + Azure Blob Storage)*
* **Authentication & Role Separation:** *TBD*
* **Secrets Management:** *TBD (Server-side only; no client-side exposure)*
* **Cost Considerations:** *TBD*
* **How a Change Is Released:** *TBD*

---

## 5. Local Setup

*To be documented alongside application scaffolding.*

---

## 6. Trade-offs & Known Limitations

*To be documented alongside implementation.*