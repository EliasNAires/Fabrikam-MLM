# Fabrikam Candidate Report Generator

Internal web application for **Fabrikam Executive Search** that turns batches of candidate CVs (PDF) into formatted Word (`.docx`) candidate reports using Fabrikam's own Word templates—while allowing managers to update and version templates without developer involvement.

> **Project Status (Day 1 — Discovery & Specification):** Initial stakeholder clarification questions have been sent to Fabrikam's Head of Research. Detailed specifications, data modeling, stack finalization, and implementation begin on Day 2.

---

## Problem & Workflow Overview

Fabrikam consultants fill senior executive roles (**Positions**) for hiring companies. For each open position, a consultant prepares a shortlist of candidates and presents a formatted Word report for every candidate together to the hiring client.

Today, consultants copy data from PDF CVs into Fabrikam's Word template by hand—a slow, inconsistent, and error-prone process.

**Target workflow:**
1. A **Consultant** creates a **Position** (job title and hiring company) and uploads a batch of candidate CVs (PDF).
2. The system extracts the fields requested by the currently active Word template, populates the template while preserving Fabrikam's exact styling and layout, and tracks each report's status live.
3. The consultant downloads the generated `.docx` reports (individually or as a batch), adds final comments or follow-up details directly in Word, and sends the shortlist to the hiring company.
4. A **Manager** can upload a new human-written `.docx` template, review and confirm it before activation, switch back to any earlier version, and delete positions or candidate data.

---

## Decision Log (Preliminary)

### Open Clarifications Sent to Fabrikam (Batch 1 — Awaiting Reply)

| ID | Question / Ambiguity | Status | Default Adopted (Until Confirmed) | Implementation Consequence |
| :--- | :--- | :--- | :--- | :--- |
| **D1** | **Missing CV fields (remove line vs. leave blank):** Is there a fixed firm-wide rule, or does it vary per position? | Sent to Client | Managers set a default per template field on confirmation; consultants can adjust it per position. | Store per-field policy (`remove_line` / `leave_blank`) on the template schema with optional position-level overrides. |
| **D2** | **Mid-position template updates:** Should existing reports stay as-is when a new template activates, and which version applies to new uploads? | Sent to Client | Keep existing reports as-is with an "outdated template" indicator for on-demand regeneration; new uploads use the active template. | Track `template_version_id` per report; compare against active template in UI rather than auto-regenerating in bulk. |
| **D3** | **Ordering & emphasis defaults:** Current template drops the previous template's instructions for oldest-first order and bolding the main degree. | Sent to Client | Default to oldest-first chronological order for Education, Courses, and Career, and bold the highest degree when not otherwise specified. | Apply deterministic sorting and emphasis defaults during extraction/rendering unless overridden by template instructions. |
| **D4** | **Non-CV files in a batch (e.g., cover letters):** Skip without creating a candidate? | Sent to Client | Flag clearly as `Not a CV` and skip without creating a candidate. | Classify document before extraction and surface explicit per-file status instead of silently discarding. |
| **D5** | **Cover details, Comments line & visibility:** Auto-fill `Date` and `Prepared by`? Leave Comments untouched? Can all consultants see all positions? | Sent to Client | Auto-fill `Date` and `Prepared by` from generation date and signed-in user; leave `[Write your comments...]` untouched; allow all consultants to view all positions. | Inject report metadata at render time; protect instruction placeholders from missing-field removal; share position read access across roles while restricting template and delete actions to Managers. |

### Self-Adopted Requirement Decisions

| ID | Ambiguity / Edge Case | Adopted Decision | Implementation Consequence |
| :--- | :--- | :--- | :--- |
| **D6** | **Updating an existing candidate's CV** (e.g., newer CV with changed role, phone, or family status) | Treat the newly uploaded CV as the sole source of truth (full replacement, no field-level merging with prior data). Keep candidate creation explicit per the brief, with an optional non-blocking duplicate-name warning. | Re-extract cleanly from the latest uploaded PDF on candidate update so stale personal details never leak into regenerated reports. |
| **D7** | **Processing status granularity & incomplete reports** | Expose explicit per-report statuses (`Queued`, `Extracting`, `Generating`, `Ready`, `Not a CV`, `Failed`) and display a count/indicator whenever a ready report contains blank fields left for manual completion. | Track structured job states and record the count of `leave_blank` fields during generation so consultants immediately spot which Word files need follow-up. |
| **D8** | **Batch report downloads** | Support both individual `.docx` downloads and a single "Download All (.zip)" action per position. | Provide an authenticated endpoint to stream a ZIP archive of all `Ready` reports for a position. |

---

## Architecture & Design

*In progress — full system architecture, stack rationale, data model (ERD), RBAC matrix, and CV-to-`.docx` pipeline will be added on Day 2.*

- **Target Cloud Platform:** Microsoft Azure (Azure Container Apps + Infrastructure as Code), with strict server-side isolation of the Azure OpenAI endpoint and credentials.
- **API Quota Strategy:** Development and evaluation testing isolated from the provisioned Azure OpenAI deployment (10,000 TPM limit), maintaining contract parity with the `/responses` API.

### Core State Lifecycles (Preliminary)

#### Report Generation Lifecycle

```mermaid
stateDiagram-v2
    [*] --> Queued: CV uploaded
    Queued --> Extracting: Worker starts
    Extracting --> NotACV: Non-CV detected
    Extracting --> Generating: Data extracted
    Extracting --> Failed: Parse or AI error
    Generating --> Ready: .docx created
    Generating --> Failed: Render error
    Ready --> Queued: Updated CV or Regenerate
    Failed --> Queued: Retry

    state "Not a CV" as NotACV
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

## Deployment & Release Process

*To be documented once infrastructure and CI/CD scaffolding are provisioned.*

## Local Setup

*To be documented alongside application scaffolding.*

## Trade-offs & Known Limitations

*To be documented alongside implementation.*