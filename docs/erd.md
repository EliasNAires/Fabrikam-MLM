# Entity-Relationship Diagram (ERD)

Logical data model for the **Fabrikam Candidate Report Generator**. Behavior is defined in [`functional-spec.md`](functional-spec.md), template ingestion/versioning in [`template_management.md`](template_management.md), and the CV extraction/rendering pipeline in [`cv-to-reports.md`](cv-to-reports.md); this document only describes how that behavior is stored.

```mermaid
erDiagram
  POSITION ||--o{ CANDIDATE : "has"
  CANDIDATE ||--|| REPORT : "has one"
  TEMPLATE ||--o{ REPORT : "was used for"
  USER ||--o{ POSITION : "created"
  USER ||--o{ REPORT : "generated"
  USER ||--o{ TEMPLATE : "uploaded"
  USER {
    uuid id PK
    string email
    string name
    string role "consultant or manager"
    string password_hash
    timestamp created_at
  }
  POSITION {
    uuid id PK
    uuid created_by FK "returns created_by_name"
    string job_title
    string hiring_company
    timestamp created_at
  }
  CANDIDATE {
    uuid id PK
    uuid position_id FK
    string full_name "always extracted"
    string cv_file_path "blob"
    timestamp cv_uploaded_at
  }
  REPORT {
    uuid id PK
    uuid candidate_id FK "unique"
    uuid template_id FK
    uuid generated_by FK "prints user email as Prepared by"
    string status "ready queued validating extracting generating failed"
    json extracted_data "what the AI read from the CV"
    json blank_fields "labels left blank (count = length)"
    string docx_file_path "blob"
    timestamp generated_at
  }
  TEMPLATE {
    uuid id PK
    uuid uploaded_by FK "returns uploaded_by_name and created_by_email"
    uuid derived_from_id FK "nullable self-FK when saved from Edit rules"
    int version_number
    string status "active or archived"
    string file_name "original .docx filename"
    json schema "date_format_detected, date_format, cover_metadata, fields, instructions"
    string docx_file_path "blob (shared across rule-edit revisions)"
    timestamp created_at
  }
```

## What Is Saved (and What Is Not)

* **Only successful work is saved.** A Candidate and its Report are created together once the first report is generated. Flagged and failed uploads live only in the uploader's browser session. Unconfirmed template drafts live strictly in FastAPI's in-memory draft store (owner-scoped, 30-minute TTL) and are never written to PostgreSQL or Blob Storage until the Manager clicks Confirm (which uploads `templates/{template_id}.docx` to Blob Storage before committing the PostgreSQL transaction, cleaning up the blob if the DB commit fails).
* **Saved `REPORT.status` covers regenerations and CV replacements only.** An existing report shows `queued` → `validating` (CV replacement only) → `extracting` → `generating` → `ready`, or `failed` with a Retry action. Transitions into `queued` use an atomic conditional `UPDATE` (`status NOT IN ('queued', 'validating', 'extracting', 'generating')`) so concurrent regenerations cannot race. New `.docx` (and replacement PDF) blobs are written to unique PII-free paths (`…/report.docx`) and the previous `.docx` and data stay intact until DB commit succeeds (post-commit errors never delete committed blobs). Failure metadata (error type and stage timings, never PII) goes to application logs / Application Insights, not the database.
* **Computed on demand, never stored:** `Possible duplicate` matches (`duplicate_of[]`, matching candidates' name, optional headline, and `prepared_by_email` for the same `full_name` within the Position), nullable `headline` (`"Current role · Company"` projected from `REPORT.extracted_data`), `field_count` per Template version (count of non-dismissed entries in `TEMPLATE.schema.fields`), and `report_count` per Template version.

## Key Modeling Choices

* **Candidate and Report are separate tables** (always 1:1) to mirror Fabrikam's own vocabulary.
* **`TEMPLATE.schema` is JSON**, not a normalized table of fields: templates contain nested structures (e.g., Professional Career → companies → positions) and the schema is always read as a whole. Its top-level keys are:
  * `date_format_detected` and `date_format`: the date pattern detected in the template (`null` if none) and the Manager's effective cover date format (`null` uses `date_format_detected`, or falls back to `D MMMM YYYY` if none was detected).
  * `cover_metadata`: auto-filled cover/header anchors (`Candidate Name`, `Job Title`, `Hiring Company`, `Date`, `Prepared by`).
  * `fields[]`: logical CV fields, each carrying a permanent internal `key` (unique 1:1 per schema and reused across versions so missing-field rules carry over while preserving the new template's visible label, D13), XML placement `targets[]` (`{anchor, label_anchor, fill_pattern, placeholder}` plus `extra_example_anchors` for example rows to delete), `section`, `missing_policy`, optional `lock` (`contact` | `manual` | `null`), and `dismissed` (`true` for Manager-dismissed false positives so Edit rules can restore them later with zero AI calls; dismissed fields are skipped during extraction, rendering, and cross-version matching).
  * `instructions[]`: typed, scoped generator instructions (`{id, type: "formatting" | "ordering" | "content_guidance", scope: {section_key, field_key, label}, text, anchors, dismissed}`) applied during extraction/rendering and stripped from rendered output when active, or ignored and left untouched when `dismissed: true`. Untouched boilerplate is omitted. See [`template_management.md`](template_management.md).
* **`TEMPLATE.derived_from_id`** (nullable FK → `TEMPLATE.id`) links rule-edit revisions back to the version they were edited from (`derived_from_version` in API responses).
* **`POSITION.created_by` and `TEMPLATE.uploaded_by`** record who created a Position or confirmed/edited a Template version (`created_by_name`, `uploaded_by_name`, and `created_by_email` are returned in API responses via `USER` joins).
* **`REPORT.generated_by`** records the user who ran the latest generation or regeneration so `Prepared by` always prints that consultant's email (`prepared_by_email` and `template_version` are returned in API responses via `USER` and `TEMPLATE` joins).
* **`REPORT.extracted_data`** stores the structured JSON extracted for that report (`{full_name, current_role, current_company, fields: {...}}`) so extracted values and the `headline` projection remain inspectable without re-parsing the `.docx`. It lives on Report because what gets extracted depends on the template used.
* **`CANDIDATE.full_name`** is always extracted, whatever the template asks for: it drives the duplicate check, the candidate list, and file names in the batch `.zip`.
* **`REPORT.blank_fields`** stores the list of field labels left blank during rendering because it describes the exact file produced; its length drives the `N blank field(s)` indicator and its entries are listed in the candidate detail sheet.

## Rules Not Visible in the Diagram

* Only one `TEMPLATE` can be `active` at a time (enforced by the database with a partial unique index `WHERE status = 'active'`). Confirm, Edit rules (`POST /api/templates/{id}/revisions`), and Reactivate switch the active version inside a single PostgreSQL transaction (demoting the current `active` row to `archived` before inserting or promoting the new `active` row).
* `TEMPLATE.version_number` is unique.
* Templates are never deleted (needed for rollback and referenced by reports). Several versions may safely share one `docx_file_path` when saved from Edit rules.

## Deletion

* Deleting a Position deletes its Candidates and Reports (`ON DELETE CASCADE`); the app then deletes the Position's Blob Storage folder (`positions/{position_id}/`). Deleting an individual Candidate deletes its DB rows and wipes both candidate blob prefixes (`positions/{position_id}/cvs/{candidate_id}/` and `positions/{position_id}/reports/{candidate_id}/`).
* Blob layout (PII-free): `positions/{position_id}/cvs/{candidate_id}/{uuid}.pdf`, `positions/{position_id}/reports/{candidate_id}/{uuid}/report.docx`, `templates/{template_id}.docx`.
