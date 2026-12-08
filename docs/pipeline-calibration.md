# Pipeline Calibration & Synthetic Evaluation

This document describes how the **Fabrikam Candidate Report Generator** AI extraction and `.docx` rendering pipeline is calibrated and verified against unseen Word templates and unseen PDF CVs without leaking candidate PII or overfitting to reference material.

---

## 1. Why We Calibrate This Way

The system must generalize to **unseen human-written `.docx` templates** and **unseen PDF CVs** (especially flat and nested lists such as Education, Courses, and Professional Career) while operating under a **10,000 TPM** Azure OpenAI rate limit.

To measure generalization objectively:
1. **JSON-First Synthetic Ground Truth:** Synthetic CVs are generated from structured `ground_truth.json` files first, then rendered into varied, adversarial PDFs programmatically. This enables deterministic diffing of extracted data without manual labeling or scraping real CVs.
2. **Strict 3-Tier Split:** Tuning happens exclusively on a **Dev Set**, regressions are blocked by a **Golden Set**, and true generalization is proven on a locked **Held-Out Set** that is never inspected during tuning.
3. **Zero PII in Git:** All synthetic fixtures, PII-swapped reference clones, and calibration logs live in a local `.gitignore`d workspace (`tmp-calibration/`).

---

## 2. Three-Tier Evaluation Matrix (12 Templates · 34 CVs)

| Tier | Templates | CVs | Role | When It Runs |
| :--- | :--- | :--- | :--- | :--- |
| **1. Golden Regression** | **2** (`current` + `previous` Fabrikam templates) | **6** (PII-swapped clones preserving exact kerning, 2-col, v1/v2 update, and cover-letter quirks) | **Hard regression gate.** Must remain 100% green; target for final Word visual sign-off. | Baseline + every accepted iteration |
| **2. Dev Set** *(Active tuning)* | **4** unseen synthetic | **10** nasty synthetic (JSON-first) | **Only set inspected during prompt/XML tuning.** (~15–20 targeted pairs per pass). | Every calibration iteration |
| **3. Held-Out Set** *(Locked gate)* | **6** unseen synthetic | **18** unseen nasty synthetic (JSON-first) | **Anti-overfitting proof.** Invisible to the tuning loop; simulates unseen reviewer inputs. | **Twice only:** Baseline & Pre-Merge |

### Synthetic Archetypes Covered
* **Unseen `.docx` Templates:** Abstract labels with tab-stops (`Label:\t`) + brand-new unseen fields (e.g., `Languages`); realistic example data (`Marcus Vance`, `Northwind Traders`) with inline client boilerplate and generator instructions to execute and strip; borderless 2-column `<w:tbl>` layouts (`<w:tr>` cloning) with intentionally split XML `<w:r>` runs; plus a negative plain-memo `.docx` (`is_template: false`).
* **Adversarial PDF CVs:**
  * *Nested List & Timeline Traps:* Concurrent roles + board memberships, boomerang employers (worked at Company X twice—must stay separate), 4–5 consecutive promotions at one company, messy date formats (`Q3 2019 – Today`, `2015–18`), and already oldest-first CVs.
  * *PDF, Token & XML Traps:* Broken kerning (`J a n e  D o e`, `TO TO DAY`), 2-column layouts, repeating page headers/footers slicing job descriptions, dense 6–8 page executive CVs (testing `max_output_tokens` headroom), 150 DPI rasterized/scanned PDFs (Vision fallback), and XML-breaking characters (`R&D`, `P&L > $50M`, `< 2%`, `Łukasz Müller`).
  * *Validation Gate Boundaries:* Cover letters (`is_cv: false`), Job Descriptions (`is_cv: false` false-positive trap), LinkedIn PDF exports / 1-page bios (`is_cv: true` false-negative trap), bilingual edge cases (German CV with English titles → `is_english: false`; English CV with foreign addresses/degrees → `is_english: true`), and corrupt/encrypted PDFs.

---

## 3. Optimization Hierarchy & Scoring Rubric

Every candidate fix is evaluated against a strict hierarchy. A fix is **rejected immediately** if any Hard Gate fails.

| Priority | Objective | Target / Gate | Measurement |
| :--- | :--- | :--- | :--- |
| **Hard Gate 1** | **Zero Hallucination** | **0%** invented values | Any `null` field in `ground_truth.json` must extract as `null` (or `[]` for empty lists). |
| **Hard Gate 2** | **Zero Golden Regression** | **100%** pass | Golden Set must stay 100% green on every accepted fix. |
| **Hard Gate 3** | **Valid `.docx` & Zero Leaks** | **100%** clean XML | Opens cleanly in `python-docx`; `0` leftover placeholders/example names; `0` unstripped instructions; `lock: "manual"` preserved verbatim. |
| **Hard Gate 4** | **Validation & Fault Gate** | **100%** on negatives | Rejects non-templates, flags `Not a CV` / `Not in English`, isolates corrupt/encrypted PDFs cleanly. |
| **Primary 1** | **Unseen Template Parsing** | **≥95%** anchor accuracy | Correct field types, single/multi-role prototypes, `lock`, `date_format`, and `instructions`. |
| **Primary 2** | **Nested & Flat List F1** | **≥95%** item-level F1 | Fuzzy-normalized match (≥0.90) on Education, Courses, and Career (`company → roles`, order, and grouping). |
| **Primary 3** | **Scalar & Missing-Field Policy** | **≥95%** scalar / **100%** policy | Post-kerning scalar match + exact XML node deletion (`remove_line`/`remove_section`) and exact `blank_fields[]` count (`leave_blank`). |
| **Secondary** | **Token / 10k TPM Efficiency** | **≥15–20%** non-marginal gain | Tracks `input_tokens`, `output_tokens`, and `reserved_tpm` (`est_input + max_output_tokens`) per CV. **Kept only with zero drop in Primary or Hard Gates.** |

### Non-Marginal Token / TPM Optimization Levers
* **Dynamic / Calibrated `max_output_tokens`:** Azure OpenAI reserves `estimated_input + max_output_tokens` upfront against the 10k TPM bucket. Scaling `max_output_tokens` to input size (e.g., `clamp(input_tokens + 500, 1000, 2500)`) instead of reserving a flat `2500` on 1-page CVs yields major throughput gains.
* **Pre-LLM Python Text Cleanup:** Deterministically collapsing repeated whitespace/newlines and stripping repeating page headers/footers before sending `pymupdf` text to the model.
* **Compact Dynamic JSON Schema & Static Prompt Prefix:** Concise schema descriptions and stable prompt prefixes to reduce per-CV overhead and maximize prompt-cache hits.
* **Classify Gate Input Cap:** Capping Classify text to the first ~1,200–1,500 characters (and Page 1 only on scans).

---

## 4. Calibration Loop & Verification Workflow

```mermaid
flowchart LR
    A["Baseline Run<br/>(Golden + Dev + Held-Out)"] --> B["Lock Held-Out Set"]
    B --> C["Triage Dev Failures<br/>(Hard Gates → Primary → Tokens)"]
    C --> D["Apply 1 Atomic Fix<br/>(Prompt or XML Renderer)"]
    D --> E["Run Dev + Golden<br/>+ uv run pytest"]
    E -->|Regression / Gate Fail| F["Revert Commit"]
    F --> C
    E -->|Improved| G["Commit + Log 1-Line Rationale"]
    G -->|Targets Met or Timebox| H["Unlock & Run Held-Out Gate"]
    G -->|Continue| C
    H -->|Within 3-5% of Dev| I["Merge to main → CI/CD"]
    I --> J["Live Azure 5+ CV Batch<br/>+ Microsoft Word Visual Check"]
```

### Automated vs. Human-Only Checks
* **Automated (Every Iteration):** JSON schema/extraction diffing, `python-docx` XML integrity checks (cloned `<w:p>`/`<w:tr>` counts, `remove_line` deletions, `leave_blank` labels, `lock: "manual"` preservation, `run.bold` on `is_primary` degrees, zero split-run leaks), and token/TPM telemetry.
* **Human-Only (Pre-Freeze Sign-Off in Microsoft Word):** Tab-stop alignment, hanging indents on cloned rows, page breaks, vertical spacing between career blocks, and exact visual fidelity against Fabrikam's reference templates.

---

## 4b. Task 8 Calibration Results (2026-12-07)

Model `gpt-5.1-2025-11-13` via the personal profile (same request shape as the provisioned deployment). Full per-iteration log: `tmp-calibration/changelog.md` (local only).

**Harness additions:** Golden tier now holds the two Fabrikam templates (templates only — PII-swapped Golden CVs still pending); Dev gained `dev_t5` (optional sections, re-worded ordering instruction), `dev_t6` (personal-details-heavy), `dev_cv11` (dense 6-page), `dev_cv12–14` (no personal details / scanned / decoy facts); a fresh exam tier `held_out_v2` (5 templates, 12 CVs, never inspected) replaced the original Held-Out set, which was spent after three runs. `run_eval.py` stores each finalized template schema in the JSON report.

**Fresh exam (`held_out_v2`), same harness and scorer:**

| Metric | `main` before merge (2 runs) | After Task 8 (5 runs) |
| :--- | :---: | :---: |
| Hallucination | 0% | 0% |
| Validation gate | 100% | 100% |
| Extraction crashes (dense CVs) | 2 per run | 0 |
| Valid `.docx` & zero leaks | 69% | 90% avg (100% in 3/5) |
| Template anchor accuracy | 84–87% | ~98% |
| Scalar accuracy | 89% | 94–100% |
| List F1 | 70–77% | 68–98% (unstable) |
| Missing-field policy | 50–64% | ~56% |
| Order (oldest-first) | 0.67–1.0 | 0.5–1.0 |
| Reserved TPM / CV (mean / P95) | 2,954 / 4,845 | 2,925 / 7,151 |

The higher P95 reservation is intentional: dense CVs now reserve enough output to finish instead of crashing at the old flat 2,500-token cap, while every single request stays inside the 10k quota.

**Open items:** missing-field policy (~56%) is undiagnosed and may come from the new exam's own expectations (audit the `held_out_v2` fixtures first); AI-applied ordering is weaker than the reverted deterministic sort (see the instruction-effects improvement proposal); list F1 varies run-to-run; Golden CVs not yet created.

## 5. Final Live Azure Verification (Pre-Freeze)

Once `calibration/task-8` passes the Held-Out gate and merges to `main`:
1. **CI/CD Verification:** Confirm `.github/workflows/ci-cd.yml` passes `MOCK_AI=true` CI and deploys `backend/**` cleanly to Azure Container Apps.
2. **Live 7-File Batch Under 10k TPM:** Upload 5 valid CVs (multi-role, kerning quirks, sparse, 1 scanned) + 1 cover letter + 1 non-English PDF through the public Azure HTTPS URL. Verify unbuffered SSE (`Waiting for AI capacity` under 10k TPM), zero dropped jobs, zero PII in Application Insights/Log Analytics, and reduced `reserved_tpm`.
3. **SSE Stage Timing Calibration:** Compare live Application Insights stage durations (`Validating`, `Extracting`, `Generating`) against frontend progress weights and adjust if needed.
4. **Microsoft Word Visual Sign-Off:** Open downloaded `.docx` reports and batch `.zip` in Microsoft Word across both Fabrikam templates and 1 unseen template.
5. **Cleanup & Hygiene:** Delete test Position as Manager (verifying DB + Blob cascade) and run `git ls-files` to confirm `tmp-calibration/`, `.env`, and all `*.pdf`/`*.docx` files remain excluded from Git.