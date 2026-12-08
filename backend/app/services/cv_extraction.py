import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from app.adapters.ai import StructuredAIResult
from app.services.pdf_ingestion import PdfPayload
from app.services.token_bucket import SlidingWindowTokenBucket, estimate_input_tokens

CLASSIFY_TEXT_SLICE_CHARS = 2_000
CLASSIFY_MAX_OUTPUT_TOKENS = 150
CLASSIFY_REASONING_MAX_OUTPUT_TOKENS = 500
EXTRACT_MAX_OUTPUT_TOKENS = 2_500  # former static cap; now the per-CV starting point ceiling
EXTRACT_MIN_OUTPUT_TOKENS = 1_000
EXTRACT_CEILING_OUTPUT_TOKENS = 6_000
EXTRACT_OUTPUT_HEADROOM_TOKENS = 500
EXTRACT_VISION_OUTPUT_TOKENS_PER_PAGE = 600
PROVISIONED_TPM_LIMIT = 10_000

_REASONING_MODEL_PREFIXES = ("o1", "o3", "o4")

CLASSIFY_INSTRUCTIONS = """\
You are a strict document classifier for an executive search CV pipeline.
Determine two booleans from the provided document excerpt (or Page 1 image):
1. `is_cv`: true if the document is a candidate CV or resume describing work history,
   education, or skills; false if it is a cover letter, motivation letter, invoice,
   job description, certificate, or other non-CV document.
2. `is_english`: true if the document's main prose and section headings are written in English;
   false if the main prose and section headings are in another language (e.g., German, French,
   Spanish, Swedish). IMPORTANT: evaluate ONLY the main prose and section headings—ignore
   candidate names, street addresses, cities, countries, and foreign university or company names
   so European CVs written in English are classified as `is_english: true`.

Return strictly valid JSON matching the schema."""

CLASSIFY_JSON_SCHEMA: dict[str, Any] = {
    "title": "CvClassificationResult",
    "type": "object",
    "additionalProperties": False,
    "required": ["is_cv", "is_english", "reason"],
    "properties": {
        "is_cv": {"type": "boolean"},
        "is_english": {"type": "boolean"},
        "reason": {"type": "string"},
    },
}


@dataclass(frozen=True)
class CvClassificationResult:
    is_cv: bool
    is_english: bool
    reason: str
    total_tokens: int | None = None


def classify_max_output_tokens(model_name: str | None) -> int:
    """Return 500 for reasoning models (o1/o3/o4), otherwise 150."""
    if not model_name:
        return CLASSIFY_MAX_OUTPUT_TOKENS
    lower = model_name.strip().lower()
    if lower.startswith(_REASONING_MODEL_PREFIXES) or "reasoning" in lower:
        return CLASSIFY_REASONING_MAX_OUTPUT_TOKENS
    return CLASSIFY_MAX_OUTPUT_TOKENS


def template_has_bold_instruction(template_schema: dict[str, Any]) -> bool:
    """True only when the active template explicitly instructs bolding/highlighting an entry."""
    for inst in template_schema.get("instructions") or []:
        if not isinstance(inst, dict):
            continue
        text = str(inst.get("text") or "").lower()
        if "bold" in text:
            return True
    return False


def _section_list_item_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["period", "title", "details", "is_primary"],
        "properties": {
            "period": {"type": ["string", "null"]},
            "title": {"type": "string"},
            "details": {"type": ["string", "null"]},
            "is_primary": {"type": "boolean"},
        },
    }


def _section_nested_item_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["company", "company_period", "company_description", "roles"],
        "properties": {
            "company": {"type": "string"},
            "company_period": {"type": ["string", "null"]},
            "company_description": {"type": ["string", "null"]},
            "roles": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["period", "title", "highlights"],
                    "properties": {
                        "period": {"type": ["string", "null"]},
                        "title": {"type": "string"},
                        "highlights": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                    },
                },
            },
        },
    }


def build_extraction_schema(template_schema: dict[str, Any]) -> dict[str, Any]:
    """Build a strict Structured Outputs JSON Schema dynamically from TEMPLATE.schema."""
    field_properties: dict[str, Any] = {}
    required_fields: list[str] = []

    for field in template_schema.get("fields") or []:
        if not isinstance(field, dict):
            continue
        if field.get("lock") == "manual":
            continue
        key = str(field.get("key") or "").strip()
        if not key or key in field_properties:
            continue

        kind = field.get("kind")
        if kind == "list":
            field_properties[key] = {"type": "array", "items": {"type": "string"}}
        elif kind == "section_list":
            field_properties[key] = {"type": "array", "items": _section_list_item_schema()}
        elif kind == "section_nested":
            field_properties[key] = {"type": "array", "items": _section_nested_item_schema()}
        else:
            field_properties[key] = {"type": ["string", "null"]}
        required_fields.append(key)

    return {
        "title": "CandidateExtractionResult",
        "type": "object",
        "additionalProperties": False,
        "required": ["full_name", "current_role", "current_company", "fields"],
        "properties": {
            "full_name": {"type": "string"},
            "current_role": {"type": ["string", "null"]},
            "current_company": {"type": ["string", "null"]},
            "fields": {
                "type": "object",
                "additionalProperties": False,
                "required": required_fields,
                "properties": field_properties,
            },
        },
    }


def build_extraction_instructions(template_schema: dict[str, Any]) -> str:
    """Build CV extraction instructions grounded strictly in the CV and active template rules."""
    field_lines: list[str] = []
    for field in template_schema.get("fields") or []:
        if not isinstance(field, dict) or field.get("lock") == "manual":
            continue
        key = str(field.get("key") or "").strip()
        label = str(field.get("label") or key).strip()
        section = field.get("section")
        kind = field.get("kind") or "single"
        if not key:
            continue
        section_hint = f" (section: {section})" if section else ""
        field_lines.append(f"- `{key}` ({kind}): {label}{section_hint}")

    instructions_list = [
        str(inst.get("text")).strip()
        for inst in (template_schema.get("instructions") or [])
        if isinstance(inst, dict) and str(inst.get("text") or "").strip()
    ]
    has_bold = template_has_bold_instruction(template_schema)

    lines = [
        "You are extracting structured candidate data from a CV for an executive search report.",
        "",
        "Strict grounding rules:",
        (
            "- Extract ONLY facts explicitly present in the CV. "
            "Zero hallucination and zero external enrichment."
        ),
        (
            "- If a requested scalar field is not in the CV, return null. "
            "If a list or section is not in the CV, return []."
        ),
        (
            "- Always extract `full_name`, plus `current_role` and `current_company` "
            "(most recent/current role and employer, or null if unclear)."
        ),
        (
            "- Search the ENTIRE CV (header, sidebar, contact block, summary, career history, "
            "education, and footer) for every requested field; do not limit a field to a matching "
            "CV heading."
        ),
        (
            "- Match fields by meaning, not exact label: an Address/Location field takes the "
            "CV's 'Location', 'Based in', or city/country line when no street address is given."
        ),
        (
            "- ALWAYS populate every applicable field inside `fields` even when the same value "
            "also appears in top-level `full_name`, `current_role`, or `current_company` "
            "(e.g., if `fields` includes Name, Position, or Company, populate them too)."
        ),
        (
            "- For nested career history (`section_nested`), set `company` strictly to the "
            "employer/organization name and `roles[].title` strictly to the job title—never put "
            "a job title into `company`."
        ),
        (
            "- Normalize broken PDF kerning artifacts "
            "(e.g., 'H e n r i k   D a h l' -> 'Henrik Dahl') "
            "without altering real spelling or names."
        ),
        (
            "- Copy each `list` item as written in the CV, keeping qualifiers such as "
            "proficiency levels in parentheses (e.g., 'English (Fluent)')."
        ),
        (
            "- Write open-ended periods with 'Present' as the end (e.g., '2019 – Present'), "
            "normalizing 'Today', 'Now', 'Current', 'To date' and kerning-garbled variants "
            "such as 'TO TO DAY'."
        ),
        "",
        "Fields to extract under `fields`:",
        *field_lines,
    ]

    if instructions_list:
        lines.append("")
        lines.append("Active template editorial instructions (apply strictly to this extraction):")
        for text in instructions_list:
            lines.append(f"- {text}")

    if has_bold:
        lines.append(
            "- Because this template includes a bolding instruction, set `is_primary: true` on "
            "the primary/most important entry in the section targeted by that instruction, and "
            "`false` on all other entries."
        )
    else:
        lines.append("- Set `is_primary: false` on all section_list entries.")

    lines.append("")
    lines.append("Return strictly valid JSON matching the schema.")
    return "\n".join(lines)


_YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")


def _start_year(period: Any) -> int | None:
    match = _YEAR_RE.search(str(period or ""))
    return int(match.group(0)) if match else None


def _ordering_direction(text: str) -> str | None:
    """Return 'oldest_first' / 'newest_first' for an explicit ordering instruction, else None."""
    lower = text.lower()
    if "reverse chronolog" in lower or "newest first" in lower or "most recent first" in lower:
        return "newest_first"
    if "oldest first" in lower or "chronolog" in lower:
        return "oldest_first"
    return None


def _item_start_year(item: Any, period_key: str) -> int | None:
    if not isinstance(item, dict):
        return None
    year = _start_year(item.get(period_key))
    if year is None and isinstance(item.get("roles"), list):
        role_years = [_start_year(r.get("period")) for r in item["roles"] if isinstance(r, dict)]
        known = [y for y in role_years if y is not None]
        year = min(known) if known else None
    return year


def _sort_by_start_year(items: list[Any], period_key: str, direction: str) -> list[Any]:
    """Stable sort by start year; entries without any year keep their relative order last."""

    def key(item: Any) -> tuple[int, int]:
        year = _item_start_year(item, period_key)
        if year is None:
            return (1, 0)
        return (0, year if direction == "oldest_first" else -year)

    return sorted(items, key=key)


def apply_ordering_instructions(
    data: dict[str, Any], template_schema: dict[str, Any]
) -> dict[str, Any]:
    """Enforce explicit chronological-order template instructions on career sections.

    The model follows ordering instructions inconsistently when roles are concurrent, so
    the order is applied deterministically after extraction.
    """
    fields_data = data.get("fields")
    if not isinstance(fields_data, dict):
        return data
    nested_fields = [
        f
        for f in template_schema.get("fields") or []
        if isinstance(f, dict) and f.get("kind") == "section_nested" and f.get("key")
    ]
    if not nested_fields:
        return data

    for inst in template_schema.get("instructions") or []:
        text = str(inst.get("text") or "") if isinstance(inst, dict) else ""
        direction = _ordering_direction(text)
        if direction is None:
            continue
        lower = text.lower()
        named = [f for f in nested_fields if str(f.get("label") or "").strip().lower() in lower]
        for field in named or nested_fields:
            companies = fields_data.get(field["key"])
            if not isinstance(companies, list):
                continue
            for company in companies:
                if isinstance(company, dict) and isinstance(company.get("roles"), list):
                    company["roles"] = _sort_by_start_year(company["roles"], "period", direction)
            fields_data[field["key"]] = _sort_by_start_year(companies, "company_period", direction)
    return data


async def _call_ai_paced(
    *,
    call_type: str,
    ai_client: Any,
    token_bucket: SlidingWindowTokenBucket | None,
    instructions: str,
    input_text: str,
    input_images: tuple[bytes, ...],
    schema: dict[str, Any],
    max_output_tokens: int,
    on_wait: Callable[[], Awaitable[None]] | None,
    on_resume: Callable[[], Awaitable[None]] | None,
) -> StructuredAIResult:
    estimated_in = estimate_input_tokens(instructions + "\n" + input_text, len(input_images))
    lease = None
    pacer_wait_ms = 0
    if token_bucket is not None:
        t_wait = time.monotonic()
        lease = await token_bucket.acquire(
            estimated_in + max_output_tokens,
            on_wait=on_wait,
            on_resume=on_resume,
        )
        pacer_wait_ms = int((time.monotonic() - t_wait) * 1000)

    try:
        if hasattr(ai_client, "generate_structured_with_usage"):
            result = await ai_client.generate_structured_with_usage(
                instructions=instructions,
                input_text=input_text,
                input_images=input_images,
                max_output_tokens=max_output_tokens,
                schema=schema,
            )
        else:
            data = await ai_client.generate_structured(
                instructions=instructions,
                input_text=input_text,
                schema=schema,
            )
            result = StructuredAIResult(data=data, total_tokens=estimated_in + 200)
    except Exception:
        if token_bucket is not None and lease is not None:
            await token_bucket.reconcile(lease, actual_tokens=0)
        raise

    actual = result.total_tokens if result.total_tokens is not None else estimated_in
    if token_bucket is not None and lease is not None:
        await token_bucket.reconcile(lease, actual_tokens=actual)

    logging.getLogger(__name__).info(
        "ai_call_completed",
        extra={
            "fields": {
                "event": "ai_call_completed",
                "call_type": call_type,
                "tokens_used": actual,
                "pacer_wait_ms": pacer_wait_ms,
                "retry_429_attempt": result.retry_429_attempts,
            }
        },
    )
    return result


async def classify_cv(
    payload: PdfPayload,
    *,
    ai_client: Any,
    token_bucket: SlidingWindowTokenBucket | None = None,
    on_wait: Callable[[], Awaitable[None]] | None = None,
    on_resume: Callable[[], Awaitable[None]] | None = None,
) -> CvClassificationResult:
    """Call 1: Lightweight CV + English classification using first ~2,000 chars or Page 1 only."""
    if payload.mode == "vision":
        slice_images = payload.page_images[:1]
        slice_text = f"Document filename: {payload.file_name}\nInspect Page 1 image."
    else:
        slice_images = ()
        slice_text = (
            f"Document filename: {payload.file_name}\n\n{payload.text[:CLASSIFY_TEXT_SLICE_CHARS]}"
        )

    model_name = getattr(ai_client, "model_name", None)
    max_tokens = classify_max_output_tokens(model_name)

    result = await _call_ai_paced(
        call_type="classify_cv",
        ai_client=ai_client,
        token_bucket=token_bucket,
        instructions=CLASSIFY_INSTRUCTIONS,
        input_text=slice_text,
        input_images=slice_images,
        schema=CLASSIFY_JSON_SCHEMA,
        max_output_tokens=max_tokens,
        on_wait=on_wait,
        on_resume=on_resume,
    )
    data = result.data
    return CvClassificationResult(
        is_cv=bool(data.get("is_cv", False)),
        is_english=bool(data.get("is_english", False)),
        reason=str(data.get("reason") or ""),
        total_tokens=result.total_tokens,
    )


def extract_output_ceiling(estimated_input_tokens: int, tpm_limit: int | None) -> int:
    """Largest output cap one request may reserve: Azure counts est_input + max_output
    against the deployment quota, so a single request must fit inside it."""
    quota = min(PROVISIONED_TPM_LIMIT, tpm_limit) if tpm_limit else PROVISIONED_TPM_LIMIT
    return max(
        EXTRACT_MIN_OUTPUT_TOKENS,
        min(EXTRACT_CEILING_OUTPUT_TOKENS, quota - estimated_input_tokens),
    )


def extract_max_output_tokens(payload: PdfPayload, *, ceiling: int) -> int:
    """Size the extraction output cap from the CV instead of a flat value.

    Extraction restates CV content, so output tracks the CV's own token count plus JSON
    overhead: short CVs reserve less TPM, dense multi-page CVs get room to finish.
    """
    if payload.mode == "vision":
        pages = max(1, len(payload.page_images))
        budget = EXTRACT_OUTPUT_HEADROOM_TOKENS + EXTRACT_VISION_OUTPUT_TOKENS_PER_PAGE * pages
    else:
        budget = estimate_input_tokens(payload.text) + EXTRACT_OUTPUT_HEADROOM_TOKENS
    return max(EXTRACT_MIN_OUTPUT_TOKENS, min(ceiling, budget))


async def extract_cv_fields(
    payload: PdfPayload,
    *,
    template_schema: dict[str, Any],
    ai_client: Any,
    token_bucket: SlidingWindowTokenBucket | None = None,
    on_wait: Callable[[], Awaitable[None]] | None = None,
    on_resume: Callable[[], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Call 2: Dynamic structured extraction matching TEMPLATE.schema + core headline fields."""
    schema = build_extraction_schema(template_schema)
    instructions = build_extraction_instructions(template_schema)

    if payload.mode == "vision":
        input_images = payload.page_images
        input_text = (
            f"Document filename: {payload.file_name}\n"
            "Extract CV fields from the attached page images."
        )
    else:
        input_images = ()
        input_text = f"Document filename: {payload.file_name}\n\n{payload.text}"

    estimated_in = estimate_input_tokens(instructions + "\n" + input_text, len(input_images))
    ceiling = extract_output_ceiling(
        estimated_in, token_bucket.tpm_limit if token_bucket is not None else None
    )
    max_tokens = extract_max_output_tokens(payload, ceiling=ceiling)
    while True:
        try:
            result = await _call_ai_paced(
                call_type="extract_cv",
                ai_client=ai_client,
                token_bucket=token_bucket,
                instructions=instructions,
                input_text=input_text,
                input_images=input_images,
                schema=schema,
                max_output_tokens=max_tokens,
                on_wait=on_wait,
                on_resume=on_resume,
            )
            return apply_ordering_instructions(result.data, template_schema)
        except json.JSONDecodeError:
            # Output truncated at the dynamic cap: retry once at the quota-bounded ceiling.
            if max_tokens >= ceiling:
                raise
            logging.getLogger(__name__).warning(
                "extract_output_truncated_retry max_output_tokens=%d ceiling=%d",
                max_tokens,
                ceiling,
            )
            max_tokens = ceiling
