import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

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
    "highlight the",
    "order",
    "maximum ",
)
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

    fields_by_norm_kind: dict[tuple[str, str], dict[str, Any]] = {}

    def _classify_field(
        *,
        label: str,
        anchor: str,
        fill_pattern: str,
        label_anchor: str | None = None,
        placeholder: str | None = None,
        kind: str = "single",
        section: str | None = None,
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
        existing = fields_by_norm_kind.get((norm_label, kind))
        if existing is not None:
            existing["targets"].append(target)
            return
        if any(hint in norm_label for hint in _CONTACT_HINTS):
            lock: str | None = "contact"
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
        fields_by_norm_kind[(norm_label, kind)] = entry
        fields.append(entry)

    # Process paragraphs / headers / footers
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
                fields.append(
                    {
                        "label": "Comments",
                        "kind": "single",
                        "kind_label": "Filled in by hand",
                        "section": "Comments",
                        "targets": [
                            {
                                "anchor": idx,
                                "label_anchor": None,
                                "fill_pattern": "whole_line",
                                "placeholder": clean,
                            }
                        ],
                        "extra_example_anchors": [],
                        "lock": "manual",
                        "default_rule": "leave_blank",
                    }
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
            instructions.append({"text": clean, "anchors": [idx]})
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
                    date_format = _detect_date_format(raw_val) or "D MMMM YYYY"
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
                _classify_field(label=label, anchor=idx, fill_pattern="label_value")
                continue

        # Section headings
        if any(h in lower for h in _SECTION_NESTED_HINTS) and len(clean) <= 50:
            _classify_field(
                label=clean,
                anchor=idx,
                fill_pattern="whole_line",
                kind="section_nested",
                section=clean,
            )
            continue
        if any(h in lower for h in _SECTION_LIST_HINTS) and len(clean) <= 50:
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


class MockAIClient:
    """Local mock AI adapter to avoid burning the 10,000 TPM Azure OpenAI quota."""

    async def generate_structured(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
    ) -> dict[str, Any]:
        title = schema.get("title")
        if title == "TemplateParseResult":
            return _mock_parse_outline(input_text)
        if title == "TemplateFieldMatches":
            return _mock_match_fields(input_text)
        return {"mock": True}


def _retry_delay_seconds(exc: Exception, attempt: int) -> float:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is not None:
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

    async def generate_structured(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
    ) -> dict[str, Any]:
        schema_name = str(schema.get("title") or "StructuredOutput")
        for attempt in range(self._max_attempts):
            try:
                response = await self._client.responses.create(
                    model=self._deployment,
                    instructions=instructions,
                    input=input_text,
                    store=False,
                    text={
                        "format": {
                            "type": "json_schema",
                            "name": schema_name,
                            "schema": schema,
                            "strict": True,
                        }
                    },
                )
                return json.loads(response.output_text)
            except RateLimitError as exc:
                if attempt + 1 >= self._max_attempts:
                    raise
                await self._sleep(_retry_delay_seconds(exc, attempt))
            except APIConnectionError as exc:
                if attempt + 1 >= self._max_attempts:
                    raise
                await self._sleep(_retry_delay_seconds(exc, attempt))
            except APIStatusError as exc:
                if exc.status_code < 500 or attempt + 1 >= self._max_attempts:
                    raise
                await self._sleep(_retry_delay_seconds(exc, attempt))

        raise RuntimeError("Azure OpenAI structured request exhausted retries.")


def create_ai_client(settings: Settings) -> AIClient:
    if settings.mock_ai:
        return MockAIClient()
    return AzureOpenAIClient(settings)
