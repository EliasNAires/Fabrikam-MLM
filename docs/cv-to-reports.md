# CV Extraction & Report Rendering Pipeline

Architecture and workflow guide for how **Fabrikam Candidate Report Generator** ingests PDF CVs, validates and extracts candidate data dynamically against `TEMPLATE.schema` within the 10,000 TPM Azure OpenAI limit, renders formatted `.docx` reports via XML node cloning, streams live status over SSE, and serves authenticated downloads.

> **Source of Truth:** Aligns with [`README.md`](../README.md), [`docs/erd.md`](erd.md), [`docs/sequence.md`](sequence.md), and [`docs/template_management.md`](template_management.md).

---

## 1. End-to-End Processing Pipeline

Each uploaded PDF runs as an isolated background job in FastAPI's single-instance `asyncio.Queue` worker pool. CPU-bound PDF (`pymupdf`) and Word (`python-docx`) work runs inside `asyncio.to_thread` so the event loop and SSE stream remain responsive.

```mermaid
flowchart TD
    A[Upload PDF Batch<br/>with client_id per file] --> B{Pre-AI File Checks<br/>%PDF-, <=10MB, <=25 files,<br/>readable & unencrypted}
    B -- Invalid --> F1[SSE: Failed - Couldn't read<br/>Nothing saved]
    B -- Valid --> C[Snapshot Active template_id<br/>& Enqueue Job]
    C --> D[pymupdf Text Extraction<br/>asyncio.to_thread]
    D --> E{Extracted text<br/>>= 100 chars?}
    E -- Yes --> G1[Text-First Payload<br/>Low tokens]
    E -- No --> G2[Vision Fallback<br/>150 DPI, max 5 pages PNG]
    G1 --> H{skip_validation?}
    G2 --> H
    H -- No --> I[AI Call 1: Classify<br/>is_cv & is_english<br/>/responses, store: false]
    H -- Yes --> K
    I -- False --> F2[SSE: Flagged - Not a CV / Not in English<br/>Nothing saved, session-only]
    I -- True --> K[AI Call 2: Dynamic Extract<br/>Schema from TEMPLATE.schema<br/>+ full_name, current_role, current_company]
    K --> L[Deterministic .docx Renderer<br/>python-docx XML cloning,<br/>missing-field rules & locks]
    L --> M[Upload PDF + .docx to Blob<br/>Commit Candidate + Report to DB]
    M --> N[SSE: Ready<br/>Broadcast to Position viewers]
```

---

## 2. Step-by-Step Stages

### 2.1 PDF Ingestion, Text-First Extraction & Validation Gate
* **Pre-AI File Checks (Zero Tokens):** Reject oversized upload requests before buffering via `Content-Length` (`413`, 10 MB single / 25 × 10 MB batch plus framing overhead) and bounded file reads; then reject non-PDFs (magic bytes `%PDF-`), files over **10 MB**, batches over **25 files**, corrupt files, password-protected PDFs, and 0-page PDFs before queuing. Failures isolate strictly to the invalid file.
* **Text-First with Vision Fallback:** `pymupdf` extracts raw text first. If stripped text is `< 100` characters (scanned/image-only PDF), `pymupdf` renders pages to PNG at **150 DPI**, capped at **5 pages** (logging a non-PII warning if truncated).
* **Two-Call Validation Gate (`is_cv`, `is_english`):** Sends only the first ~2,000 characters (or **Page 1** only for scanned PDFs) to `/responses` (`"store": false`, `max_output_tokens=150` or `500` on reasoning models). The language prompt evaluates only main prose and section headings—ignoring foreign names, street addresses, cities, and university names.
* **Process Anyway Override:** Flagged files are never saved server-side. If the consultant clicks **Process anyway**, the browser resends the `File` from tab memory with `skip_validation=true` to bypass the gate.

### 2.2 Dynamic Structured Extraction & 10k TPM Pacing
* **Dynamic JSON Schema Builder:** Builds a strict Structured Outputs JSON Schema at runtime from the snapshotted `TEMPLATE.schema.fields` (scalars, repeating lists, and nested lists). Always includes `full_name` plus nullable `current_role` and `current_company` (for the UI `headline` projection); always skips `lock: "manual"` slots and auto-filled cover metadata.
* **Grounding & Normalization Rules:**
  * *Strict grounding:* Returns `null` / `[]` when a field is missing—zero hallucination or external enrichment—and populates matching `fields.*` entries even when also returned in top-level `full_name` / `current_role` / `current_company`. On scanned page images, only visibly printed characters are copied (never sample values).
  * *Meaning-based matching & clean assignment:* Matches fields and sections by meaning (e.g., an `Address` field takes a `Location:` line; *Qualifications* takes Education; *Experience* takes work history) and assigns each CV value to **one** best-matching field only (keeping a candidate's main phone in the general phone field, populating private/home fields only when labeled as such, and never borrowing employer or client contacts).
  * *Career & list fidelity:* Keeps employer names and role titles strictly separated in nested career blocks, normalizes broken PDF kerning (e.g., `H e n r i k D a h l`) and open-ended dates (`… – Present`, including garbled `TO TO DAY`), and copies list items verbatim with qualifiers such as `(Fluent)`.
  * *Template-scoped editorial instructions:* Injects `TEMPLATE.schema.instructions` for the active template only (D3). Ordering instructions, however worded, are applied **by the model** by start date (including concurrent entries); formatting rules are not hard-coded.
* **60-Second Sliding-Window Token Bucket:**
  * A fixed-size `asyncio.Queue` worker pool (`maxsize=256`; returns `503` when full or per-file `queue_full` rejections on partial batch overflow) gates every CV pipeline AI call (`Classify` and `Extract`) against `OPENAI_TPM_LIMIT` (default `10000`). Interactive Manager template upload calls (1–3 sequential reads plus up to 1 field-matching call) run directly outside the CV worker pool.
  * Before each call, workers reserve `estimated_input + max_output_tokens` and reconcile with `usage.total_tokens` after completion. Extraction sizes `max_output_tokens` dynamically per CV (`clamp(cv_tokens + 500, 1000, 6000)`, capped so `estimated_input + max_output_tokens <= 10,000`), with one automatic retry at that ceiling if the JSON response is truncated.
  * When the bucket is full, the worker emits SSE **`Waiting for AI capacity`** and automatically restores the active stage (`Validating` / `Extracting`) once capacity frees up.
* **3-Try `429` Retry Loop:** Uses `AsyncOpenAI(max_retries=0)` so rate limits are never hidden. On HTTP `429` or transient errors, workers honor `retry-after-ms` / `Retry-After` (or exponential backoff) up to **3 tries** before marking the job `Failed`.

```mermaid
sequenceDiagram
    participant W as Worker Pool (asyncio.Queue)
    participant B as 60s Token Bucket (OPENAI_TPM_LIMIT)
    participant AI as Azure OpenAI (/responses, store: false)
    participant SSE as Position SSE Stream

    W->>B: Request reservation (est_input + max_output_tokens)
    alt Bucket full
        B-->>W: Wait (oldest reservation expiry)
        W-->>SSE: Live: Waiting for AI capacity
        W->>B: Retry reservation when window frees
    end
    B-->>W: Reserved
    loop Up to 3 tries
        W->>AI: POST /responses (max_retries=0)
        alt HTTP 429 / Transient Error
            AI-->>W: 429 + Retry-After
            W->>W: Sleep Retry-After / backoff
        else 200 OK
            AI-->>W: Structured JSON + usage.total_tokens
            W->>B: Reconcile actual token usage
        end
    end
```

### 2.3 Deterministic `.docx` XML-Cloning Renderer
* **Pre-Resolved Pointers & Reverse-Order Mutation:** Opens the template `.docx` from Blob Storage and resolves all `lxml` element references up front before mutating, applying structural deletions/insertions in **reverse document order** (bottom-to-top, executing clones before deletions when a generator instruction shares an anchor with a prototype row and borrowing body styling from the first non-instruction example row) so paragraph/row indices never shift.
* **Four Word Fill Patterns & Run-Split Handling:** Preserves exact fonts, indents, and spacing across whole-line placeholders, label + value lines, two-column tables, and inline placeholders (replacing matched placeholder spans in place across `<w:r>` runs so surrounding intra-paragraph run styles stay intact, falling back to full-paragraph replacement only when unmatched).
* **Cover Metadata & `date_format` Fallback:** Auto-fills `job_title`, `hiring_company`, `Date` (using `TEMPLATE.schema.date_format`, falling back to `"%-d %B %Y"` if `null` or invalid), and `Prepared by` (`REPORT.generated_by` user email).
* **XML Node Cloning & Template-Scoped Bolding:** Uses `copy.deepcopy()` on prototype `<w:p>` / `<w:tr>` nodes for repeating and nested lists (supporting single-role and multi-role career blocks), deletes prototype/example rows, and strips all `TEMPLATE.schema.instructions` paragraphs. Applies `run.bold = True` via `is_primary: true` only when the active template explicitly contains a bolding instruction.
* **Rendering Safeguards:**
  * `lock: "manual"` targets are protected from every other render path (extra example anchors, instruction anchors, and cover metadata) so consultant placeholders always survive verbatim.
  * An empty table-based section clears its entire prototype row so sibling example text cannot leak.
  * An empty `remove_line` list rendered as a standalone heading + value line also removes its orphaned heading.
  * Missing schema anchors or unmatched `inline` placeholders emit structured non-PII warnings (`docx_missing_anchor`, `docx_inline_placeholder_missing` with `template_id`, `anchor_id`, and `field_key`) rather than failing silently.
* **Missing-Field Rules, Locks & `blank_fields[]`:**
  * `remove_line` (unlocked, `null`): Removes `<w:p>` / `<w:tr>` cleanly; excluded from `blank_fields[]`.
  * `leave_blank` or `lock: "contact"` (`null`): Keeps label blank in Word and appends visible `label` to `REPORT.blank_fields[]`.
  * `lock: "manual"`: Kept 100% verbatim in Word; excluded from `blank_fields[]`.
  * Empty optional list sections (`remove_section`): Deletes section heading and example rows cleanly.

---

## 3. Live Streaming (SSE), Lifecycle & Downloads

### 3.1 Per-Position SSE (`/api/positions/{id}/events`)
* **Transport & Replay:** Served via FastAPI `StreamingResponse` (`text/event-stream`) through a dedicated unbuffered Next.js Route Handler (`Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no`; returns `503` JSON if upstream `fetch` fails, `204` on client abort). On connect, FastAPI flushes `: connected\n\n`, replays non-expired uploader job states from `PositionEventHub`'s bounded per-`(position_id, user_id, client_id)` buffer (120s terminal TTL, 900s in-progress TTL; `queued` is buffered immediately on enqueue/retry) into a bounded per-subscriber queue (`maxsize=256`, evicting the oldest event on slow consumers), emits `{"type": "sync"}`, and streams live events plus 15s `: ping\n\n` heartbeats while re-validating the session cookie via `deps.get_session_validator`.
* **Visibility Split:**
  * *Uploader-only events* (`Queued`, `Validating`, `Extracting`, `Generating`, `Waiting for AI capacity`, `Flagged`, `Failed`) filter by `user_id` and key by `client_id`.
  * *Shared Position events* (`Ready` candidate created, regeneration and CV-replacement status updates) broadcast to all viewers.
* **Client Reconnect & Recovery:** Both initial `EventSource` `open` and reconnects trigger a `GET /api/positions/{id}` re-sync. Still-pending uploads with no replayed state when reconnect `sync` arrives transition to `Lost connection — Retry`. On `EventSource.CLOSED` errors, the client checks `/api/auth/me` to surface `SessionExpiredError` on `401` or reconnect with bounded exponential backoff (up to 15s) on transient drops, stopping if the Position hits a `loadError`.

### 3.2 Commit-on-Success, Regeneration Safety & Startup Recovery
* **New Uploads:** Write PDF + `.docx` to PII-free Blob Storage paths (`positions/{position_id}/cvs/{candidate_id}/{uuid}.pdf` and `positions/{position_id}/reports/{candidate_id}/{uuid}/report.docx`) *before* committing PostgreSQL, clearing cleanup tracking immediately on commit so post-commit errors never delete committed blobs. Extracted `full_name` is capped at 255 characters.
* **Regeneration & CV Replacement:** Both single/`Regenerate all` rebuilds and CV updates (full replacement, D6) write new blobs to unique paths while keeping the previous `.docx` and extracted data intact until DB commit succeeds. CV replacement also runs the `classify_cv` English-CV gate (`Validating`): rejected files mark `Report.status = failed` without overwriting the prior PDF or `.docx` (which remains downloadable individually, though excluded from batch `.zip` until a rebuild succeeds).
* **Concurrency & Restart Safety:** Transitions into `queued` use an atomic conditional SQL `UPDATE` (`status NOT IN ('queued', 'validating', 'extracting', 'generating')`): single regen returns `409 Conflict`, while `Regenerate all` silently skips busy candidates via a single bulk `UPDATE ... RETURNING`. In-flight rebuilds re-check candidate existence before AI extraction, generation, and commit—aborting cleanly (cleaning up any uploaded blobs) without burning TPM or emitting a trailing `failed` SSE event if a Manager deletes the candidate mid-flight. On startup (`lifespan`, before pipeline workers start), `recover_stuck_reports` resets any persisted busy `Report` rows to `failed` (preserving any prior `.docx`) so restarts never trap reports behind `409`.
* **Cascading Deletions:** Manager deletions commit PostgreSQL cascades first and then delete matching Blob prefixes with up to 3 bounded retries (`retry_blob_delete`).

### 3.3 Duplicate Detection & Downloads
* **Duplicate Detection:** Same-position duplicate names are computed deterministically on demand with whitespace/case normalization (`duplicate_of[]` returning matching candidates' name, optional headline, and preparer email; shown as a non-blocking badge/tooltip and in the candidate detail sheet).
* **Authenticated `.docx` & `.zip` Downloads:** Individual `.docx` downloads and batch/subset `.zip` exports (`GET /api/positions/{position_id}/reports.zip`, accepting optional repeatable `candidate_ids` query params scoped to the position) run through authenticated `fetch` calls (`get_current_user`, routing `401` to the session-expired prompt and `404` inline). Responses emit RFC 5987 UTF-8 `Content-Disposition` headers with cross-platform filename sanitization (control chars, Windows reserved device names, UTF-8 byte-safe stems) and case-insensitive same-position deduplication (e.g., `Henrik_Dahl.docx`, `Henrik_Dahl_2.docx`).

---

## 4. Three-Track Verification Strategy

1. **Track 1 — Automated Tests (`MOCK_AI=true`):** Runs real `pymupdf` and `python-docx` against a deterministic mock AI provider supporting filename/content edge-case triggers (`cover_letter`, `non_english`/`german`, `missing_contact`, `rate_limit` raising and retrying a real `RateLimitError`) and 100% synthetic in-memory PDFs, plus startup-recovery, SSE replay/expiry, blob-retry, and real PostgreSQL multi-session concurrency integration tests (`test_postgres_concurrency.py`). Gates: `uv run pytest`, `uv run ruff check`, `npm test`, `npm run lint`, `npm run build`.
2. **Track 2 — Live Sanity Check (`MOCK_AI=false`):** Executed via `AI_PROFILE=personal` (`gpt-5.1-2025-11-13`, `"store": false`) against Fabrikam's template versions and sample CVs (including European English CVs with non-English names/addresses, a cover letter, and a 150 DPI scanned Vision PDF), followed by visual inspection via LibreOffice PDF/PNG rendering.
3. **Track 3 — Calibration & Live Azure Verification:** Synthetic unseen-template and adversarial-CV calibration is complete (**97.8% field recall / 96.7% precision**, 0% text-PDF hallucinations, 0% leaked template text, −30% Dev reserved TPM — see [`pipeline-calibration.md`](pipeline-calibration.md)). Remaining live Azure checks: 7-file 10k TPM batch stress test, live stage-timing calibration (`Validating`, `Extracting`, `Generating`) for optional ETA weights (D15), and full Microsoft Word visual sign-off.