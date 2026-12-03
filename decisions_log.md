## Decision Log (Preliminary)

### Open Clarifications Sent to Fabrikam (Batch 1 — Awaiting Reply)

| ID | Question / Ambiguity | Status | Default Adopted (Until Confirmed) | Implementation Consequence |
| :--- | :--- | :--- | :--- | :--- |
| **D1** | **Missing CV fields (remove line vs. leave blank):** Who decides whether a missing field is removed or kept blank? | Sent to Client | Managers set a default per template field on confirmation; consultants can override per position. | Store per-field policy (`remove_line` / `leave_blank`) on the template schema with optional position-level overrides. |
| **D2** | **Mid-position template updates:** Should existing reports auto-regenerate when a new template activates, and which version applies to new uploads? | Sent to Client | Keep existing reports as-is with an "outdated template" indicator for manual regeneration (single or bulk); new uploads use the active template. | Track `template_version_id` per report; compare against active template in UI rather than auto-regenerating in bulk. |
| **D3** | **Ordering & emphasis defaults:** Current template drops the previous template's instructions for oldest-first order and bolding the main degree. | Sent to Client | Default to oldest-first chronological order for Education, Courses, and Career, and bold the highest degree when not otherwise specified. | Apply deterministic sorting and emphasis defaults during extraction/rendering unless overridden by template instructions. |
| **D4** | **Non-CV files in a batch (e.g., cover letters):** Skip or create a partial draft? | Sent to Client | Flag clearly as `Not a CV` and skip without creating a candidate. | Classify document before extraction and surface explicit per-file status instead of silently discarding. |
| **D5** | **Cover details, Comments line & visibility:** Auto-fill `Date` and `Prepared by`? Keep the Comments placeholder untouched? Can all consultants see all positions? | Sent to Client | Auto-fill `Date` and `Prepared by` from generation date and signed-in user; keep `[Write your comments...]` untouched; allow all consultants to view all positions. | Inject report metadata at render time; protect instruction placeholders from missing-field removal; share position read access across roles while restricting template and delete actions to Managers. |

### Self-Adopted Requirement Decisions

| ID | Ambiguity / Edge Case | Adopted Decision | Implementation Consequence |
| :--- | :--- | :--- | :--- |
| **D6** | **Updating an existing candidate's CV** (e.g., newer CV with changed role, phone, or family status) | Treat the newly uploaded CV as the sole source of truth (full replacement, no field-level merging with prior data). Keep candidate creation explicit per the brief, with an optional non-blocking duplicate-name warning. | Re-extract cleanly from the latest uploaded PDF on candidate update so stale personal details never leak into regenerated reports. |
| **D7** | **Processing status granularity & incomplete reports** | Expose explicit per-report statuses (`Queued`, `Extracting`, `Generating`, `Ready`, `Not a CV`, `Failed`) and display a count/indicator whenever a ready report contains blank fields left for manual completion. | Track structured job states and record the count of `leave_blank` fields during generation so consultants immediately spot which Word files need follow-up. |
| **D8** | **Batch report downloads** | Support both individual `.docx` downloads and a single "Download All (.zip)" action per position. | Provide an authenticated endpoint to stream a ZIP archive of all `Ready` reports for a position. |
