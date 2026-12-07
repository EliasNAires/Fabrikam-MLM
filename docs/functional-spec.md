# Functional & Non-Functional Specification

This document formalizes the behavioral specification for the **Fabrikam Candidate Report Generator**, updated with Fabrikam's Batch 1 clarifications (D1–D5). It serves as the source of truth for data modeling ([`erd.md`](erd.md)), API contracts, CV extraction/rendering ([`cv-to-reports.md`](cv-to-reports.md)), template versioning ([`template_management.md`](template_management.md)), and UI implementation.

---

## 1. Functional Requirements (FRs)

### 1.1 Authentication & Roles
* **FR-1 (Role-Separated Access):** The system shall authenticate users and enforce two roles: **Consultant** and **Manager**.
* **FR-2 (Shared Workspace Visibility):** All authenticated Consultants and Managers shall be able to view all Positions, their Candidates, and live Report statuses. Flagged and failed uploads are the exception: they are shown only to the uploader (see FR-6 and FR-15).

### 1.2 Position Management
* **FR-3 (Create Position):** Consultants and Managers shall be able to create a Position with a `job_title` and `hiring_company` (injected into report cover pages and confidentiality notices).
* **FR-4 (Delete Position):** Only Managers shall be able to delete a Position (behind a type-to-confirm dialog matching the position name), cascading to its Candidates, stored CV PDFs, extracted data, and generated `.docx` reports.

### 1.3 Candidate & CV Ingestion
* **FR-5 (Batch PDF Upload):** Consultants and Managers shall be able to upload one or multiple PDF files to a Position in a single batch.
* **FR-6 (Pre-Extraction Classification Gate):** Before full extraction, the system shall validate whether each uploaded PDF is a valid **English CV**. Non-CV files (e.g., cover letters) and non-English documents shall be marked `Flagged` without creating a Candidate record or generating a report. Flagged files are not saved: they appear in a post-batch summary for the uploader, with a `Process anyway` override (for false positives) that resends the file from the browser and skips the check.
* **FR-7 (Position-Scoped Candidates):** Each valid uploaded CV shall create a new Candidate scoped strictly to that Position (`Position 1 → N Candidates`). The Candidate and its Report are created together, only once the report is generated successfully.
* **FR-8 (Deterministic Duplicate Warning):** After extraction, the system shall deterministically check for matching candidate names (case- and whitespace-normalized) within the same Position and attach a non-blocking `Possible duplicate` badge (with a tooltip and candidate detail sheet section listing the matching candidate(s)) without auto-merging. Matches (`duplicate_of[]`) are computed on demand, not stored.
* **FR-9 (Update Candidate CV):** Consultants and Managers shall be able to upload a newer PDF CV directly onto an existing Candidate row, validating it through the English-CV gate first (keeping the prior CV and report untouched if rejected) before replacing the prior CV as the sole source of truth and triggering a clean re-extraction and report regeneration.
* **FR-10 (Delete Candidate):** Only Managers shall be able to delete an individual Candidate (behind a confirmation dialog), removing their stored CV PDF, extracted data, and generated `.docx` report.

### 1.4 Report Generation, Status & Downloads
* **FR-11 (Dynamic Template-Driven Extraction):** The system shall extract only the fields defined by the currently active Template version—handling single values, lists, and nested structures—without requiring code changes when a new template introduces unseen fields. Any ordering or formatting instructions written in the active template (e.g., chronological order or emphasis) shall be applied only to reports generated with that template and stripped from the final output.
* **FR-12 (Design-Fidelity `.docx` Rendering):** The system shall populate the active `.docx` template while preserving Fabrikam's exact fonts, colors, wording, headers/footers, and layout, auto-filling cover metadata (`Date`, `Prepared by`, `Job Title`, `Hiring Company`). `Date` is the generation date formatted in the active template's own date format (e.g., `2 November 2026`); `Prepared by` is the email of the user who generated the report. Both are refreshed on every regeneration.
* **FR-13 (Missing-Field Handling & Indicators):** When a CV omits a requested field, the renderer shall apply the active template's per-field or per-section policy: either remove the line/section or keep the label blank and record the field in the report's `blank_fields[]` list (whose count drives the `N blank field(s)` indicator and whose labels are listed in the candidate detail sheet). Contact details are always kept (label with blank value, recorded in `blank_fields[]`), and hand-filled slots are always kept verbatim (excluded from `blank_fields[]`). Any section left with no data (and no kept fields) is removed in its entirety.
* **FR-14 (Hand-Filled Template Slots):** Any template slot meant to be completed manually by the consultant (e.g., `[Write your comments on the candidate here.]`) shall be tagged `keep_placeholder` and preserved verbatim in the generated `.docx` for editing in Microsoft Word.
* **FR-15 (Live Report Status Tracking):** The system shall surface per-report processing states live via Server-Sent Events: `Queued`, `Validating` (UI: *Checking*), `Extracting` (UI: *Reading CV*), `Generating` (UI: *Building report*), `Ready`, `Flagged` (UI: *Not a CV* / *Not in English*), and `Failed` (UI: *Couldn't read*), plus `Waiting for AI capacity` while a file waits its turn. Progress advances only on real events (ETA is shown only once per-stage timings are measured). For new uploads, in-progress, `Flagged`, and `Failed` states live in the uploader's session only and are not saved: the batch decision panel stays open until every flagged/failed file is decided (`Process anyway`, `Retry`, or `Discard`) and then collapses automatically, and a browser leave guard (`beforeunload`) warns before navigating away while session-only items remain in progress or undecided.
* **FR-16 (On-Demand Regeneration & Retry):** Consultants and Managers shall be able to regenerate any `Ready` report—individually or in bulk (`Regenerate all`)—always using the currently Active template from the stored PDF, streaming live progress through the Position stage panel and keeping the previous `.docx` intact until regeneration succeeds. Concurrent regenerations on a report already in an active state (`queued`/`validating`/`extracting`/`generating`) are rejected with `409 Conflict` on single regeneration and silently skipped in `Regenerate all`. Consultants and Managers shall also be able to retry any `Failed` upload by resending the file from the browser.
* **FR-17 (Individual & Batch Downloads):** Consultants and Managers shall be able to download any `Ready` report individually (`.docx`) or download all `Ready` reports for a Position as a single `.zip` archive via authenticated downloads (handling `401` session expiry and `404` errors in-app) with RFC 5987 UTF-8 `Content-Disposition` headers and cross-platform sanitized, case-insensitively deduplicated filenames (e.g., `Henrik_Dahl.docx`, `Henrik_Dahl_2.docx`).

### 1.5 Template Governance & Versioning
* **FR-18 (Human-Written Template Upload):** Only Managers shall be able to upload a new `.docx` template written directly by Fabrikam.
* **FR-19 (Template Parsing, Review & Confirm):** Upon upload, the system shall validate the `.docx` and parse its XML outline into an ephemeral `Draft` held in FastAPI's in-memory draft store (owner-scoped, 30-minute TTL, zero DB/Blob writes until Confirm, evicted on Cancel/Confirm/expiry, with a `beforeunload` leave guard in the UI). Parsing classifies elements into untouched boilerplate, cover metadata (including `date_format`), CV fields/sections (grouping repeated placements of the same logical CV field under one entry with all XML `targets[]`), locked fields (`contact` locked to `leave_blank`; `manual` hand-filled slots locked to `keep_placeholder`), and generator instructions (applied to that template only and stripped from rendered output). Each field is matched to the Active version's fields in two passes: deterministic normalized exact label match first (skipping AI when 100% matched or when no Active template exists yet), then AI semantic match on remaining unmatched fields vs. unclaimed Active fields, reusing only the internal `key` and missing-field policy while preserving the new template's visible label. The Review & Confirm screen displays detected fields (noting multi-place fields, e.g., `· 2 places`), manual slots, and generator instructions in separate groups, allowing the Manager to **Dismiss** falsely detected items (with **Undo** before Confirm, omitting all of their targets and leaving them as untouched boilerplate), verify/correct AI-suggested matches, and configure missing-field toggles (`Keep blank` / `Remove line`, and `Keep section` / `Remove section`) for unlocked entries. Confirm enforces owner check, locks, 1:1 `key` uniqueness, and at least one remaining field (`Confirm` stays disabled if zero fields remain). Unreadable or invalid `.docx` files fail cleanly with an inline parse error and leave the Active template unchanged. See [`template_management.md`](template_management.md) for the full ingestion and matching workflow.
* **FR-20 (Single Active Version & Rollback):** Confirming a `Draft` shall upload the `.docx` to Blob Storage (`templates/{template_id}.docx`) before committing a single atomic PostgreSQL transaction that archives the previous `Active` version and inserts the new `Active` version (cleaning up the blob if the DB commit fails). Managers shall be able to reactivate any earlier `Archived` version at any time (behind a confirmation dialog) via an atomic version-switch transaction. Templates are never deleted, and all template mutation routes (`upload`, `confirm`, `cancel`, `reactivate`) enforce Manager-only access (`403 Forbidden` for Consultants).
* **FR-21 (Non-Destructive Mid-Position Template Changes):** Activating a new template version shall apply automatically to new CV uploads and subsequent regenerations; existing reports shall remain unchanged until manually regenerated, and each report displays the template version it was generated with.

---

## 2. Non-Functional Requirements (NFRs)

* **NFR-1 (PII & Data Isolation):** Candidate CVs and generated reports shall be treated as personal data. All Azure OpenAI calls shall be made strictly from the server side with zero client-side credential exposure, Blob Storage paths exclude candidate names (`…/report.docx`), and Manager deletions shall remove both database records and binary files in Blob Storage (deleting database rows first, then the Position folder or Candidate blob prefixes).
* **NFR-2 (Rate-Limit & Quota Resilience):** Batch CV processing shall run asynchronously, processing several CVs at once while pacing AI calls to stay within the provisioned **10,000 TPM** Azure OpenAI limit (configurable), with wait-and-retry on rate-limit errors.
* **NFR-3 (Token Efficiency):** PDF ingestion shall default to text/metadata extraction and fall back to Vision (`input_image`) only for scanned/image-only PDFs; `.docx` rendering shall remain deterministic with zero LLM calls.
* **NFR-4 (Cloud Portability & IaC):** The application shall be containerized and deployed on **Microsoft Azure** (Azure Container Apps + Managed PostgreSQL + Azure Blob Storage) using Infrastructure as Code.
* **NFR-5 (Observability):** Operational logs, latency, and error telemetry shall be emitted to Azure-native observability tooling (Azure Monitor / Application Insights) rather than a custom in-app observability dashboard.

---

## 3. Permissions Matrix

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

---

## 4. Edge-Case Decision Table

| # | Condition / Input | System Action | UI State / Indicator |
| :--- | :--- | :--- | :--- |
| **1** | **Non-CV PDF uploaded** (e.g., cover letter) | Pre-extraction gate classifies `is_cv = false`; skip extraction and do **not** create a Candidate record. The file is not saved; the consultant can discard it or use `Process anyway` to resend it from the browser, skipping the check. | `Not a CV` (`Flagged`) with reason text in the uploader's decision panel |
| **2** | **Non-English PDF uploaded** | Pre-extraction gate classifies `is_english = false`; skip extraction and do **not** create a Candidate record. The file is not saved; the consultant can discard it or use `Process anyway` to resend it from the browser, skipping the check. | `Not in English` (`Flagged`) with reason text in the uploader's decision panel |
| **3** | **Hand-filled consultant slot** (e.g., `[Write your comments on the candidate here.]`) | Tagged `keep_placeholder` (locked) during template parse. Always preserved verbatim in the rendered `.docx` for the consultant to replace in Microsoft Word; exempt from missing-field removal and blank list. | `Ready` (downloadable; no comment input or badge in UI) |
| **4** | **Contact field missing from CV** | Locked to `leave_blank` regardless of template defaults. Keep the label with an empty value in the rendered `.docx` and record it in `blank_fields[]`. | `Ready` + `N blank field(s)` indicator (listed in candidate detail sheet) |
| **5** | **CV field missing — policy is `remove_line`** | Remove the entire line (label and value) from the rendered `.docx`; do not add to `blank_fields[]`. | `Ready` (no blank-field warning for this field) |
| **6** | **CV field missing — policy is `leave_blank`** | Keep the label in the rendered `.docx`, leave the value blank for manual follow-up, and record it in `blank_fields[]`. | `Ready` + `N blank field(s)` indicator (listed in candidate detail sheet) |
| **7** | **Entire section has no extracted data** | If no fields in the section are populated (and none are locked `leave_blank` / `keep_placeholder` or configured to keep), remove the section heading and body from the rendered `.docx`. | `Ready` (no blank-field warning for removed section) |
| **8** | **Scanned / image-only PDF** | Text extraction yields near-empty text; automatically fall back to Vision (`input_image`) for extraction. | Normal pipeline (`Queued` → `Processing` → `Ready`) |
| **9** | **Duplicate candidate name within same Position** | Deterministic post-extraction name match within the same Position, computed on demand (`duplicate_of[]`); keep both Candidate records explicit (no auto-merge). | `Ready` + non-blocking `Possible duplicate` badge with matching-candidate tooltip |
| **10** | **Updated CV uploaded on an existing Candidate** | Replace stored PDF as sole source of truth (no field-level merging with prior data); re-run extraction and overwrite generated `.docx` using the currently Active template. | Transitions `Ready` → `Queued` → `Processing` → `Ready` |
| **11** | **Manager activates a new Template version mid-Position** | New CV uploads and subsequent regenerations use the new Active template immediately; existing reports remain untouched and retain their original `template_id`. | Each report displays the template version it used; `Regenerate` / `Regenerate all` uses the Active template |
| **12** | **Azure OpenAI 429 / transient API or render failure** | Worker retries with exponential backoff. If retries exhaust on a new upload, nothing is created: the failure reason appears in the uploader's decision panel and `Retry` resends the file from the browser. For a regeneration, the stored PDF and previous `.docx` stay intact for manual retry. | `Couldn't read` (`Failed`) + `Retry` button |
| **13** | **Invalid or unparseable `.docx` template uploaded** | Template parser rejects the file with a structured parse-error code (`not_docx`, `unreadable`, or `no_fields`); no draft is opened and the Active template remains unchanged. | Inline template upload error banner |
| **14** | **Template draft expires (30m TTL) or Manager dismisses all fields** | Expired/evicted drafts return `404`/`410` on Confirm with zero DB/Blob mutations. Dismissed items are excluded from `TEMPLATE.schema` (left as untouched boilerplate); Confirm is blocked if zero fields remain. | Expiry prompts a fresh upload; `Confirm` stays disabled until at least one field remains (via `Undo`) |
| **15** | **User session expires mid-workflow (`401`)** | API rejects requests without mutating saved state. | Session-expired prompt linking back to Sign in |
