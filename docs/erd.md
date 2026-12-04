# Entity-Relationship Diagram (ERD)

Logical data model for the **Fabrikam Candidate Report Generator**. Behavior is defined in [`functional-spec.md`](functional-spec.md); this document only describes how that behavior is stored.

```mermaid
erDiagram
  POSITION ||--o{ CANDIDATE : "has"
  CANDIDATE ||--|| REPORT : "has one"
  TEMPLATE ||--o{ REPORT : "was used for"
  USER ||--o{ CANDIDATE : "uploaded current CV"
  USER {
    uuid id PK
    string email
    string name
    string role "consultant or manager"
  }
  POSITION {
    uuid id PK
    string job_title
    string hiring_company
    json field_overrides "field key to rule"
    timestamp created_at
  }
  CANDIDATE {
    uuid id PK
    uuid position_id FK
    uuid cv_uploaded_by FK "prints as Prepared by"
    string full_name "always extracted"
    json comments "field key to text"
    string cv_file_path "blob"
    timestamp cv_uploaded_at
  }
  REPORT {
    uuid id PK
    uuid candidate_id FK "unique"
    uuid template_id FK
    string status "ready queued extracting generating failed"
    json extracted_data "what the AI read from the CV"
    int blank_field_count
    string docx_file_path "blob"
    timestamp generated_at
  }
  TEMPLATE {
    uuid id PK
    int version_number
    string status "active or archived"
    json schema "fields, shapes, default rules"
    string docx_file_path "blob"
    timestamp created_at
  }
```

## What Is Saved (and What Is Not)

* **Only successful work is saved.** A Candidate and its Report are created together once the first report is generated. Flagged and failed uploads, and template drafts under review, live only in the user's session.
* **Saved `REPORT.status` covers regenerations only.** An existing report shows `queued` → `extracting` → `generating` → `ready`, or `failed` with a Retry action. The previous `.docx` and data stay in place until a regeneration succeeds. Failure reasons go to Application Insights, not the database.
* **Computed on demand, never stored:** `Outdated Template` (report's `template_id` ≠ active template), `Duplicate Warning` (same `full_name` within the Position), and `Comment needed` (a `comment_slot` in the report's template with no text in `CANDIDATE.comments`).

## Key Modeling Choices

* **Candidate and Report are separate tables** (always 1:1) to mirror Fabrikam's own vocabulary.
* **`TEMPLATE.schema` is JSON**, not a table of fields: templates contain lists and lists inside lists (e.g., Professional Career → companies → positions), and the schema is always read as a whole. Each field has a permanent `key`, reused across versions when fields match (D13); `field_overrides` and `comments` point to these keys.
* **`REPORT.extracted_data`** lets comment edits re-render the `.docx` with zero LLM calls. It lives on Report because what gets extracted depends on the template used.
* **`CANDIDATE.comments`** lives on Candidate so consultant comments survive report regeneration and CV updates.
* **`CANDIDATE.full_name`** is always extracted, whatever the template asks for: it drives the duplicate check, the candidate list, and file names in the batch `.zip`.
* **`blank_field_count`** is counted while rendering and stored, because it describes the file actually produced.

## Rules Not Visible in the Diagram

* Only one `TEMPLATE` can be `active` at a time (enforced by the database with a partial unique index).
* `TEMPLATE.version_number` is unique.
* Templates are never deleted (needed for rollback and referenced by reports).

## Deletion

* Deleting a Position deletes its Candidates and Reports (`ON DELETE CASCADE`); the app then deletes the Position's Blob Storage folder.
* Blob layout: `positions/{position_id}/cvs/…`, `positions/{position_id}/reports/…`, `templates/{template_id}.docx`.
