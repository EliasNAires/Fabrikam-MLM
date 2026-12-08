# Sequence Diagrams

How a batch of CVs moves through the system. Behavior is defined in [`functional-spec.md`](functional-spec.md), the data model is in [`erd.md`](erd.md), the CV extraction and `.docx` rendering details live in [`cv-to-reports.md`](cv-to-reports.md), and the template upload, parsing, field-matching, and confirmation sequence lives in [`template_management.md`](template_management.md).

The backend runs as a **single instance** that keeps the job list and live statuses in memory, and processes CVs in the background after the upload request returns (D16).

## 1. Normal Path: Upload → Live Status → Download

```mermaid
sequenceDiagram
  participant Consultant
  participant Browser
  participant Backend
  participant AzureOpenAI as Azure OpenAI
  participant Blob as Blob Storage
  participant Database
  Consultant->>Browser: Picks PDFs for a position
  Browser->>Backend: Upload PDFs (with client id per file)
  Backend->>Backend: One job per file (in memory)
  Backend-->>Browser: Batch id
  Browser->>Backend: Open live updates (SSE)
  par A few files at the same time
    Backend->>Backend: Read PDF text (150 DPI Vision fallback, max 5 pages)
    Backend-->>Browser: Live: Validating
    Backend->>AzureOpenAI: Call 1 Classify: Is it an English CV? (2k chars / Page 1)
    AzureOpenAI-->>Backend: Yes
    Backend-->>Browser: Live: Extracting
    Backend->>Database: Load snapshotted active template schema
    Backend->>AzureOpenAI: Call 2 Extract: Dynamic schema (+ full_name, current_role, current_company)
    AzureOpenAI-->>Backend: Extracted data (JSON)
    Backend-->>Browser: Live: Generating
    Backend->>Backend: Fill .docx, record blank fields
    Backend->>Blob: Save PDF + .docx
    Backend->>Database: Create Candidate + Report
    Backend-->>Browser: Live: Ready
  end
  Consultant->>Browser: Download report or .zip
  Browser->>Backend: Download
  Backend->>Backend: Check signed in
  Backend->>Blob: Read .docx
  Blob-->>Backend: File
  Backend-->>Browser: File
```

## 2. When Things Go Wrong

```mermaid
sequenceDiagram
  participant Consultant
  participant Browser
  participant Backend
  participant AzureOpenAI as Azure OpenAI
  participant Blob as Blob Storage
  participant Database
  Browser->>Backend: Upload PDFs (client id per file, keeps copy in tab)
  loop Each file
    Backend->>Backend: Wait until tokens are free this minute
    Backend-->>Browser: Live: Waiting for AI capacity
    Backend->>AzureOpenAI: Is it an English CV?
    alt Not a CV or not English
      AzureOpenAI-->>Backend: No
      Backend-->>Browser: Live: Flagged (nothing saved)
    else Azure says too many requests (429)
      AzureOpenAI-->>Backend: 429
      Backend->>Backend: Wait the suggested time, try again
    else Still failing after retries
      Backend-->>Browser: Live: Failed (nothing saved)
    else Yes
      Backend->>AzureOpenAI: Extract fields
      Backend->>Blob: Save PDF + .docx
      Backend->>Database: Create Candidate + Report
      Backend-->>Browser: Live: Ready
    end
  end
  opt Process anyway or Retry
    Consultant->>Browser: Clicks the button
    Browser->>Backend: Resend file from the tab (skip check if Process anyway)
  end
  opt Regenerate existing report(s) (single or Regenerate all)
    Consultant->>Browser: Clicks Regenerate / Regenerate all
    Browser->>Backend: Regenerate report(s)
    Backend->>Database: Report status = queued
    Backend->>Database: Load active template schema
    Backend->>Blob: Read stored PDF
    Backend->>AzureOpenAI: Extract fields (active template)
    Backend->>Backend: Fill .docx (fresh Date & Prepared by email)
    alt Success
      Backend->>Blob: Write new .docx (unique path)
      Backend->>Database: Update Report (template_id, generated_by, extracted_data, blank_fields, docx_file_path, generated_at), status = ready
    else Failure
      Backend->>Database: status = failed (old .docx kept)
    end
    Backend-->>Browser: Live: new status (via Position SSE)
  end
```

## Notes

* **Live updates** use Server-Sent Events (one open connection per Position; the server flushes `: connected`, replays any non-expired uploader job states from a bounded per-`(position_id, user_id, client_id)` buffer—buffering `queued` immediately on upload/retry—emits a `{"type": "sync"}` marker, and then streams live updates plus 15s `: ping` heartbeats while re-validating session cookie expiry). The Next.js SSE Route Handler returns `503` if FastAPI is unreachable. On the client, both initial `open` and reconnects trigger a `GET /api/positions/{id}` re-sync; pending uploads with no replayed state by the time reconnect `sync` arrives transition to `Failed` (`Lost connection — Retry`) so the page never hangs with a stuck leave guard. Closed `EventSource` errors check `/api/auth/me` to trigger the session-expired prompt on `401` or reconnect with bounded exponential backoff on transient drops (stopping on terminal position `loadError`). Each uploaded file carries a client-generated id so SSE `job` events map back to the uploader's session-only batch row (flagged and failed files are never saved server-side). The UI maps backend stages to plain labels (`Validating` → *Checking*, `Extracting` → *Reading CV*, `Generating` → *Building report*) and advances progress strictly on real SSE events (ETA calibration is deferred to Track 3). Regeneration and CV-replacement statuses (single or `Regenerate all`—which in the UI targets `Ready` reports built on a different template version, while the backend accepts any non-busy `ready`/`failed` report; CV replacement also runs `Validating`) are saved on the Report with an atomic conditional-`UPDATE` guard (`409` on single, silent skip in `Regenerate all`), so everyone viewing the Position sees them; `readyCount` updates live on SSE events so `Download all (.zip)` stays accurate. Downloads execute via authenticated `fetch` requests so `401` triggers the session-expired prompt and `404` surfaces inline.
* **Startup recovery:** On backend startup (before worker tasks launch), FastAPI `lifespan` resets any persisted `Report` rows stuck in busy statuses (`queued`, `validating`, `extracting`, `generating`) to `failed` while keeping any previous `.docx` intact, ensuring restarts never permanently trap reports behind `409 Conflict`.
* **Session leave guard:** While session-only uploads are in progress or awaiting a decision (`Process anyway`, `Retry`, `Discard`), the browser warns before closing or refreshing the tab (`beforeunload`).
* **Pacing:** several CVs run at once, but the backend reserves `estimated_input + max_output_tokens` up front in a 60-second sliding-window token bucket (`OPENAI_TPM_LIMIT`), reconciles with `usage.total_tokens` after completion, emits `Waiting for AI capacity` while waiting, and restores the active stage once capacity frees up.
* **Retries:** on a 429 the backend honors `retry-after-ms` / `Retry-After` (or exponential backoff) and retries; a file shows `Failed` after 3 tries.
* **Locked two-call pipeline:** Call 1 (`Classify`, `max_output_tokens=150`, or `500` on reasoning models) runs before Call 2 (`Extract`, dynamic `max_output_tokens` sized to the CV and bounded by the 10k quota) so non-CVs and non-English files fail fast without consuming extraction or multi-page Vision tokens. See [`cv-to-reports.md`](cv-to-reports.md).
