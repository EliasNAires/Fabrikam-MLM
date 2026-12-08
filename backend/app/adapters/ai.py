import asyncio
import base64
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from openai import APIConnectionError, APIStatusError, AsyncOpenAI, RateLimitError

from app.config import Settings

_OUTLINE_LINE_RE = re.compile(r'^(?P<idx>[a-z0-9_]+)(?: \[(?P<meta>[^\]]+)\])?: "(?P<text>.*)"$')
_TABLE_CELL_RE = re.compile(r"^t(?P<t>\d+)_r(?P<r>\d+)_c(?P<c>\d+)$")

_CONTACT_HINTS = ("email", "e-mail", "phone", "mobile", "telephone", "address", "linkedin")
_OPTIONAL_HINTS = ("family", "marital", "hobbies", "interests", "nationality", "birth", "age")
_INSTRUCTION_HINTS = (
    "oldest",
    "chronological",
    "reverse chronological",
    "bold the",
    "in bold",
    "highlight the",
    "order",
    "maximum ",
    "only the last",
    "short description",
    "free text",
    "reporting line",
)
_ORDERING_HINTS = ("oldest", "chronological", "reverse", "order", "most recent")
_FORMATTING_HINTS = ("bold", "italic", "highlight", "underline")
_SECTION_NESTED_HINTS = ("career", "experience", "employment", "work history")
_SECTION_LIST_HINTS = ("education", "academic", "languages", "qualifications", "boards", "skills")

_SEMANTIC_SYNONYM_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"marital status", "family status", "civil status"}),
    frozenset({"education", "academic background", "academic qualifications", "qualifications"}),
    frozenset({"current position", "current role", "present role", "present position"}),
    frozenset({"mobile", "phone", "telephone", "mobile phone", "cell"}),
    frozenset({"comments", "consultant comments", "assessor comments", "notes"}),
    frozenset({"professional career", "career history", "work experience", "experience"}),
    frozenset({"email", "e-mail", "email address"}),
    frozenset({"location", "city", "residence", "address"}),
)


@dataclass(frozen=True)
class StructuredAIResult:
    data: dict[str, Any]
    total_tokens: int | None = None
    retry_429_attempts: int = 0


logger = logging.getLogger(__name__)


class AIClient(Protocol):
    async def generate_structured(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
    ) -> dict[str, Any]: ...


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower()).rstrip(":-–—.*").strip()


def _detect_date_format(text: str) -> str | None:
    if re.search(r"\b\d{1,2}\s+[A-Z][a-z]+\s+\d{4}\b", text):
        return "D MMMM YYYY"
    if re.search(r"\b[A-Z][a-z]+\s+\d{1,2},\s+\d{4}\b", text):
        return "MMMM D, YYYY"
    if re.search(r"\b[A-Z][a-z]+\s+\d{4}\b", text):
        return "MMMM YYYY"
    return None


def _mock_parse_outline(input_text: str) -> dict[str, Any]:
    """Deterministic local parser for MOCK_AI=true operating on a real DocxOutline."""
    parsed_lines: list[tuple[str, str, str]] = []
    for raw_line in input_text.splitlines():
        match = _OUTLINE_LINE_RE.match(raw_line.strip())
        if match:
            parsed_lines.append(
                (match.group("idx"), match.group("meta") or "", match.group("text"))
            )

    date_format: str | None = None
    cover_metadata: list[dict[str, Any]] = []
    fields: list[dict[str, Any]] = []
    instructions: list[dict[str, Any]] = []

    # Group table cells by (table_idx, row_idx) for two-column table detection
    table_rows: dict[tuple[int, int], list[tuple[int, str, str]]] = {}
    non_table_lines: list[tuple[str, str, str]] = []
    for idx, meta, text in parsed_lines:
        t_match = _TABLE_CELL_RE.match(idx)
        if t_match:
            key = (int(t_match.group("t")), int(t_match.group("r")))
            table_rows.setdefault(key, []).append((int(t_match.group("c")), idx, text))
        else:
            non_table_lines.append((idx, meta, text))

    fields_by_norm_kind: dict[tuple[str, str, str | None], dict[str, Any]] = {}

    def _classify_field(
        *,
        label: str,
        anchor: str,
        fill_pattern: str,
        label_anchor: str | None = None,
        placeholder: str | None = None,
        kind: str = "single",
        section: str | None = None,
        lock_override: str | None = None,
    ) -> None:
        norm_label = _norm(label)
        if not norm_label or norm_label in ("confidential", "fabrikam", "candidate report"):
            return
        target = {
            "anchor": anchor,
            "label_anchor": label_anchor,
            "fill_pattern": fill_pattern,
            "placeholder": placeholder,
        }
        if lock_override == "manual":
            lock: str | None = "manual"
            kind_label = "Filled in by hand"
            default_rule = "leave_blank"
        elif any(hint in norm_label for hint in _CONTACT_HINTS):
            lock = "contact"
            kind_label = "Contact detail"
            default_rule = "leave_blank"
        else:
            lock = None
            kind_label = {
                "single": "Single value",
                "list": "List",
                "section_list": "Section · list",
                "section_nested": "Section · nested list",
            }[kind]
            default_rule = (
                "remove_line" if any(h in norm_label for h in _OPTIONAL_HINTS) else "leave_blank"
            )
        group_key = (norm_label, kind, lock)
        existing = fields_by_norm_kind.get(group_key)
        if existing is not None:
            existing["targets"].append(target)
            return
        entry = {
            "label": label.rstrip(":").strip(),
            "kind": kind,
            "kind_label": kind_label,
            "section": section,
            "targets": [target],
            "extra_example_anchors": [],
            "lock": lock,
            "default_rule": default_rule,
        }
        fields_by_norm_kind[group_key] = entry
        fields.append(entry)

    # Process paragraphs / headers / footers
    current_section: str | None = None
    for idx, meta, text in non_table_lines:
        clean = text.replace("\\t", "\t").strip()
        lower = clean.lower()

        if date_format is None:
            detected = _detect_date_format(clean)
            if detected:
                date_format = detected

        # Manual bracketed slots
        if "[" in clean and "]" in clean:
            bracket_match = re.search(r"\[([^\]]+)\]", clean)
            bracket_inner = bracket_match.group(1) if bracket_match else ""
            lower_inner = bracket_inner.lower()
            if any(w in lower_inner for w in ("comment", "note", "write your")):
                _classify_field(
                    label="Comments",
                    anchor=idx,
                    fill_pattern="whole_line",
                    placeholder=clean,
                    section="Comments",
                    lock_override="manual",
                )
                continue
            if any(w in lower_inner for w in ("client", "hiring company", "company")):
                cover_metadata.append(
                    {
                        "kind": "hiring_company",
                        "label": "Hiring Company",
                        "anchor": idx,
                        "fill_pattern": "inline",
                        "placeholder": f"[{bracket_inner}]",
                    }
                )
                continue
            if any(w in lower_inner for w in ("job title", "position", "role")):
                cover_metadata.append(
                    {
                        "kind": "job_title",
                        "label": "Job Title",
                        "anchor": idx,
                        "fill_pattern": "inline",
                        "placeholder": f"[{bracket_inner}]",
                    }
                )
                continue

        # Generator instructions
        if any(hint in lower for hint in _INSTRUCTION_HINTS):
            if any(h in lower for h in _ORDERING_HINTS):
                inst_type = "ordering"
            elif any(h in lower for h in _FORMATTING_HINTS):
                inst_type = "formatting"
            else:
                inst_type = "content_guidance"
            instructions.append(
                {
                    "text": clean,
                    "type": inst_type,
                    "scope": current_section,
                    "anchors": [idx],
                }
            )
            continue

        # Label + value lines ("Label:\t..." or "Label: value")
        if "\t" in clean or ":" in clean:
            sep = "\t" if "\t" in clean else ":"
            raw_label, _sep, raw_val = clean.partition(sep)
            label = raw_label.rstrip(":").strip()
            norm_label = _norm(label)
            if norm_label == "prepared by":
                cover_metadata.append(
                    {
                        "kind": "prepared_by",
                        "label": label,
                        "anchor": idx,
                        "fill_pattern": "label_value",
                        "placeholder": None,
                    }
                )
                continue
            if norm_label == "date":
                if date_format is None:
                    date_format = _detect_date_format(raw_val)
                cover_metadata.append(
                    {
                        "kind": "date",
                        "label": label,
                        "anchor": idx,
                        "fill_pattern": "label_value",
                        "placeholder": None,
                    }
                )
                continue
            if norm_label in ("position", "job title"):
                cover_metadata.append(
                    {
                        "kind": "job_title",
                        "label": label,
                        "anchor": idx,
                        "fill_pattern": "label_value",
                        "placeholder": None,
                    }
                )
                continue
            if norm_label in ("client", "hiring company", "company"):
                cover_metadata.append(
                    {
                        "kind": "hiring_company",
                        "label": label,
                        "anchor": idx,
                        "fill_pattern": "label_value",
                        "placeholder": None,
                    }
                )
                continue
            if label and len(label) <= 60:
                _classify_field(
                    label=label,
                    anchor=idx,
                    fill_pattern="label_value",
                    section=current_section,
                )
                continue

        # Section headings
        if any(h in lower for h in _SECTION_NESTED_HINTS) and len(clean) <= 50:
            current_section = clean
            _classify_field(
                label=clean,
                anchor=idx,
                fill_pattern="whole_line",
                kind="section_nested",
                section=clean,
            )
            continue
        if any(h in lower for h in _SECTION_LIST_HINTS) and len(clean) <= 50:
            current_section = clean
            _classify_field(
                label=clean,
                anchor=idx,
                fill_pattern="whole_line",
                kind="section_list",
                section=clean,
            )
            continue

        # Whole-line candidate name placeholder
        if _norm(clean) in ("candidate name", "full name"):
            _classify_field(label=clean, anchor=idx, fill_pattern="whole_line")

    # Process two-column table rows
    for (_t_idx, _r_idx), cells in sorted(table_rows.items()):
        cells.sort(key=lambda item: item[0])
        if len(cells) >= 2:
            left_text = cells[0][2].strip()
            left_idx = cells[0][1]
            right_idx = cells[1][1]
            if left_text and len(left_text) <= 60:
                _classify_field(
                    label=left_text,
                    anchor=right_idx,
                    label_anchor=left_idx,
                    fill_pattern="table_cell",
                )

    return {
        "date_format": date_format,
        "cover_metadata": cover_metadata,
        "fields": fields,
        "instructions": instructions,
    }


def _mock_match_fields(input_text: str) -> dict[str, Any]:
    """Deterministic semantic matcher for MOCK_AI=true."""
    payload = json.loads(input_text)
    unmatched = payload.get("unmatched_draft_fields", [])
    unclaimed = payload.get("unclaimed_active_fields", [])

    claimed_keys: set[str] = set()
    matches: list[dict[str, Any]] = []

    for draft_item in unmatched:
        draft_label = str(draft_item.get("label", ""))
        draft_norm = _norm(draft_label)
        matched_key: str | None = None

        for group in _SEMANTIC_SYNONYM_GROUPS:
            if draft_norm in group:
                for active in unclaimed:
                    if active["key"] in claimed_keys:
                        continue
                    if _norm(str(active["label"])) in group:
                        matched_key = str(active["key"])
                        claimed_keys.add(matched_key)
                        break
            if matched_key is not None:
                break

        matches.append(
            {
                "draft_key": str(draft_item.get("draft_key") or ""),
                "draft_label": draft_label,
                "matched_active_key": matched_key,
            }
        )

    return {"matches": matches}


def _extract_mock_name(input_text: str) -> str:
    """Derive a plausible full name from synthetic CV text or filename header."""
    lines = [line.strip() for line in input_text.splitlines() if line.strip()]
    file_name = ""
    body_lines: list[str] = []
    for line in lines:
        if line.startswith("Document filename:"):
            file_name = line.partition(":")[2].strip()
        else:
            body_lines.append(line)

    for line in body_lines[:5]:
        # Collapse single-letter PDF kerning like "H e n r i k   D a h l"
        if re.fullmatch(r"(?:[A-Za-z]\s+){3,}[A-Za-z]", line):
            collapsed = re.sub(r"\s{2,}", " | ", line)
            collapsed = re.sub(r"\s+", "", collapsed).replace("|", " ")
            return collapsed.strip()
        if (
            len(line) <= 50
            and ":" not in line
            and "@" not in line
            and not any(ch.isdigit() for ch in line)
            and 2 <= len(line.split()) <= 4
        ):
            return line

    if file_name:
        stem = re.sub(r"\.pdf$", "", file_name, flags=re.IGNORECASE)
        tokens = [
            tok.capitalize()
            for tok in re.split(r"[_\-\s]+", stem)
            if tok
            and tok.isalpha()
            and tok.lower()
            not in {
                "cv",
                "resume",
                "scanned",
                "final",
                "missing",
                "contact",
                "rate",
                "limit",
                "candidate",
                "synthetic",
                "cover",
                "letter",
                "non",
                "english",
                "german",
            }
        ]
        if len(tokens) >= 2:
            return " ".join(tokens[:2])
        if tokens:
            return f"{tokens[0]} Candidate"

    return "Synthetic Candidate"


def _mock_classify_cv(input_text: str) -> dict[str, Any]:
    lower = input_text.lower()
    if "cover_letter" in lower or "cover letter" in lower or "dear hiring" in lower:
        return {
            "is_cv": False,
            "is_english": True,
            "reason": "Document appears to be a cover letter, not a CV.",
        }
    if any(tok in lower for tok in ("non_english", "non-english", "german", "lebenslauf")):
        return {
            "is_cv": True,
            "is_english": False,
            "reason": "Main prose is not written in English.",
        }
    return {"is_cv": True, "is_english": True, "reason": "Valid English CV."}


def _mock_extract_cv(
    input_text: str,
    instructions: str,
    schema: dict[str, Any],
) -> dict[str, Any]:
    lower = input_text.lower()
    full_name = _extract_mock_name(input_text)
    slug = re.sub(r"[^a-z0-9]+", ".", full_name.lower()).strip(".") or "candidate"

    email_match = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", input_text)
    email = email_match.group(0) if email_match else f"{slug}@example.test"

    missing_contact = "missing_contact" in lower
    phone_match = re.search(r"\+?\d[\d\s\-()]{7,}\d", input_text)
    mobile = (
        None
        if missing_contact
        else (phone_match.group(0).strip() if phone_match else "+46 70 555 0100")
    )

    current_role: str | None = "Chief Operating Officer"
    current_company: str | None = "Northwind Industrial"
    for line in input_text.splitlines():
        role_match = re.search(
            r"\b((?:Chief|VP|SVP|Director|Head|Managing|Principal|Senior)[^,\n]{1,40})\s+at\s+([A-Z][^\n,]{1,40})",
            line,
        )
        if role_match:
            current_role = role_match.group(1).strip()
            current_company = role_match.group(2).strip()
            break

    allow_bold = "is_primary" in instructions and "bold" in instructions.lower()
    field_props: dict[str, Any] = (
        schema.get("properties", {}).get("fields", {}).get("properties", {})
    )
    extracted_fields: dict[str, Any] = {}

    for key, spec in field_props.items():
        key_lower = key.lower()
        spec_type = spec.get("type")
        if spec_type == "array":
            item_spec = spec.get("items", {})
            item_type = item_spec.get("type")
            if item_type == "string":
                if "language" in key_lower:
                    extracted_fields[key] = ["English (Fluent)", "Swedish (Native)"]
                else:
                    extracted_fields[key] = ["Executive leadership", "P&L management"]
            elif "roles" in item_spec.get("properties", {}):
                extracted_fields[key] = [
                    {
                        "company": current_company or "Northwind Industrial",
                        "company_period": "2020 – Present",
                        "company_description": "European industrial group.",
                        "roles": [
                            {
                                "period": "2022 – Present",
                                "title": current_role or "Chief Operating Officer",
                                "highlights": [
                                    "Led multi-site European operations across 6 countries.",
                                    "Delivered 18% EBITDA improvement over three years.",
                                ],
                            },
                            {
                                "period": "2020 – 2022",
                                "title": "VP Operations",
                                "highlights": [
                                    "Integrated two regional manufacturing plants.",
                                ],
                            },
                        ],
                    }
                ]
            else:
                optional_section = any(tok in key_lower for tok in ("board", "course", "other"))
                if optional_section and "omit_optional" in lower:
                    extracted_fields[key] = []
                else:
                    extracted_fields[key] = [
                        {
                            "period": "2008 – 2010",
                            "title": "MSc Industrial Engineering",
                            "details": "Technical University",
                            "is_primary": allow_bold,
                        },
                        {
                            "period": "2004 – 2008",
                            "title": "BSc Mechanical Engineering",
                            "details": "Nordic Institute",
                            "is_primary": False,
                        },
                    ]
        else:
            if "name" in key_lower:
                extracted_fields[key] = full_name
            elif "email" in key_lower or "e_mail" in key_lower:
                extracted_fields[key] = email
            elif any(tok in key_lower for tok in ("mobile", "phone", "telephone", "cell")):
                extracted_fields[key] = mobile
            elif "address" in key_lower or "location" in key_lower or "city" in key_lower:
                extracted_fields[key] = None if missing_contact else "Stockholm, Sweden"
            elif "position" in key_lower or "role" in key_lower:
                extracted_fields[key] = current_role
            elif "company" in key_lower:
                extracted_fields[key] = current_company
            elif any(tok in key_lower for tok in ("marital", "family", "hobbies", "interests")):
                extracted_fields[key] = None
            elif "birth" in key_lower or "age" in key_lower:
                extracted_fields[key] = None if "omit_optional" in lower else "1981"
            elif "nationality" in key_lower:
                extracted_fields[key] = "Swedish"
            else:
                extracted_fields[key] = f"Extracted {key.replace('_', ' ')}"

    return {
        "full_name": full_name,
        "current_role": current_role,
        "current_company": current_company,
        "fields": extracted_fields,
    }


class MockAIClient:
    """Local mock AI adapter to avoid burning the 10,000 TPM Azure OpenAI quota."""

    def __init__(
        self,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rate_limit_delay: float = 0.0,
    ) -> None:
        self._sleep = sleep
        self._rate_limit_delay = rate_limit_delay
        self._rate_limited_keys: set[str] = set()
        self.simulated_rate_limits = 0

    @property
    def model_name(self) -> str:
        return "mock-gpt-5.1"

    async def generate_structured_with_usage(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
        input_images: tuple[bytes, ...] = (),
        max_output_tokens: int | None = None,
    ) -> StructuredAIResult:
        del input_images, max_output_tokens
        title = str(schema.get("title") or "")
        rate_key = f"{title}:{input_text[:120]}"

        for attempt in range(3):
            try:
                if (
                    "rate_limit" in input_text.lower()
                    and title in ("CvClassificationResult", "CandidateExtractionResult")
                    and rate_key not in self._rate_limited_keys
                ):
                    self._rate_limited_keys.add(rate_key)
                    self.simulated_rate_limits += 1
                    req = httpx.Request("POST", "https://mock.local/openai/v1/responses")
                    resp = httpx.Response(
                        429,
                        headers={"retry-after": str(self._rate_limit_delay)},
                        request=req,
                    )
                    raise RateLimitError("Simulated HTTP 429 rate limit", response=resp, body=None)
                break
            except RateLimitError as exc:
                if attempt + 1 >= 3:
                    raise
                delay = _retry_delay_seconds(exc, attempt)
                if delay > 0:
                    await self._sleep(delay)

        if title == "TemplateParseResult":
            data = _mock_parse_outline(input_text)
        elif title == "TemplateFieldMatches":
            data = _mock_match_fields(input_text)
        elif title == "CvClassificationResult":
            data = _mock_classify_cv(input_text)
        elif title == "CandidateExtractionResult":
            data = _mock_extract_cv(input_text, instructions, schema)
        else:
            data = {"mock": True}

        est_tokens = max(50, (len(input_text) + len(json.dumps(data))) // 4)
        return StructuredAIResult(data=data, total_tokens=est_tokens)

    async def generate_structured(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
        input_images: tuple[bytes, ...] = (),
        max_output_tokens: int | None = None,
    ) -> dict[str, Any]:
        result = await self.generate_structured_with_usage(
            instructions=instructions,
            input_text=input_text,
            schema=schema,
            input_images=input_images,
            max_output_tokens=max_output_tokens,
        )
        return result.data


def _retry_delay_seconds(exc: Exception, attempt: int) -> float:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is not None:
        raw_retry_ms = headers.get("retry-after-ms")
        if raw_retry_ms is not None:
            try:
                parsed_ms = float(raw_retry_ms)
                if parsed_ms >= 0:
                    return parsed_ms / 1000.0
            except ValueError:
                pass
        raw_retry = headers.get("retry-after")
        if raw_retry is not None:
            try:
                parsed = float(raw_retry)
                if parsed >= 0:
                    return parsed
            except ValueError:
                pass
    return float(2**attempt)


class AzureOpenAIClient:
    """Server-side Azure OpenAI /responses client (always sends store=False)."""

    def __init__(
        self,
        settings: Settings,
        *,
        max_attempts: int = 3,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        ai_cfg = settings.active_ai_config()
        self._deployment = ai_cfg.model
        self._tpm_limit = ai_cfg.tpm_limit
        self._max_attempts = max_attempts
        self._sleep = sleep
        self._client = AsyncOpenAI(
            base_url=ai_cfg.base_url,
            api_key=ai_cfg.api_key,
            max_retries=0,
        )

    @property
    def model_name(self) -> str:
        return self._deployment

    async def generate_structured_with_usage(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
        input_images: tuple[bytes, ...] = (),
        max_output_tokens: int | None = None,
    ) -> StructuredAIResult:
        schema_name = str(schema.get("title") or "StructuredOutput")
        if input_images:
            content: list[dict[str, Any]] = []
            if input_text:
                content.append({"type": "input_text", "text": input_text})
            for img_bytes in input_images:
                encoded = base64.b64encode(img_bytes).decode("ascii")
                content.append(
                    {
                        "type": "input_image",
                        "image_url": f"data:image/png;base64,{encoded}",
                    }
                )
            input_payload: Any = [{"role": "user", "content": content}]
        else:
            input_payload = input_text

        request_kwargs: dict[str, Any] = {
            "model": self._deployment,
            "instructions": instructions,
            "input": input_payload,
            "store": False,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": schema_name,
                    "schema": schema,
                    "strict": True,
                }
            },
        }
        if max_output_tokens is not None:
            request_kwargs["max_output_tokens"] = max_output_tokens

        retry_429_attempts = 0
        for attempt in range(self._max_attempts):
            try:
                response = await self._client.responses.create(**request_kwargs)
                usage = getattr(response, "usage", None)
                total_tokens = getattr(usage, "total_tokens", None) if usage is not None else None
                return StructuredAIResult(
                    data=json.loads(response.output_text),
                    total_tokens=int(total_tokens) if isinstance(total_tokens, int) else None,
                    retry_429_attempts=retry_429_attempts,
                )
            except RateLimitError as exc:
                if attempt + 1 >= self._max_attempts:
                    raise
                retry_429_attempts += 1
                delay = _retry_delay_seconds(exc, attempt)
                logger.warning(
                    "ai_rate_limit_retry",
                    extra={
                        "fields": {
                            "event": "ai_rate_limit_retry",
                            "call_type": schema_name,
                            "retry_429_attempt": retry_429_attempts,
                            "retry_delay_s": round(delay, 3),
                        }
                    },
                )
                await self._sleep(delay)
            except APIConnectionError as exc:
                if attempt + 1 >= self._max_attempts:
                    raise
                await self._sleep(_retry_delay_seconds(exc, attempt))
            except APIStatusError as exc:
                if exc.status_code < 500 or attempt + 1 >= self._max_attempts:
                    raise
                await self._sleep(_retry_delay_seconds(exc, attempt))

        raise RuntimeError("Azure OpenAI structured request exhausted retries.")

    async def generate_structured(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
        input_images: tuple[bytes, ...] = (),
        max_output_tokens: int | None = None,
    ) -> dict[str, Any]:
        result = await self.generate_structured_with_usage(
            instructions=instructions,
            input_text=input_text,
            schema=schema,
            input_images=input_images,
            max_output_tokens=max_output_tokens,
        )
        return result.data


def create_ai_client(settings: Settings) -> AIClient:
    if settings.mock_ai:
        return MockAIClient()
    return AzureOpenAIClient(settings)
