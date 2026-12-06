# Sequence Diagrams

How a batch of CVs moves through the system. Behavior is defined in [`functional-spec.md`](functional-spec.md), the data model is in [`erd.md`](erd.md), and the template upload, parsing, field-matching, and confirmation sequence lives in [`template_management.md`](template_management.md).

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
    Backend->>Backend: Read PDF text (images if scanned)
    Backend-->>Browser: Live: Validating
    Backend->>AzureOpenAI: Is it an English CV? (1 or 2 calls, to measure)
    AzureOpenAI-->>Backend: Yes
    Backend-->>Browser: Live: Extracting
    Backend->>Database: Load active template schema
    Backend->>AzureOpenAI: Extract these fields (+ full name)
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
      Backend->>Blob: Replace .docx
      Backend->>Database: Update Report (template_id, generated_by, blank_fields, generated_at), status = ready
    else Failure
      Backend->>Database: status = failed (old .docx kept)
    end
    Backend-->>Browser: Live: new status (via Position SSE)
  end
```

## Notes

* **Live updates** use Server-Sent Events (one open connection per Position; the server pushes each status change). Each uploaded file carries a client-generated id so SSE `job` events map back to the uploader's session-only batch row (flagged and failed files are never saved server-side). The UI maps backend stages to plain labels (`Validating` → *Checking*, `Extracting` → *Reading CV*, `Generating` → *Building report*) and shows an ETA only once per-stage timings are measured. Regeneration statuses (single or `Regenerate all`) are saved on the Report, so everyone viewing the Position sees them.
* **Session leave guard:** While session-only uploads are in progress or awaiting a decision (`Process anyway`, `Retry`, `Discard`), the browser warns before closing or refreshing the tab (`beforeunload`).
* **Pacing:** several CVs run at once, but the backend tracks tokens used in the last minute and only starts the next AI call when there is room. The per-minute token limit is a configuration setting, not hardcoded.
* **Retries:** on a 429 the backend waits the time Azure suggests and retries; a file shows `Failed` after 3 tries.
* **One vs. two AI calls per CV** (separate CV/language check vs. combined with extraction) will be decided by measuring tokens on the sample CVs.
