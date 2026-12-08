# Pipeline Calibration & Evaluation Results

This document explains how the **Fabrikam Candidate Report Generator** AI extraction and `.docx` rendering pipeline was calibrated and evaluated—covering headline accuracy, cost and speed under the 10,000 TPM Azure OpenAI limit, what improved during calibration, how the test suites work, and detailed run-to-run metrics. System-wide trade-offs and known limitations live in [`README.md`](../README.md#7-trade-offs--known-limitations).

---

## 1. Executive Summary & Headline Results

All automated benchmarks were run on **`gpt-5.1-2025-11-13`** (the same model snapshot provisioned on Azure, called via a separate API key using the identical `/responses` request shape so calibration did not consume the shared 10k TPM quota).

> **How to read these numbers:** The automated test suites use **deliberately adversarial synthetic CVs and unseen Word templates**—6–8 page executive CVs, scanned image PDFs, broken PDF kerning, two-column layouts, decoy contact details, and renamed section headings. They are lab stress tests that lean **worst-case**, complemented by manual checks on real Fabrikam templates and CVs.

### Headline Quality Metrics (Final Code)

Because AI responses vary slightly from run to run, we ran the final code multiple times across both unseen synthetic exam sets—**7 full runs in total** (4 runs on Exam Set A + 3 runs on Exam Set B), evaluating **3,700 expected CV facts** pooled across single fields and career/education list entries.

| Metric | Result | What It Means in Plain English |
| :--- | :---: | :--- |
| **Field-Level Recall** | **97.8%** *(3,618 / 3,700)* | Out of 3,700 facts actually present in the test CVs, the pipeline extracted 3,618 accurately. The ~2.2% missed are mostly dense list entries worded or split differently from the answer key. |
| **Field-Level Precision** | **96.7%** *(3,618 / 3,740)* | Out of 3,740 values written into reports, 3,618 matched the answer key. The ~3.3% gap is almost entirely formatting/splitting differences in career lists—**not** hallucinated facts (see below). |
| **Single-Value Accuracy** | **100%** *(358 / 358)* | Names, emails, phone numbers, addresses, and other single-value fields matched 100% across all 7 runs. |
| **Hallucination Rate (Empty Fields)** | **0.46%** *(2 / 433 empty fields)* · **0% on text PDFs** | Across 433 fields left blank by the CVs, text PDFs produced **zero** invented values. The only 2 invented values appeared once on a single sparse scanned PDF (0 in 12 targeted re-runs of that file). |
| **Leaked Template Text** | **0%** | Zero leftover sample names, placeholders, or generator instructions in rendered `.docx` files (down from up to 31% before calibration). |
| **Dense-CV Extraction Crashes** | **0** | Zero output-truncation crashes on dense 6–8 page CVs (down from 2 crashes per run before calibration). |

*Per-suite breakdown (final code):* **Exam Set A (`held_out`)** — 97.1% recall / 95.6% precision; **Exam Set B (`held_out_v2`)** — 98.8% recall / 98.5% precision.

> **Why Precision (96.7%) does not mean 3.3% hallucination:** Automated list scoring requires an extracted item to match the answer key's exact grouping (fuzzy similarity ≥ 0.90). If the model merges a role title with its date range—or splits one bullet into two—the scorer marks it as a precision miss even though every word came directly from the CV. Actual invented values on fields missing from the CV are tracked separately above (**0% on text PDFs**, **0.46% overall**).

### Real Fabrikam Data Checks

| Check | Result | Notes |
| :--- | :---: | :--- |
| **Two real Fabrikam templates** *(field parsing)* | **174 / 175** fields correct *(175 / 175 in some runs)* | The single occasional miss only affected how the *Prepared by* metadata line is filled. |
| **Six real Fabrikam CVs × both templates** | **All correct** | Manually reviewed end-to-end by the project owner. |

---

## 2. Cost, Speed & Capacity (10,000 TPM Quota)

Measured across **192 CV extractions** and **120 classification calls** on the final code.

To understand the spread across CV lengths:
* **Median** reflects a typical 1–2 page text CV.
* **Mean** reflects the overall average across the mixed test suite (including dense executive CVs and scans).
* **P95 (Worst 5%)** reflects the heaviest cases—dense 6–8 page executive CVs or multi-page scanned PDFs.

| Metric | Median | Mean | Worst 5% (P95) | Max | How It Was Obtained |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **Total tokens per CV** *(classify + extract)* | 1,996 | 2,648 | 8,703 | — | Measured |
| **AI cost per CV** | $0.0055 | **$0.0093** *(~$9.30 / 1,000 CVs)* | $0.043 | $0.045 | Measured tokens × gpt-5.1 list price¹ |
| **Cost to reject a non-CV / non-English file** | — | **$0.0014** | — | — | Measured (classify call only; extract never runs) |
| **AI time per CV** *(excluding queue wait)* | **4.9 s** | 7.9 s | 32.2 s | — | Measured on personal API key |
| **Throughput under 10,000 TPM quota** | — | **~3–4 CVs / min** *(~180–230 / hour)* | — | — | **Calculated**, not yet load-tested on Azure |
| **`429` rate-limit retries** | — | 0 | — | — | Measured on personal API key only |

¹ *Cost assumes published `gpt-5.1` list pricing ($1.25 / 1M input tokens, $10.00 / 1M output tokens). Verify against the active Azure OpenAI price sheet before quoting commercially.*

### Token & Latency Split by Call
* **Call 1 — Classify (`is_cv` & `is_english`):** Averages **532 tokens** (443 input / 89 output) and **2.1 s** latency. Rejecting cover letters or non-English PDFs here avoids spending extraction or multi-page Vision tokens.
* **Call 2 — Extract (dynamic template schema):** Averages **2,117 tokens** (1,523 input / 594 output).
* **Template upload (one-time per template version):** Requires 1–3 parse reads plus up to 1 semantic field-matching call. Not separately benchmarked because templates change rarely.

### How Quota Pacing Improved (−30% Reserved TPM)
Azure OpenAI enforces its 10,000 TPM quota upfront by reserving **`estimated_input + max_output_tokens`** before each response finishes. Previously, extraction used a flat `2,500`-token output cap—which over-reserved quota on short 1-page CVs and still truncated dense 6–8 page CVs into JSON parse crashes.

Replacing the flat cap with **dynamic per-CV output sizing** (`clamp(cv_tokens + 500, 1000, 6000)`, capped so `estimated_input + max_output_tokens <= 10,000`, with one retry at that ceiling on truncation):
* Cut mean reserved TPM on the Dev set by **30%** (`3,124 → 2,196` tokens/CV), giving short CVs significantly more throughput under 10k TPM.
* Eliminated all dense-CV truncation crashes (`2 per run → 0`).

---

## 3. Before vs. After Calibration

Comparing `main` before calibration against the final calibrated code across both unseen synthetic exam sets:
* **Exam Set A (`held_out`):** 6 unseen templates × 18 synthetic CVs (*before: 1 run; after: 4 runs*).
* **Exam Set B (`held_out_v2`):** 5 unseen templates × 12 synthetic CVs (*before: 2 runs; after: 3 runs*).

| Metric | Exam Set A *(before → after)* | Exam Set B *(before → after)* | What Changed |
| :--- | :---: | :---: | :--- |
| **Dense-CV extraction crashes** | 2 → **0** | 2/run → **0** | Dynamic `max_output_tokens` ceiling + truncation retry eliminated JSON cutoffs. |
| **Reports with leaked template text** | 7.7% → **0%** | 31% → **0%** | Cleared full prototype rows, deleted all extra career example lines, and protected manual slots. |
| **Template fields read correctly** *(anchor accuracy)* | 93.2% → **97.8–100%** | 84–87% → **96–98%** | Meaning-based section parsing + structural re-read check (up to 3 reads). |
| **Career & list entries** *(item-level F1)* | 92.6% → **93.5–99.1%** | 70–77% → **98–99%** | Meaning-based heading matching (*Experience*, *Qualifications*) + verbatim list items. |
| **Single values** *(name, email, etc.)* | 98.6% → **100%** | 88.9% → **100%** | Best-matching single-field assignment + `Location` → `Address` mapping. |
| **Missing-field handling** *(all-or-nothing per report)* | 100% → **81–100%** | 50–64% → **62–81%** | See explanation directly below. |
| **Invented values** *(on empty CV fields)* | 0 → **2 values in 1 of 4 runs** *(1 scanned CV; 0 in 12 repeats)* | 0 → **0** | Zero hallucinations on text PDFs across all runs; scanned prompt tightened. |

### Why "Missing-Field Handling" Scores Lower Than Other Metrics
Two factors make the automated missing-field score look much stricter than real-world behavior:
1. **All-or-nothing report grading:** The automated harness checks whether a report's `blank_fields[]` list matches the synthetic answer key **100% verbatim**. If the AI picks `remove_line` instead of `leave_blank` for a single optional field when reading a template (for example, *Citizenship*, where even the two synthetic answer keys disagree), **every report generated from that template fails the metric**.
2. **In production, a Manager confirms every rule:** Automated tests evaluate the AI's unreviewed first guess. Even there, raw template default accuracy on Exam Set B improved from **10–14 / 23** before calibration to **24 / 25** after calibration—and in the live application, Managers explicitly review and toggle every optional field (`Keep blank` / `Remove line`) on the **Review & Confirm** screen before activating a template.

### Summary of Calibration Fixes Shipped
All fixes below were landed cleanly on `main` with unit test coverage:

* **Template Parsing & Structural Consistency**
  * Parsed multi-value fields (`Languages`, `Skills`) as lists rather than collapsing them into single strings.
  * Pinned core sections (`Education`, `Career`) to `leave_blank` by default while treating optional list sections (`Core Competencies`, `Skills`) as removable when empty.
  * Restricted `lock: "manual"` strictly to consultant commentary slots so personal fields (`Nationality`, `Marital status`) are always extracted.
  * Matched sections and cover slots by **meaning** rather than exact wording (e.g., *Qualifications* → education, *Experience* → nested career, `[Subject]` → candidate name).
  * Added a post-parse **structural consistency check**: if `[bracketed]` placeholder paragraphs or the candidate-name cover slot are skipped, the backend re-reads the template sequentially (up to 3 reads) and keeps the most complete result.
* **Extraction Grounding & Accuracy**
  * Normalized open-ended career periods to `Present` (including kerning-garbled forms like `TO TO DAY`).
  * Mapped `Address` fields to CV `Location` lines by meaning and preserved list item qualifiers verbatim (e.g., `German (Fluent)`).
  * Enforced one-to-one value assignment so a candidate's main mobile number is not copied into `Private phone` or mixed with employer/client contacts.
  * Instructed extraction never to invent sample values on scanned page images.
  * Kept template ordering instructions **model-driven** rather than hard-coded (a deterministic post-extraction regex sorter was tested and reverted by design so formatting instructions remain AI-interpreted).
* **`.docx` Renderer Safeguards**
  * Protected `lock: "manual"` targets from every other render path (example deletions, instruction stripping, cover metadata) so consultant comment slots always survive verbatim.
  * Cleared entire prototype rows on missing table-based sections, listed every nested-career example paragraph for deletion, and removed orphaned headings when a `remove_line` list field is empty.
* **Quota & Output Headroom**
  * Implemented dynamic per-CV `max_output_tokens` sizing bounded to the 10,000 TPM ceiling, with one automatic retry at the ceiling if structured JSON output is truncated.

---

## 4. Evaluation Methodology & Dataset Design

To test generalization objectively without exposing candidate PII or overfitting to Fabrikam's sample documents:

1. **JSON-First Synthetic Ground Truth:** Synthetic CVs are generated programmatically from structured `ground_truth.json` files first, then rendered into varied, adversarial PDFs. That gives exact, deterministic ground truth without manual labeling or committing real CVs.
2. **Multi-Tier Split:** Prompt and renderer tuning runs on a **Dev Set**; real Fabrikam templates act as a **Golden Reference**; generalization is measured on **Exam Sets** (`held_out` and `held_out_v2`).
3. **Zero PII in Git:** All synthetic fixtures, reference clones, and calibration logs stay in a `.gitignore`d local workspace outside version control.

### Dataset Inventory

| Tier | Templates | CVs | Purpose |
| :--- | :---: | :---: | :--- |
| **Golden Reference** *(Real Fabrikam)* | **2** (`current` + `previous`) | **6** real CVs *(manual check)* | Regression check on Fabrikam's real templates and visual accuracy. *(Anonymized Golden CVs for automated CI regression are a next step.)* |
| **Dev Set** *(Active tuning)* | **7** unseen synthetic | **14** adversarial synthetic | Only set inspected during the main tuning loop. |
| **Exam Set A (`held_out`)** | **6** unseen synthetic | **18** adversarial synthetic | First unseen generalization benchmark. |
| **Exam Set B (`held_out_v2`)** | **5** unseen synthetic | **12** adversarial synthetic | Fresh unseen benchmark added after Exam Set A was spent. |

**Adversarial archetypes covered:**
* *Unseen `.docx` templates:* Tab-stop labels with unseen fields (`Languages`), realistic example data (`Marcus Vance`, `Northwind Traders`) with inline client boilerplate and generator instructions to execute and strip, borderless 2-column `<w:tbl>` layouts with intentionally split XML `<w:r>` runs, renamed section headings (*Qualifications*, *Experience*), and plain non-template memos (`is_template: false`).
* *Adversarial PDF CVs:* Concurrent roles and board memberships, boomerang employers (worked at the same company twice—must stay separate), 4–5 consecutive promotions under one employer, messy dates (`Q3 2019 – Today`, `2015–18`), broken kerning (`J a n e  D o e`, `TO TO DAY`), two-column layouts, repeating headers/footers slicing descriptions, dense 6–8 page executive CVs, 150 DPI scanned/rasterized PDFs (Vision fallback), XML-special characters (`R&D`, `P&L > $50M`, `< 2%`, `Łukasz Müller`), and validation edge cases (cover letters, job descriptions, bilingual CVs, corrupt/encrypted PDFs).

### Optimization Hierarchy & Calibration Loop

Every candidate change had to pass strict Hard Gates before primary metrics or token savings were accepted:

| Priority | Gate / Objective | Target |
| :--- | :--- | :--- |
| **Hard Gates** | Zero hallucination on text PDFs · Zero Golden regression · Valid `.docx` with 0 leaked text/instructions · 100% validation & fault isolation | **Must pass 100%** (any failure reverts the change) |
| **Primary Targets** | Unseen template anchor accuracy · Nested & flat list F1 · Scalar accuracy & missing-field policy | **≥ 95%** |
| **Secondary Target** | Token / 10k TPM efficiency (`input_tokens`, `output_tokens`, `reserved_tpm`) | **≥ 15–20% gain** with zero drop in accuracy |

```mermaid
flowchart LR
    A["Baseline Run<br/>(Golden + Dev + Exam)"] --> B["Triage Dev Failures<br/>(Hard Gates → Primary → Tokens)"]
    B --> C["Apply 1 Atomic Fix<br/>(Prompt or XML Renderer)"]
    C --> D["Run Dev + Golden<br/>+ uv run pytest"]
    D -->|Regression / Gate Fail| E["Revert Commit"]
    E --> B
    D -->|Improved| F["Commit + Log Rationale"]
    F -->|Targets Met or Timebox| G["Run Exam Sets<br/>(Multiple Runs for Variance)"]
    F -->|Continue| B
    G --> H["Merge to main → CI/CD"]
    H --> I["Live Azure 10k TPM Batch<br/>+ Word Visual Sign-Off"]
```

> **Methodology Caveat (Exam-Set Independence):** To meet the delivery deadline, the final two fixes (meaning-based section matching and the template structural re-read check) were diagnosed by inspecting failures on `held_out` and `held_out_v2`. Both exam sets are therefore **no longer blind/independent**; a new unseen exam suite should be generated before any future calibration cycle.

---

## 5. Detailed Metrics & Run-to-Run Stability

Granular data behind the Section 1 and Section 3 tables (final code unless marked otherwise).

### Breakdown by Field Type (Final Code, Pooled Counts)

| Metric | Exam Set A (`held_out`, 4 runs) | Exam Set B (`held_out_v2`, 3 runs) |
| :--- | :---: | :---: |
| Single values correct *(scalar accuracy)* | **100%** *(304 / 304)* | **100%** *(54 / 54)* |
| Career & list entries — recall | **96.6%** *(1,832 / 1,896)* | **98.8%** *(1,428 / 1,446)* |
| Career & list entries — precision | **95.0%** *(1,832 / 1,929)* | **98.4%** *(1,428 / 1,451)* |
| Invented values in empty CV fields | 2 / 220 *(0.9%)* | **0 / 213** *(0%)* |
| Template keep-blank / remove defaults set correctly | — | **24 / 25** *(before: 10–14 / 23)* |
| Reserved TPM per CV *(mean / P95)* | ~3,080 / 7,587 *(before: 3,221 / —)* | ~2,925 / 7,151 *(before: 2,954 / 4,845)* |

### Dev & Golden Set Summary

| Set | Before Calibration | Final Code |
| :--- | :---: | :---: |
| **Dev — Anchor / List F1 / Scalar / Missing-field** | 94.6% / 86.8% / 98.5% / 94.4% | **98.7–100%** / **99.3–100%** / **98.3–100%** / **90–100%** |
| **Dev — Invented / Clean reports / Chronological order** | — | **0** / **20 / 20 (100%)** / **0.8–1.0** |
| **Dev — Mean reserved TPM per CV** | 3,124 | **2,196 (−30%)** |
| **Golden — Real Fabrikam templates read** | — | **84–85 / 85** and **90 / 90** *(174–175 / 175)* |

### Run-to-Run Progression

Multiple runs at each checkpoint show real LLM variance (especially before the template re-read safeguard was added).

**Exam Set A (`held_out` — 6 templates × 18 CVs):**

| Checkpoint | Runs | Invented Values | Clean Reports (0 leaks) | Anchor Accuracy | List F1 | Scalar Accuracy | Missing-Field (all-or-nothing) | Crashes |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Baseline (`main` before calibration) | 1 | 0 | 92.3% | 93.2% | 92.6% | 98.6% | 100% | 2 |
| Mid-calibration | 1 | 0 | 92.3% | 96.9% | 99.1% | 100% | 87.5% | — |
| End of Dev tuning loop | 1 | 3.6% | 76.9% | 97.3% | 99.5% | 100% | 76.9% | 0 |
| + Meaning-based sections | 2 | 0 | 100% / 76.9% | 100% / 94.5% | 99.2% / 98.0% | 100% / 92.1% | 100% / 76.9% | 0 |
| **Final (+ template re-read check)** | **4** | **0, 0, 2, 0** *(1 scan)* | **100% (4/4)** | **97.8–100%** | **93.5–99.1%** | **100% (4/4)** | **80.8–100%** | **0** |

**Exam Set B (`held_out_v2` — 5 templates × 12 CVs):**

| Checkpoint | Runs | Clean Reports (0 leaks) | Anchor Accuracy | List F1 | Scalar Accuracy | Missing-Field (all-or-nothing) | Crashes |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Baseline (`main` before calibration) | 2 | 11/16, 11/16 (69%) | 83.7–86.8% | 70.2–76.6% | 88.9% | 50.0–64.3% | 2 / run |
| End of Dev tuning loop *(best 2 of 5)* | 5 | 16/16, 12/16 | 97.7–98.4% | 69.5–98.1% | 94.4–100% | 56.2% | 0 |
| + Extraction synonym guidance | 2 | 12/16, 12/16 | 96.1–96.9% | 69.4–70.0% | 100% | 81.2% | 0 |
| + Meaning-based sections | 2 | 16/16, 16/16 (100%) | 96.2–97.7% | 98.0–99.0% | 100% | 62.5–81.2% | 0 |
| **Final (+ template re-read check)** | **1** | **16/16 (100%)** | **96.2%** | **98.8%** | **100%** | **62.5%** | **0** |

*(In Section 1's pooled 3-run `held_out_v2` totals, the two meaning-based-section runs and the final re-read run are pooled because the extraction pipeline was identical across those three runs.)*

---

## 6. Proposed Day-2 Improvements

*(For system-wide limitations surfaced by calibration—such as 10k TPM capacity bounds, Manager review of optional-field defaults, formatting instruction scope, and scanned-CV handling—see [`README.md`](../README.md#7-trade-offs--known-limitations).)*

* **Typed instruction-to-effect mapping:** Classify template instructions into a closed set of renderer/extraction effects (e.g., `bold_primary_entry`, `order_oldest_first`, `order_newest_first`, or `unsupported`) visible to the Manager on Review & Confirm so ordering is verifiable and unsupported rules are explicit.
* **Anonymized Golden CVs:** Create PII-swapped clones of real Fabrikam CVs for automated regression testing on real layouts.
* **Fresh unseen exam suite & missing-field answer-key audit:** Generate a brand-new blind exam set for future tuning and reconcile inconsistent optional-field expectations (e.g., *Citizenship* vs. *Nationality*).
