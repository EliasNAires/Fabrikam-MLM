import asyncio
import json
import logging
import re
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from app.adapters.ai import AIClient
from app.services.docx_outline import DocxOutline, TemplateParseError, extract_docx_outline
from app.services.template_drafts import (
    DEFAULT_DRAFT_TTL_SECONDS,
    DraftExpiredError,
    DraftForbiddenError,
    DraftNotFoundError,
    DraftStore,
    StoredDraft,
)

logger = logging.getLogger(__name__)

__all__ = [
    "ActiveFieldOption",
    "AnchorTarget",
    "ConfirmFieldInput",
    "ConfirmTemplateInput",
    "CoverMetadataAnchor",
    "DEFAULT_DRAFT_TTL_SECONDS",
    "DraftExpiredError",
    "DraftFieldItem",
    "DraftForbiddenError",
    "DraftInstruction",
    "DraftNotFoundError",
    "DraftStore",
    "FIELD_MATCH_INSTRUCTIONS",
    "FIELD_MATCH_JSON_SCHEMA",
    "FieldKind",
    "FieldLock",
    "FillPattern",
    "InstructionScope",
    "InstructionType",
    "MatchKind",
    "MissingRule",
    "ParsedTemplateDraft",
    "RevisionFieldInput",
    "RevisionInstructionInput",
    "StoredDraft",
    "TEMPLATE_PARSE_INSTRUCTIONS",
    "TEMPLATE_PARSE_JSON_SCHEMA",
    "TemplateRevisionInput",
    "TemplateValidationError",
    "build_template_revision_schema",
    "finalize_template_schema",
    "infer_instruction_type",
    "normalize_label",
    "normalize_stored_instruction",
    "parse_and_match_template",
    "rebase_draft_against_active",
    "slugify_key",
]

FieldKind = Literal["single", "list", "section_list", "section_nested"]
FieldLock = Literal["contact", "manual"] | None
MissingRule = Literal["leave_blank", "remove_line"]
MatchKind = Literal["same_label", "suggested", "new"]
FillPattern = Literal["whole_line", "label_value", "inline", "table_cell"]
InstructionType = Literal["formatting", "ordering", "content_guidance"]
CoverMetadataKind = Literal[
    "candidate_name", "job_title", "hiring_company", "date", "prepared_by"
]


class TemplateValidationError(Exception):
    """Raised when a Manager confirmation payload violates template schema guardrails."""


TEMPLATE_PARSE_INSTRUCTIONS = """\
You are parsing an unseen, human-written executive search candidate report Word (.docx)
template. You are given a numbered XML outline of headers (h0_p0), footers (f0_p0),
body paragraphs (p0, p1, ...), and table cells (t0_r0_c0, ...).

Classify outline elements into five buckets:
1. Untouched boilerplate (firm name, logos, "Candidate Report", "PRIVATE & CONFIDENTIAL",
   static disclaimers, static footers) -> OMIT completely.
2. Cover / header metadata -> put in cover_metadata (emit ONE entry per occurrence when
   a cover/header token repeats across header, cover page, and confidentiality notice):
   - "candidate_name": candidate name placeholder on the cover page AND/OR page header
     (e.g., example name "Anna Lindqvist" or "Candidate Name" in both header and cover).
     Any person placeholder such as "[Candidate]", "[Subject]", "[Name]", "Candidate:
     [Subject]" is candidate_name, never a field. A document title line is boilerplate.
   - "job_title": open role title on the cover (e.g., "Chief Executive Officer" or
     inline "For the position of Job Title").
   - "hiring_company": client/company name on the cover AND inline inside any
     confidentiality notice (e.g., "Trey Research", "Client", or "[Client Name]"). Always
     set placeholder to the exact substring to replace when fill_pattern is "inline".
   - "date": report date on the cover (e.g., "March 2025" or "Date"). Detect date_format
     only when an example date is shown (e.g., "MMMM YYYY" for "March 2025",
     "D MMMM YYYY" for "2 November 2026"); otherwise set date_format to null.
   - "prepared_by": ONLY an explicit "Prepared by: ..." / consultant email line.
3. CV fields -> put in fields:
   - Use the EXACT visible field label from the document (without trailing colon), NEVER
     prefixed with the section name (put the section heading in `section` instead).
   - Every field carries `targets`: a non-empty list of XML placement targets
     (`{anchor, label_anchor, fill_pattern, placeholder}`) for every place in the document
     where that logical field's value should be written.
   - For sections made of individual labeled fields (e.g., Personal Details with Name,
     Address, Mobile, Email, or Current (Latest) Position with Position, Company): emit
     ONLY the individual scalar fields (`kind: "single"`, one field per distinct label);
     do NOT emit a field for the section heading itself and NEVER combine two different
     labeled fields (such as Position and Company) into one field's `targets`.
   - Use `kind: "list"` (not "single") for a labeled field that naturally holds several
     short values, even when the template shows one line or a single example value
     (e.g., Languages, Skills, Core Competencies, Interests); a section whose body is one
     comma-separated example line is such a `list` field and must still be emitted.
     Singular personal details stay `kind: "single"`
     (e.g., Nationality, Marital status, Year of birth, Address).
   - MULTI-ANCHOR GROUPING: Put multiple entries in `targets` ONLY when the EXACT SAME
     logical CV field (same value) appears in multiple places in the document (e.g., Email
     or Current Position repeated in both a summary block and a Personal Details table).
     Emit ONE field entry with ALL of its XML placements in `targets` — NEVER emit duplicate
     field entries and NEVER drop secondary occurrences. Keep genuinely distinct attributes
     separate even if they share a generic label across sections (e.g., "Dates" in Education
     vs. "Dates" in Career).
   - For repeating sections (e.g., Education, Courses, Board Memberships, Other,
     Professional Career): emit EXACTLY ONE field per section using the section heading
     as `label` (`kind: "section_list"` for flat repeating items, `kind: "section_nested"`
     for company -> multiple roles blocks; ANY work-history section, whatever its heading
     (Experience, Career, Employment, Work History), whose prototype shows an employer line
     plus role/period lines is section_nested). Set `targets[0].anchor` to the first prototype
     entry row and list ALL remaining example/placeholder rows of that section in
     `extra_example_anchors` so the renderer deletes them. For section_nested this means
     EVERY example paragraph under the section after the prototype (company description,
     role lines, and bullet highlights), up to the next section heading.
     NEVER emit separate Role 1 / Role 2 / Entry fields.
   - Inside each target, use `fill_pattern`: "table_cell" ONLY for `tN_rN_cN` table cells
     (never for `pN` paragraphs); "label_value" for `Label:\\t` or `Label: value` paragraphs;
     "inline" for substring replacement (with `placeholder` set to the exact substring);
     "whole_line" for full-paragraph replacement.
   - Set `lock: "contact"` ONLY on contact fields (Address, Mobile, Phone, Email,
     LinkedIn); never on Name or section fields. Set `default_rule: "leave_blank"` for
     core/contact fields and `"remove_line"` for optional personal details (Year of birth,
     Marital/Family status, Nationality, Languages, Interests, optional sections such as
     Board Memberships, Core Competencies / Skills, or Other). Only Education and
     Professional Career / Experience are mandatory sections and always use `"leave_blank"`.
4. Manual hand-filled slots (e.g., "[Write your comments on the candidate here.]" or
   empty Comments section meant for the consultant to fill in Word) -> emit ONE field
   with `lock: "manual"`, `kind: "single"`, `kind_label: "Filled in by hand"`,
   `default_rule: "leave_blank"`, and `targets` containing each slot anchor with
   `placeholder` set to the verbatim placeholder text. `lock: "manual"` is ONLY for
   consultant commentary/assessment slots; any labeled field whose value can come from a
   CV (e.g., Nationality, Marital status, Year of birth) is a CV field, never manual.
5. Generator instructions -> ALL explicit editorial notes telling whoever fills the report
   how to format, order, or scope candidate content:
   - `type: "formatting"`: visual emphasis/styling rules (e.g., "most important education in bold",
     "(bold)").
   - `type: "ordering"`: sorting rules (e.g., "in chronological order", "oldest to most recent").
   - `type: "content_guidance"`: inline content-scoping notes (e.g., "Only the last 10 years",
     "Short description of company", "Free text, including reporting line, achievements, etc.").
   - Set `scope` to the target section label (e.g., "Education"), `"Section › Field"` when
     narrower, or `null` if it applies to the whole report.
   - Record their exact anchor indices so the renderer strips them from reports. NEVER classify
     legal/confidentiality disclaimers or manual consultant commentary placeholders
     ("[Write your comments on the candidate here.]") as generator instructions.

Return strictly valid JSON matching the schema. Never invent anchors not in the outline."""

TEMPLATE_PARSE_JSON_SCHEMA: dict[str, Any] = {
    "title": "TemplateParseResult",
    "type": "object",
    "additionalProperties": False,
    "required": ["date_format", "cover_metadata", "fields", "instructions"],
    "properties": {
        "date_format": {"type": ["string", "null"]},
        "cover_metadata": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind", "label", "anchor", "fill_pattern", "placeholder"],
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": [
                            "candidate_name",
                            "job_title",
                            "hiring_company",
                            "date",
                            "prepared_by",
                        ],
                    },
                    "label": {"type": "string"},
                    "anchor": {"type": "string"},
                    "fill_pattern": {
                        "type": "string",
                        "enum": ["whole_line", "label_value", "inline", "table_cell"],
                    },
                    "placeholder": {"type": ["string", "null"]},
                },
            },
        },
        "fields": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "label",
                    "kind",
                    "kind_label",
                    "section",
                    "targets",
                    "extra_example_anchors",
                    "lock",
                    "default_rule",
                ],
                "properties": {
                    "label": {"type": "string"},
                    "kind": {
                        "type": "string",
                        "enum": ["single", "list", "section_list", "section_nested"],
                    },
                    "kind_label": {"type": "string"},
                    "section": {"type": ["string", "null"]},
                    "targets": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": [
                                "anchor",
                                "label_anchor",
                                "fill_pattern",
                                "placeholder",
                            ],
                            "properties": {
                                "anchor": {"type": "string"},
                                "label_anchor": {"type": ["string", "null"]},
                                "fill_pattern": {
                                    "type": "string",
                                    "enum": [
                                        "whole_line",
                                        "label_value",
                                        "inline",
                                        "table_cell",
                                    ],
                                },
                                "placeholder": {"type": ["string", "null"]},
                            },
                        },
                    },
                    "extra_example_anchors": {"type": "array", "items": {"type": "string"}},
                    "lock": {"type": ["string", "null"], "enum": ["contact", "manual", None]},
                    "default_rule": {"type": "string", "enum": ["leave_blank", "remove_line"]},
                },
            },
        },
        "instructions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["text", "type", "scope", "anchors"],
                "properties": {
                    "text": {"type": "string"},
                    "type": {
                        "type": "string",
                        "enum": ["formatting", "ordering", "content_guidance"],
                    },
                    "scope": {"type": ["string", "null"]},
                    "anchors": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
    },
}

FIELD_MATCH_INSTRUCTIONS = """\
Match each unmatched CV field from a newly uploaded Word template to at most one unclaimed
CV field from the currently Active template when they represent the same candidate attribute
(for example, "Family status" matches "Marital status", "Academic background" matches
"Education", "Current role" matches "Current position").

Rules:
- Match by draft_key (echo each draft_key back with its matched_active_key).
- Each active field key may be matched to at most ONE draft field (strict 1:1 matching).
- If a draft field has no clear semantic equivalent among the unclaimed active fields,
  return null for matched_active_key.
- Return strictly valid JSON matching the schema."""

FIELD_MATCH_JSON_SCHEMA: dict[str, Any] = {
    "title": "TemplateFieldMatches",
    "type": "object",
    "additionalProperties": False,
    "required": ["matches"],
    "properties": {
        "matches": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["draft_key", "draft_label", "matched_active_key"],
                "properties": {
                    "draft_key": {"type": "string"},
                    "draft_label": {"type": "string"},
                    "matched_active_key": {"type": ["string", "null"]},
                },
            },
        }
    },
}


@dataclass(frozen=True)
class CoverMetadataAnchor:
    kind: CoverMetadataKind
    label: str
    anchor: str
    fill_pattern: FillPattern
    placeholder: str | None = None

    def to_schema_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "label": self.label,
            "anchor": self.anchor,
            "fill_pattern": self.fill_pattern,
            "placeholder": self.placeholder,
        }


@dataclass(frozen=True)
class InstructionScope:
    section_key: str | None = None
    field_key: str | None = None
    label: str | None = None

    def to_schema_dict(self) -> dict[str, Any]:
        return {
            "section_key": self.section_key,
            "field_key": self.field_key,
            "label": self.label,
        }


@dataclass(frozen=True)
class DraftInstruction:
    id: str
    text: str
    anchors: tuple[str, ...]
    type: InstructionType = "content_guidance"
    scope: InstructionScope = field(default_factory=InstructionScope)
    dismissed: bool = False

    def to_schema_dict(self, *, dismissed: bool | None = None) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "scope": self.scope.to_schema_dict(),
            "text": self.text,
            "anchors": list(self.anchors),
            "dismissed": self.dismissed if dismissed is None else dismissed,
        }


@dataclass(frozen=True)
class ActiveFieldOption:
    key: str
    label: str
    rule: MissingRule
    lock: FieldLock = None


@dataclass(frozen=True)
class AnchorTarget:
    anchor: str
    label_anchor: str | None
    fill_pattern: FillPattern
    placeholder: str | None = None

    def to_schema_dict(self) -> dict[str, Any]:
        return {
            "anchor": self.anchor,
            "label_anchor": self.label_anchor,
            "fill_pattern": self.fill_pattern,
            "placeholder": self.placeholder,
        }


@dataclass(frozen=True)
class DraftFieldItem:
    key: str
    label: str
    kind: FieldKind
    kind_label: str
    section: str | None
    targets: tuple[AnchorTarget, ...]
    extra_example_anchors: tuple[str, ...]
    lock: FieldLock
    matched_key: str | None
    match_kind: MatchKind
    rule: MissingRule
    default_rule: MissingRule | None = None

    @property
    def placeholder(self) -> str | None:
        for target in self.targets:
            if target.placeholder is not None:
                return target.placeholder
        return None

    @property
    def target_count(self) -> int:
        return len(self.targets)


@dataclass(frozen=True)
class ParsedTemplateDraft:
    file_name: str
    date_format: str | None
    cover_metadata: tuple[CoverMetadataAnchor, ...]
    fields: tuple[DraftFieldItem, ...]
    instructions: tuple[DraftInstruction, ...]
    active_fields: tuple[ActiveFieldOption, ...]
    dropped_labels: tuple[str, ...]


@dataclass(frozen=True)
class ConfirmFieldInput:
    key: str
    matched_key: str | None
    rule: MissingRule


@dataclass(frozen=True)
class ConfirmTemplateInput:
    fields: list[ConfirmFieldInput]
    instruction_ids: list[str] = field(default_factory=list)
    date_format: str | None = None
    date_format_set: bool = False


@dataclass(frozen=True)
class RevisionFieldInput:
    key: str
    rule: MissingRule
    dismissed: bool = False


@dataclass(frozen=True)
class RevisionInstructionInput:
    id: str
    dismissed: bool = False


@dataclass(frozen=True)
class TemplateRevisionInput:
    fields: list[RevisionFieldInput]
    instructions: list[RevisionInstructionInput] = field(default_factory=list)
    date_format: str | None = None
    date_format_set: bool = False


def normalize_label(label: str) -> str:
    cleaned = re.sub(r"\s+", " ", label.strip().lower())
    return cleaned.rstrip(":-–—.*").strip()


def slugify_key(label: str, used_keys: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")
    if not base or base[0].isdigit():
        base = f"field_{base}" if base else "field"
    candidate = base
    suffix = 2
    while candidate in used_keys:
        candidate = f"{base}_{suffix}"
        suffix += 1
    used_keys.add(candidate)
    return candidate


def _no_fields_error(file_name: str) -> TemplateParseError:
    return TemplateParseError(
        code="no_fields",
        message=(
            f'We couldn\'t find any fields in "{file_name}". '
            "Is it the candidate report template?"
        ),
    )


def _extract_active_options(active_schema: dict[str, Any] | None) -> list[ActiveFieldOption]:
    """Return active CV fields (manual slots and dismissed fields are excluded from matching)."""
    if not active_schema:
        return []
    options: list[ActiveFieldOption] = []
    for raw in active_schema.get("fields", []):
        if not isinstance(raw, dict):
            continue
        if raw.get("dismissed"):
            continue
        raw_lock = raw.get("lock")
        if raw_lock == "manual":
            continue
        key = str(raw.get("key", "")).strip()
        label = str(raw.get("label", "")).strip()
        if not key or not label:
            continue
        lock: FieldLock = "contact" if raw_lock == "contact" else None
        policy = raw.get("missing_policy") or raw.get("rule") or "leave_blank"
        rule: MissingRule = (
            "remove_line" if lock is None and policy == "remove_line" else "leave_blank"
        )
        options.append(ActiveFieldOption(key=key, label=label, rule=rule, lock=lock))
    return options


def _coerce_kind_label(kind: FieldKind, lock: FieldLock, raw_label: Any) -> str:
    if isinstance(raw_label, str) and raw_label.strip():
        return raw_label.strip()
    if lock == "contact":
        return "Contact detail"
    if lock == "manual":
        return "Filled in by hand"
    return {
        "single": "Single value",
        "list": "List",
        "section_list": "Section · list",
        "section_nested": "Section · nested list",
    }[kind]


def _coerce_fill_pattern(raw_pattern: Any) -> FillPattern:
    if raw_pattern in ("whole_line", "label_value", "inline", "table_cell"):
        return raw_pattern
    return "whole_line"


def _parse_cover_metadata(raw_items: Any) -> tuple[CoverMetadataAnchor, ...]:
    anchors: list[CoverMetadataAnchor] = []
    for item in raw_items or []:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        anchor = str(item.get("anchor", "")).strip()
        if (
            kind not in ("candidate_name", "job_title", "hiring_company", "date", "prepared_by")
            or not anchor
        ):
            continue
        placeholder = item.get("placeholder")
        anchors.append(
            CoverMetadataAnchor(
                kind=kind,
                label=str(item.get("label") or kind).strip(),
                anchor=anchor,
                fill_pattern=_coerce_fill_pattern(item.get("fill_pattern")),
                placeholder=placeholder if isinstance(placeholder, str) else None,
            )
        )
    return tuple(anchors)


_ORDERING_KEYWORDS = (
    "chronological",
    "oldest",
    "most recent",
    "newest",
    "reverse",
    "earliest",
    "latest first",
    "order",
)
_FORMATTING_KEYWORDS = (
    "bold",
    "italic",
    "underline",
    "highlight",
    "uppercase",
    "capital",
    "font",
    "bullet",
    "colour",
    "color",
)


def infer_instruction_type(text: str) -> InstructionType:
    lower = text.lower()
    if any(kw in lower for kw in _ORDERING_KEYWORDS):
        return "ordering"
    if any(kw in lower for kw in _FORMATTING_KEYWORDS):
        return "formatting"
    return "content_guidance"


def _coerce_instruction_type(raw_type: Any, text: str) -> InstructionType:
    if raw_type in ("formatting", "ordering", "content_guidance"):
        return raw_type
    return infer_instruction_type(text)


def _resolve_instruction_scope(
    raw_scope: Any,
    fields: list[DraftFieldItem] | None = None,
) -> InstructionScope:
    if isinstance(raw_scope, dict):
        section_key = raw_scope.get("section_key")
        field_key = raw_scope.get("field_key")
        label = raw_scope.get("label")
        return InstructionScope(
            section_key=str(section_key).strip() or None if section_key else None,
            field_key=str(field_key).strip() or None if field_key else None,
            label=str(label).strip() or None if label else None,
        )
    if not isinstance(raw_scope, str):
        return InstructionScope()
    cleaned = raw_scope.strip()
    if not cleaned or normalize_label(cleaned) in ("whole report", "report", "global", "general"):
        return InstructionScope()

    parts = [p.strip() for p in re.split(r"\s*[›>]\s*", cleaned) if p.strip()]
    section_part = parts[0] if parts else cleaned
    field_part = parts[1] if len(parts) > 1 else None

    section_key: str | None = None
    field_key: str | None = None
    norm_section = normalize_label(section_part)
    norm_field = normalize_label(field_part) if field_part else None

    for item in fields or []:
        if norm_field and normalize_label(item.label) == norm_field:
            field_key = item.key
            if item.section and normalize_label(item.section) == norm_section:
                section_key = slugify_key(item.section, set())
        elif not norm_field:
            if item.section and normalize_label(item.section) == norm_section:
                section_key = slugify_key(item.section, set())
            elif normalize_label(item.label) == norm_section:
                if item.kind in ("section_list", "section_nested"):
                    section_key = item.key
                else:
                    field_key = item.key
                    if item.section:
                        section_key = slugify_key(item.section, set())

    if section_key is None and section_part:
        section_key = slugify_key(section_part, set())

    return InstructionScope(
        section_key=section_key,
        field_key=field_key,
        label=cleaned,
    )


def normalize_stored_instruction(raw: dict[str, Any], idx: int) -> dict[str, Any]:
    """Normalize a persisted instruction dict, filling defaults for legacy schemas."""
    text = str(raw.get("text", "")).strip()
    inst_id = str(raw.get("id") or f"inst_{idx}").strip() or f"inst_{idx}"
    inst_type = _coerce_instruction_type(raw.get("type"), text)
    scope = _resolve_instruction_scope(raw.get("scope"))
    anchors = [str(a).strip() for a in (raw.get("anchors") or []) if str(a).strip()]
    dismissed = bool(raw.get("dismissed", False))
    return {
        "id": inst_id,
        "type": inst_type,
        "scope": scope.to_schema_dict(),
        "text": text,
        "anchors": anchors,
        "dismissed": dismissed,
    }


def _parse_instructions(
    raw_items: Any,
    fields: list[DraftFieldItem] | None = None,
) -> tuple[DraftInstruction, ...]:
    parsed: list[DraftInstruction] = []
    for idx, inst in enumerate(raw_items or [], start=1):
        if not isinstance(inst, dict):
            continue
        text = str(inst.get("text", "")).strip()
        if not text:
            continue
        anchors = tuple(str(a).strip() for a in (inst.get("anchors") or []) if str(a).strip())
        inst_type = _coerce_instruction_type(inst.get("type"), text)
        scope = _resolve_instruction_scope(inst.get("scope"), fields=fields)
        parsed.append(
            DraftInstruction(
                id=f"inst_{idx}",
                type=inst_type,
                scope=scope,
                text=text,
                anchors=anchors,
                dismissed=False,
            )
        )
    return tuple(parsed)


def _parse_targets(raw_targets: Any) -> tuple[AnchorTarget, ...]:
    targets: list[AnchorTarget] = []
    seen: set[AnchorTarget] = set()
    for raw_target in raw_targets or []:
        if not isinstance(raw_target, dict):
            continue
        anchor = str(raw_target.get("anchor", "")).strip()
        if not anchor:
            continue
        raw_label_anchor = raw_target.get("label_anchor")
        label_anchor = (
            raw_label_anchor.strip()
            if isinstance(raw_label_anchor, str) and raw_label_anchor.strip()
            else None
        )
        raw_placeholder = raw_target.get("placeholder")
        placeholder = raw_placeholder if isinstance(raw_placeholder, str) else None
        target = AnchorTarget(
            anchor=anchor,
            label_anchor=label_anchor,
            fill_pattern=_coerce_fill_pattern(raw_target.get("fill_pattern")),
            placeholder=placeholder,
        )
        if target not in seen:
            seen.add(target)
            targets.append(target)
    return tuple(targets)


def _parse_draft_fields(raw_fields: Any) -> list[DraftFieldItem]:
    used_keys: set[str] = set()
    items: list[DraftFieldItem] = []
    for item in raw_fields or []:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label", "")).strip()
        targets = _parse_targets(item.get("targets"))
        if not label or not targets:
            continue
        kind = item.get("kind")
        if kind not in ("single", "list", "section_list", "section_nested"):
            kind = "single"
        raw_lock = item.get("lock")
        lock: FieldLock = raw_lock if raw_lock in ("contact", "manual") else None
        default_rule: MissingRule = (
            "remove_line"
            if lock is None and item.get("default_rule") == "remove_line"
            else "leave_blank"
        )
        raw_section = item.get("section")
        items.append(
            DraftFieldItem(
                key=slugify_key(label, used_keys),
                label=label,
                kind=kind,
                kind_label=_coerce_kind_label(kind, lock, item.get("kind_label")),
                section=raw_section.strip()
                if isinstance(raw_section, str) and raw_section.strip()
                else None,
                targets=targets,
                extra_example_anchors=tuple(
                    str(a).strip()
                    for a in (item.get("extra_example_anchors") or [])
                    if str(a).strip()
                ),
                lock=lock,
                matched_key=None,
                match_kind="new",
                rule=default_rule,
                default_rule=default_rule,
            )
        )
    return items


async def _match_fields_against_active(
    *,
    fields: list[DraftFieldItem],
    active_options: list[ActiveFieldOption],
    ai_client: AIClient,
) -> tuple[list[DraftFieldItem], set[str]]:
    """Run Pass 1 deterministic exact match, then Pass 2 AI semantic match on CV fields only."""
    claimed_active_keys: set[str] = set()
    if not active_options:
        return fields, claimed_active_keys

    active_by_key = {opt.key: opt for opt in active_options}
    active_by_norm: dict[str, list[ActiveFieldOption]] = {}
    for opt in active_options:
        active_by_norm.setdefault(normalize_label(opt.label), []).append(opt)

    updated = list(fields)

    # Pass 1: exact normalized label match (CV fields only)
    for idx, entry in enumerate(updated):
        if entry.lock == "manual":
            continue
        candidates = [
            opt
            for opt in active_by_norm.get(normalize_label(entry.label), [])
            if opt.key not in claimed_active_keys
        ]
        if candidates:
            matched = candidates[0]
            claimed_active_keys.add(matched.key)
            updated[idx] = replace(
                entry,
                matched_key=matched.key,
                match_kind="same_label",
                rule=matched.rule if entry.lock is None else entry.rule,
            )

    # Pass 2: AI semantic match ONLY when unmatched CV fields AND unclaimed active fields remain
    unmatched_indices = [
        idx
        for idx, entry in enumerate(updated)
        if entry.lock != "manual" and entry.matched_key is None
    ]
    unclaimed_active = [opt for opt in active_options if opt.key not in claimed_active_keys]

    if unmatched_indices and unclaimed_active:
        match_input = json.dumps(
            {
                "unmatched_draft_fields": [
                    {
                        "draft_key": updated[idx].key,
                        "label": updated[idx].label,
                        "section": updated[idx].section,
                        "kind": updated[idx].kind,
                        "lock": updated[idx].lock,
                    }
                    for idx in unmatched_indices
                ],
                "unclaimed_active_fields": [
                    {"key": opt.key, "label": opt.label, "lock": opt.lock}
                    for opt in unclaimed_active
                ],
            },
            indent=2,
        )
        match_raw = await _call_template_ai(
            ai_client,
            call_type="template_match",
            instructions=FIELD_MATCH_INSTRUCTIONS,
            input_text=match_input,
            schema=FIELD_MATCH_JSON_SCHEMA,
        )
        idx_by_key = {updated[idx].key: idx for idx in unmatched_indices}
        indices_by_norm: dict[str, list[int]] = {}
        for idx in unmatched_indices:
            indices_by_norm.setdefault(normalize_label(updated[idx].label), []).append(idx)

        for suggestion in match_raw.get("matches") or []:
            if not isinstance(suggestion, dict):
                continue
            active_key = suggestion.get("matched_active_key")
            if not isinstance(active_key, str):
                continue
            if active_key not in active_by_key or active_key in claimed_active_keys:
                continue

            target_idx: int | None = None
            raw_draft_key = suggestion.get("draft_key")
            if isinstance(raw_draft_key, str) and raw_draft_key in idx_by_key:
                candidate_idx = idx_by_key[raw_draft_key]
                if updated[candidate_idx].matched_key is None:
                    target_idx = candidate_idx
            else:
                raw_label = suggestion.get("draft_label")
                if isinstance(raw_label, str):
                    for candidate_idx in indices_by_norm.get(normalize_label(raw_label), []):
                        if updated[candidate_idx].matched_key is None:
                            target_idx = candidate_idx
                            break

            if target_idx is None:
                continue

            matched = active_by_key[active_key]
            claimed_active_keys.add(matched.key)
            entry = updated[target_idx]
            updated[target_idx] = replace(
                entry,
                matched_key=matched.key,
                match_kind="suggested",
                rule=matched.rule if entry.lock is None else entry.rule,
            )

    return updated, claimed_active_keys


async def _call_template_ai(
    ai_client: AIClient,
    *,
    call_type: str,
    instructions: str,
    input_text: str,
    schema: dict[str, Any],
) -> dict[str, Any]:
    if hasattr(ai_client, "generate_structured_with_usage"):
        result = await ai_client.generate_structured_with_usage(  # type: ignore[attr-defined]
            instructions=instructions,
            input_text=input_text,
            schema=schema,
        )
        data = result.data
        tokens_used = result.total_tokens
        retry_429_attempt = result.retry_429_attempts
    else:
        data = await ai_client.generate_structured(
            instructions=instructions,
            input_text=input_text,
            schema=schema,
        )
        tokens_used = None
        retry_429_attempt = 0

    logger.info(
        "ai_call_completed",
        extra={
            "fields": {
                "event": "ai_call_completed",
                "call_type": call_type,
                "tokens_used": tokens_used,
                "pacer_wait_ms": 0,
                "retry_429_attempt": retry_429_attempt,
            }
        },
    )
    return data


TEMPLATE_PARSE_MAX_ATTEMPTS = 3
_PLACEHOLDER_RE = re.compile(r"\[[^\]]+\]")


def template_parse_coverage_gaps(outline: DocxOutline, parsed_raw: dict[str, Any]) -> int:
    """Count structural omissions in one template read (0 = complete).

    A read is incomplete when a paragraph holding a [bracketed placeholder] is not
    referenced by any field, cover slot, or instruction, or when no candidate-name
    cover slot was found. Used only to choose between repeated AI reads.
    """
    referenced: set[str] = set()
    for item in parsed_raw.get("cover_metadata") or []:
        referenced.add(str(item.get("anchor", "")).strip())
    for raw_field in parsed_raw.get("fields") or []:
        for target in raw_field.get("targets") or []:
            referenced.add(str(target.get("anchor", "")).strip())
            if target.get("label_anchor"):
                referenced.add(str(target["label_anchor"]).strip())
        referenced.update(str(a).strip() for a in raw_field.get("extra_example_anchors") or [])
    for inst in parsed_raw.get("instructions") or []:
        referenced.update(str(a).strip() for a in inst.get("anchors") or [])

    gaps = sum(
        1
        for item in outline.items
        if _PLACEHOLDER_RE.search(item.text) and item.index not in referenced
    )
    kinds = {item.get("kind") for item in parsed_raw.get("cover_metadata") or []}
    if "candidate_name" not in kinds:
        gaps += 1
    return gaps


async def parse_and_match_template(
    *,
    docx_bytes: bytes,
    file_name: str,
    active_schema: dict[str, Any] | None,
    ai_client: AIClient,
) -> ParsedTemplateDraft:
    """Validate .docx, extract XML outline, classify via AI, and run two-pass matching."""
    outline = await asyncio.to_thread(extract_docx_outline, docx_bytes, file_name)
    if not outline.items:
        raise _no_fields_error(file_name)

    parsed_raw: dict[str, Any] = {}
    best_gaps: int | None = None
    for _attempt in range(TEMPLATE_PARSE_MAX_ATTEMPTS):
        candidate = await _call_template_ai(
            ai_client,
            call_type="template_parse",
            instructions=TEMPLATE_PARSE_INSTRUCTIONS,
            input_text=outline.render_for_prompt(),
            schema=TEMPLATE_PARSE_JSON_SCHEMA,
        )
        gaps = template_parse_coverage_gaps(outline, candidate)
        if best_gaps is None or gaps < best_gaps:
            parsed_raw, best_gaps = candidate, gaps
        if gaps == 0:
            break

    draft_fields = _parse_draft_fields(parsed_raw.get("fields"))
    if not any(f.lock != "manual" for f in draft_fields):
        raise _no_fields_error(file_name)

    raw_date_format = parsed_raw.get("date_format")
    date_format = (
        raw_date_format.strip()
        if isinstance(raw_date_format, str) and raw_date_format.strip()
        else None
    )

    active_options = _extract_active_options(active_schema)
    matched_fields, claimed_active_keys = await _match_fields_against_active(
        fields=draft_fields,
        active_options=active_options,
        ai_client=ai_client,
    )
    dropped_labels = tuple(
        opt.label for opt in active_options if opt.key not in claimed_active_keys
    )

    return ParsedTemplateDraft(
        file_name=file_name,
        date_format=date_format,
        cover_metadata=_parse_cover_metadata(parsed_raw.get("cover_metadata")),
        fields=tuple(matched_fields),
        instructions=_parse_instructions(parsed_raw.get("instructions"), fields=matched_fields),
        active_fields=tuple(active_options),
        dropped_labels=dropped_labels,
    )


async def rebase_draft_against_active(
    *,
    parsed: ParsedTemplateDraft,
    active_schema: dict[str, Any] | None,
    ai_client: AIClient,
) -> ParsedTemplateDraft:
    """Re-match an already-parsed draft against a newly active template (no re-parse AI call)."""
    reset_fields = [
        replace(
            f,
            matched_key=None,
            match_kind="new",
            rule=f.default_rule if f.default_rule is not None else f.rule,
        )
        for f in parsed.fields
    ]
    active_options = _extract_active_options(active_schema)
    matched_fields, claimed_active_keys = await _match_fields_against_active(
        fields=reset_fields,
        active_options=active_options,
        ai_client=ai_client,
    )
    dropped_labels = tuple(
        opt.label for opt in active_options if opt.key not in claimed_active_keys
    )
    return replace(
        parsed,
        fields=tuple(matched_fields),
        active_fields=tuple(active_options),
        dropped_labels=dropped_labels,
    )


def finalize_template_schema(
    *,
    draft: ParsedTemplateDraft,
    confirmation: ConfirmTemplateInput,
) -> dict[str, Any]:
    """Apply Manager decisions (Dismiss, rematches, rules, date_format) and validate guardrails."""
    draft_fields_by_key = {f.key: f for f in draft.fields}
    active_keys = {opt.key for opt in draft.active_fields}
    draft_instructions_by_id = {inst.id: inst for inst in draft.instructions}

    seen_draft_keys: set[str] = set()
    claimed_matched_keys: set[str] = set()
    submitted_by_draft_key: dict[str, ConfirmFieldInput] = {}

    for submitted in confirmation.fields:
        if submitted.key in seen_draft_keys:
            raise TemplateValidationError(
                f"Duplicate draft field key '{submitted.key}' in confirmation."
            )
        draft_field = draft_fields_by_key.get(submitted.key)
        if draft_field is None:
            raise TemplateValidationError(f"Unknown draft field key '{submitted.key}'.")
        seen_draft_keys.add(submitted.key)

        if draft_field.lock in ("contact", "manual") and submitted.rule == "remove_line":
            raise TemplateValidationError(
                f"Field '{draft_field.label}' is locked ({draft_field.lock}) and cannot be "
                "set to remove_line."
            )

        if submitted.matched_key is not None:
            if draft_field.lock == "manual":
                raise TemplateValidationError(
                    f"Manual slot '{draft_field.label}' cannot be matched to an active CV field."
                )
            if submitted.matched_key not in active_keys:
                raise TemplateValidationError(
                    f"Matched key '{submitted.matched_key}' does not exist on the active template."
                )
            if submitted.matched_key in claimed_matched_keys:
                raise TemplateValidationError(
                    f"Matched key '{submitted.matched_key}' must be unique across fields."
                )
            claimed_matched_keys.add(submitted.matched_key)

        submitted_by_draft_key[submitted.key] = submitted

    # Locked fields (contact, manual) cannot be dismissed
    for draft_field in draft.fields:
        if (
            draft_field.lock in ("contact", "manual")
            and draft_field.key not in submitted_by_draft_key
        ):
            raise TemplateValidationError(
                f"Field '{draft_field.label}' is locked ({draft_field.lock}) and cannot be "
                "dismissed."
            )

    if not any(
        draft_fields_by_key[k].lock != "manual" for k in submitted_by_draft_key
    ):
        raise TemplateValidationError(
            "A template must retain at least one CV field before it can be confirmed."
        )

    kept_instruction_ids: set[str] = set()
    for inst_id in confirmation.instruction_ids:
        if inst_id not in draft_instructions_by_id:
            raise TemplateValidationError(f"Unknown instruction id '{inst_id}'.")
        kept_instruction_ids.add(inst_id)

    final_instructions = [
        inst.to_schema_dict(dismissed=inst.id not in kept_instruction_ids)
        for inst in draft.instructions
    ]

    used_final_keys: set[str] = set(claimed_matched_keys)
    final_fields: list[dict[str, Any]] = []

    for draft_field in draft.fields:
        submitted = submitted_by_draft_key.get(draft_field.key)
        dismissed = submitted is None

        if submitted is not None and submitted.matched_key is not None:
            final_key = submitted.matched_key
        elif draft_field.key not in used_final_keys:
            final_key = draft_field.key
            used_final_keys.add(final_key)
        else:
            final_key = slugify_key(draft_field.label, used_final_keys)

        if draft_field.lock == "manual":
            missing_policy = "keep_placeholder"
        elif draft_field.lock == "contact":
            missing_policy = "leave_blank"
        elif submitted is not None:
            missing_policy = submitted.rule
        else:
            missing_policy = draft_field.rule

        final_fields.append(
            {
                "key": final_key,
                "label": draft_field.label,
                "kind": draft_field.kind,
                "kind_label": draft_field.kind_label,
                "section": draft_field.section,
                "targets": [target.to_schema_dict() for target in draft_field.targets],
                "extra_example_anchors": list(draft_field.extra_example_anchors),
                "lock": draft_field.lock,
                "missing_policy": missing_policy,
                "dismissed": dismissed,
            }
        )

    effective_date_format = (
        confirmation.date_format if confirmation.date_format_set else draft.date_format
    )

    return {
        "date_format_detected": draft.date_format,
        "date_format": effective_date_format,
        "cover_metadata": [item.to_schema_dict() for item in draft.cover_metadata],
        "fields": final_fields,
        "instructions": final_instructions,
    }


def build_template_revision_schema(
    *,
    source_schema: dict[str, Any],
    revision: TemplateRevisionInput,
) -> dict[str, Any]:
    """Produce a revised TEMPLATE.schema from an active template with zero AI calls."""
    source_fields = [
        dict(f) for f in (source_schema.get("fields") or []) if isinstance(f, dict)
    ]
    source_fields_by_key = {str(f.get("key") or ""): f for f in source_fields}

    field_updates: dict[str, RevisionFieldInput] = {}
    for item in revision.fields:
        if item.key in field_updates:
            raise TemplateValidationError(
                f"Duplicate field key '{item.key}' in revision payload."
            )
        source_field = source_fields_by_key.get(item.key)
        if source_field is None:
            raise TemplateValidationError(f"Unknown field key '{item.key}'.")
        lock = source_field.get("lock")
        if lock in ("contact", "manual") and item.rule == "remove_line":
            raise TemplateValidationError(
                f"Field '{source_field.get('label', item.key)}' is locked ({lock}) and cannot be "
                "set to remove_line."
            )
        if lock in ("contact", "manual") and item.dismissed:
            raise TemplateValidationError(
                f"Field '{source_field.get('label', item.key)}' is locked ({lock}) and cannot be "
                "dismissed."
            )
        field_updates[item.key] = item

    updated_fields: list[dict[str, Any]] = []
    for source_field in source_fields:
        key = str(source_field.get("key") or "")
        lock = source_field.get("lock")
        update = field_updates.get(key)
        dismissed = bool(source_field.get("dismissed", False))
        if update is not None:
            dismissed = update.dismissed
            if lock == "manual":
                missing_policy = "keep_placeholder"
            elif lock == "contact":
                missing_policy = "leave_blank"
            else:
                missing_policy = update.rule
        else:
            missing_policy = str(source_field.get("missing_policy") or "leave_blank")

        next_field = dict(source_field)
        next_field["missing_policy"] = missing_policy
        next_field["dismissed"] = dismissed
        updated_fields.append(next_field)

    if not any(
        not f.get("dismissed") and f.get("lock") != "manual" for f in updated_fields
    ):
        raise TemplateValidationError(
            "A template must retain at least one CV field before it can be saved."
        )

    normalized_instructions = [
        normalize_stored_instruction(raw, idx)
        for idx, raw in enumerate(source_schema.get("instructions") or [], start=1)
        if isinstance(raw, dict)
    ]
    instructions_by_id = {inst["id"]: inst for inst in normalized_instructions}

    inst_updates: dict[str, RevisionInstructionInput] = {}
    for item in revision.instructions:
        if item.id in inst_updates:
            raise TemplateValidationError(
                f"Duplicate instruction id '{item.id}' in revision payload."
            )
        if item.id not in instructions_by_id:
            raise TemplateValidationError(f"Unknown instruction id '{item.id}'.")
        inst_updates[item.id] = item

    updated_instructions: list[dict[str, Any]] = []
    for inst in normalized_instructions:
        next_inst = dict(inst)
        if inst["id"] in inst_updates:
            next_inst["dismissed"] = inst_updates[inst["id"]].dismissed
        updated_instructions.append(next_inst)

    date_format_detected = (
        source_schema["date_format_detected"]
        if "date_format_detected" in source_schema
        else source_schema.get("date_format")
    )
    effective_date_format = (
        revision.date_format
        if revision.date_format_set
        else source_schema.get("date_format")
    )

    return {
        "date_format_detected": date_format_detected,
        "date_format": effective_date_format,
        "cover_metadata": [
            dict(item)
            for item in (source_schema.get("cover_metadata") or [])
            if isinstance(item, dict)
        ],
        "fields": updated_fields,
        "instructions": updated_instructions,
    }
