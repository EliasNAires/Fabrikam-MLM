# Template Management & Versioning

Architecture and workflow guide for how **Fabrikam Candidate Report Generator** ingests unseen, human-written Word (`.docx`) templates, extracts their structure into `TEMPLATE.schema`, carries Manager rules across versions, and switches active versions safely without developer involvement.

> **Source of Truth:** Aligns with [`README.md`](../README.md), [`docs/erd.md`](erd.md), and [`docs/functional-spec.md`](functional-spec.md).

---

## 1. End-to-End Template Lifecycle

Templates are never persisted to PostgreSQL or Azure Blob Storage until a Manager explicitly clicks **Confirm**. Drafts live strictly in FastAPI's in-memory draft store (single replica, 30-minute TTL).

```mermaid
sequenceDiagram
    actor M as Manager
    participant UI as Next.js Review UI
    participant API as FastAPI Backend (1 Replica)
    participant AI as Azure OpenAI
    participant Blob as Azure Blob Storage
    participant DB as PostgreSQL

    M->>UI: Upload human-written .docx
    UI->>API: POST /api/templates/upload (require_manager)
    API->>API: Validate .docx integrity & walk XML outline (python-docx)
    API->>AI: Parse outline -> TEMPLATE.schema (/responses, store: false)
    AI-->>API: Structured schema (anchors, locks, instructions, date_format)
    API->>DB: Fetch currently Active template (if any)
    API->>API: Pass 1: Deterministic exact label match
    opt Unmatched draft fields remain
        API->>AI: Pass 2: Semantic field match (/responses, store: false)
        AI-->>API: Suggested key matches or null
    end
    API->>API: Store {docx_bytes, schema, expires_at} in RAM (draft_id)
    API-->>UI: 200 OK (draft_id + fields/instructions + match_kind tags)

    Note over M,UI: Leave guard active · Zero DB/Blob writes yet

    alt Manager Cancels
        M->>UI: Click Cancel
        UI->>API: DELETE /api/templates/drafts/{draft_id}
        API->>API: Evict draft_id from RAM
    else Draft Expires (30m TTL)
        API->>API: Evict draft_id on TTL expiry (Confirm returns 404/410)
    else Manager Confirms
        M->>UI: Review, dismiss false positives, toggle rules, click Confirm
        UI->>API: POST /api/templates/drafts/{draft_id}/confirm
        API->>API: Enforce locks, unique keys, >= 1 field, owner check
        API->>Blob: Upload templates/{template_id}.docx
        API->>DB: BEGIN -> Archive current active -> Insert new active -> COMMIT
        API->>API: Evict draft_id from RAM
        API-->>UI: 201 Created (new Active Template version)
    end
```

---

## 2. How `.docx` XML Maps to `TEMPLATE.schema`

The backend uses `python-docx` as a DOM-like XML walker (no Jinja2/templating syntax required in Word). It produces a numbered outline of paragraphs (`p0`, `p1`, ...) and table cells (`t0_r0_c0`, ...), which Azure OpenAI classifies into `TEMPLATE.schema`.

### 2.1 Four Word Fill Patterns

| Pattern | Example in `.docx` | Extracted `label` | Renderer Fill Target |
| :--- | :--- | :--- | :--- |
| **Whole-line placeholder** | `p3: "Anna Lindqvist"` or `"Candidate Name"` | `Candidate Name` | Replace entire paragraph text in first run (preserving style). |
| **Label + value on one line** | `p12: "Name:\t"` or `"Prepared by: consultant@fabrikam.com"` | `Name` / `Prepared by` | Keep label prefix intact; write value after tab or colon. |
| **Inline placeholder in boilerplate** | `p5: "Confidential for [Client Name]"` | `Client` | Replace only the placeholder substring; keep surrounding text. |
| **Two-column table** | `t0_r1_c0: "Mobile"` \| `t0_r1_c1: ""` | `Mobile` | Write value into right-hand cell (`t0_r1_c1`). |

### 2.2 Element Classification Buckets

Every paragraph or table cell in an uploaded `.docx` falls into one of five buckets:

1. **Untouched Boilerplate** (logos, `"CONFIDENTIAL"`, disclaimers) — omitted from `TEMPLATE.schema`; renderer never mutates it.
2. **Cover / Header Metadata** (`Candidate Name` on cover/header, `Job Title`, `Hiring Company` including inline confidentiality notices, `Date`, `Prepared by`) — auto-filled at generation time; `date_format` (e.g., `2 November 2026` vs. `March 2025`, or `null` when no example date is present) is stored in `TEMPLATE.schema`.
3. **CV Field** (scalar fields and repeating/nested list sections) — extracted from candidate CVs and populated using XML node cloning for lists. Each logical CV field stores a non-empty `targets[]` list of `{anchor, label_anchor, fill_pattern, placeholder}` entries so repeated occurrences of the same logical field (for example, `Email` or `Current Position` appearing in both a summary block and a details table) group under a single field entry and populate every placement, while distinct labeled fields stay separate. Extra example rows in lists are recorded in `extra_example_anchors` for deletion at render time.
4. **Manual Slot (`lock: "manual"`)** — strictly reserved for hand-filled consultant commentary slots (e.g., `[Write your comments on the candidate here.]`), never personal CV fields like `Nationality` or `Marital status`. Skipped during CV extraction, locked in Review UI, kept verbatim in Word, and excluded from `REPORT.blank_fields`.
5. **Generator Instruction** (e.g., *"oldest-first chronological order"*, *"bold the main degree"*) — saved as template-scoped rules for this version only, alongside their XML paragraph indices so the renderer strips them from the final report. Today, bolding maps to a dedicated renderer effect (`is_primary`), while ordering instructions are applied by the extraction model.

### 2.3 Field Locks & Smart Defaults

| Lock Type | Review UI Control | AI Extraction | Word Rendering (if missing) | Counted in `blank_fields`? |
| :--- | :--- | :--- | :--- | :--- |
| `lock: null` (Unlocked) | Manager toggles `Keep blank` / `Remove line` (or `Keep section` / `Remove section`) | Extracted from CV | Keeps blank line or removes line/section cleanly | Only if `leave_blank` |
| `lock: "contact"` | Locked (`Always kept`) | Extracted from CV | Always kept blank in Word | Yes |
| `lock: "manual"` | Locked (`Always kept`) | Skipped | Placeholder kept verbatim for Word | No |

*Smart defaults at parse time:* Core sections (`Education`, `Professional Career` / `Experience`) default to `leave_blank` so they are never silently dropped, while multi-value optional list sections (`Languages`, `Courses`, `Core Competencies`, `Skills`) parse as lists and default to removable when empty. Managers can override any unlocked rule on Review & Confirm.

---

## 3. Cross-Version Field Matching (D13)

Each field in `TEMPLATE.schema` carries a permanent internal **`key`** (e.g., `family_status`, `mobile_phone`). When a new template is uploaded, matching reuses the Active version's `key` so Manager-configured missing-field rules carry over automatically—even when Fabrikam renames a label.

```mermaid
flowchart LR
    A[Parsed Draft Fields] --> B[Pass 1: Deterministic Exact Match<br/>normalized label vs Active template]
    B -- Matched --> C[Reuse Active key + inherit rule<br/>match_kind: same_label]
    B -- Unmatched --> D[Pass 2: AI Semantic Match<br/>unmatched draft vs unclaimed Active]
    D -- Semantic match<br/>e.g. Family status -> Marital status --> E[Reuse Active key + inherit rule<br/>match_kind: suggested]
    D -- None --> F[Generate new slug key + smart default<br/>match_kind: new]
    C --> G[Manager Review & Confirm UI]
    E --> G
    F --> G
```

* **Bootstrap (empty DB):** When no Active template exists yet, both passes are skipped and all fields receive fresh keys and smart defaults.
* **Zero-AI fast path:** If Pass 1 matches 100% of CV fields (e.g., styling-only update), Pass 2 is skipped.
* **CV-field scope & `draft_key` matching:** Both passes match CV fields only (manual slots stay locked to `keep_placeholder` and never claim CV keys), and Pass 2 matches by `draft_key` so duplicate labels across different sections remain distinct.
* **1:1 `key` uniqueness:** No two fields in the same schema may claim the same `key` (enforced in both prompt and Confirm validation).
* **Label preservation:** Matching reuses only the internal `key` and `missing_policy`; the new template's visible label and `.docx` text are never overwritten.
* **API surface:** Pass 2 uses `/responses` Structured Outputs (`"store": false`) rather than `/openai/v1/decisions`, which was verified unsupported (`400`) on the provisioned Azure deployment.

---

## 4. Ephemeral Drafts & Review Safety Net

* **In-memory draft store:** Holds `{draft_id, docx_bytes, file_name, parsed_schema, uploaded_by, expires_at}` in FastAPI RAM with a **30-minute TTL**.
* **Ownership & expiry:** Only the Manager who uploaded `draft_id` can confirm or cancel it. Confirming an expired draft returns `404`/`410` so the UI prompts a fresh upload.
* **Consistent Template Reading:** After each AI read, a structural check counts `[bracketed]` placeholder paragraphs that no field, cover slot, or instruction references, plus whether the candidate-name cover slot is missing. If anything was skipped, the backend repeats the read sequentially (up to 3 reads, keeping the 10k TPM quota safe from parallel spikes) and keeps the most complete result. Sections and cover slots are matched by meaning rather than exact heading text (e.g., *Experience* → nested career, *Qualifications* → education, `[Subject]` → candidate-name cover slot).
* **Dismiss + Undo & Multi-Place Visibility:** On the Review & Confirm screen, detected fields, manual slots, and generator instructions are displayed in separate groups. Fields that fill multiple locations in the `.docx` show a placement count (e.g., `Single value · 2 places`) so the Manager can verify repeated placements were grouped intentionally. Managers can **Dismiss** any falsely detected item (with **Undo** before Confirm); dismissed items—including all of their XML `targets`—are omitted from `TEMPLATE.schema` and remain untouched boilerplate in Word. Confirm stays disabled if zero CV fields remain.
* **Leave Guard:** While an unconfirmed draft is open, a custom in-app leave confirmation modal (with a native `beforeunload` fallback for tab close/reload) warns before navigating away.
* **Write ordering on Confirm:** Upload `.docx` to Azure Blob Storage (`templates/{template_id}.docx`) *before* committing the PostgreSQL transaction (cleaning up the blob if the DB commit fails).

---

## 5. Atomic Version Switching & Role Boundaries

* **Role enforcement:** Every template mutation route (`upload`, `confirm`, `cancel`, `reactivate`) enforces `require_manager` via FastAPI `Depends`, returning `403 Forbidden` for Consultants. Read-only template metadata (`GET /api/templates`) remains accessible via API to authenticated users, while the `/templates` UI page restricts access to Managers.
* **Single Active guarantee:** Both **Confirm** and **Reactivate** run in a single PostgreSQL transaction that demotes the current `active` row to `archived` before inserting or promoting the new `active` row, backed by a partial unique index (`WHERE status = 'active'`).
* **Immutability & D2:** Templates are never deleted (preserving `REPORT.template_id` references and instant rollback). Switching versions never mutates existing reports; new uploads and manual regenerations use the currently Active version.

---

## 6. Three-Track Verification Strategy

1. **Track 1 — Automated Tests (`MOCK_AI=true`):** Deterministic mock parser behind the AI provider boundary (also enforced in API test fixtures regardless of local `.env`) so `uv run pytest`, `uv run ruff check`, `npm test`, `npm run lint`, and `npm run build` run real `python-docx` validation and outline extraction while testing multi-anchor grouping, draft lifecycle, Dismiss, locks, atomic switching, and `403` role boundaries with zero network calls.
2. **Track 2 — Live Sanity Check (`MOCK_AI=false`):** Executed via `AI_PROFILE=personal` (mirroring the provisioned `gpt-5.1-2025-11-13` snapshot to protect the 10k TPM quota) or `AI_PROFILE=azure` against Fabrikam's template versions plus unseen repeated-field templates, verifying cover/header and field `targets[]` anchors, `Marital status` → `Family status` matching, `contact`/`manual` locks, `date_format`, multi-anchor grouping, and instruction stripping.
3. **Track 3 — Post-Deploy Calibration & Precision Benchmark:** Completed across unseen synthetic templates (**96–100%** field anchor accuracy) and both real Fabrikam templates (**174 / 175** fields read correctly; see [`pipeline-calibration.md`](pipeline-calibration.md)). Missing-field keep/remove defaults on optional fields can still vary slightly between reads, reinforcing Manager review on Review & Confirm.