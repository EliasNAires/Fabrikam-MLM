import asyncio
import json
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from app.adapters.ai import AIClient
from app.services.docx_outline import TemplateParseError, extract_docx_outline

FieldKind = Literal["single", "list", "section_list", "section_nested"]
FieldLock = Literal["contact", "manual"] | None
MissingRule = Literal["leave_blank", "remove_line"]
MatchKind = Literal["same_label", "suggested", "new"]
FillPattern = Literal["whole_line", "label_value", "inline", "table_cell"]
CoverMetadataKind = Literal["job_title", "hiring_company", "date", "prepared_by"]

DEFAULT_DRAFT_TTL_SECONDS = 30 * 60
_MAX_EXPIRED_HISTORY = 500


class TemplateValidationError(Exception):
    """Raised when a Manager confirmation payload violates template schema guardrails."""


class DraftNotFoundError(Exception):
    """Raised when a draft_id does not exist."""


class DraftExpiredError(Exception):
    """Raised when a draft_id existed but exceeded its 30-minute TTL."""


class DraftForbiddenError(Exception):
    """Raised when a user other than the uploader accesses a draft."""


TEMPLATE_PARSE_INSTRUCTIONS = """\
You are parsing a human-written executive search candidate report Word (.docx) template.
You are given a numbered XML outline of paragraphs (p0, p1, ...), table cells
(t0_r0_c0, ...), headers (h0_p0), and footers (f0_p0).

Classify every outline element into one of five buckets:
1. Untouched boilerplate (logos, "CONFIDENTIAL", disclaimers, copyright) -> OMIT.
2. Cover metadata (job_title, hiring_company, date, prepared_by) -> put in cover_metadata.
   Detect the cover date_format (e.g., "D MMMM YYYY" for "2 November 2026" or "MMMM YYYY"
   for "March 2025"), or null if none.
3. CV fields (scalar values, lists, repeating or nested sections like Education or
   Professional Career) -> put in fields with exact anchor indices, fill_pattern
   ("whole_line", "label_value", "inline", or "table_cell"), label_anchor (for table_cell),
   extra_example_anchors (extra example rows to delete at render time), lock ("contact"
   for email/phone/mobile/address/linkedin/location contact fields, else null), and smart
   default_rule ("leave_blank" for core/contact fields, "remove_line" for optional details
   like family/marital status or optional sections).
4. Manual hand-filled slots (e.g., "[Write your comments on the candidate here.]",
   consultant commentary boxes) -> put in fields with lock="manual", kind="single",
   kind_label="Filled in by hand", default_rule="leave_blank", and placeholder set to the
   verbatim placeholder text.
5. Generator instructions written inside the template (e.g., "oldest-first chronological
   order", "bold the main degree", "maximum 3 lines") -> put in instructions with their
   exact anchor indices so they can be applied and stripped from rendered reports.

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
                        "enum": ["job_title", "hiring_company", "date", "prepared_by"],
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
                    "anchor",
                    "label_anchor",
                    "fill_pattern",
                    "placeholder",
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
                    "anchor": {"type": "string"},
                    "label_anchor": {"type": ["string", "null"]},
                    "fill_pattern": {
                        "type": "string",
                        "enum": ["whole_line", "label_value", "inline", "table_cell"],
                    },
                    "placeholder": {"type": ["string", "null"]},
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
                "required": ["text", "anchors"],
                "properties": {
                    "text": {"type": "string"},
                    "anchors": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
    },
}

FIELD_MATCH_INSTRUCTIONS = """\
Match each unmatched field from a newly uploaded Word template to at most one unclaimed
field from the currently Active template when they represent the same candidate attribute
(for example, "Family status" matches "Marital status", "Academic background" matches
"Education", "Current role" matches "Current position").

Rules:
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
                "required": ["draft_label", "matched_active_key"],
                "properties": {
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
class DraftInstruction:
    id: str
    text: str
    anchors: tuple[str, ...]

    def to_schema_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "anchors": list(self.anchors),
        }


@dataclass(frozen=True)
class ActiveFieldOption:
    key: str
    label: str
    rule: MissingRule
    lock: FieldLock = None


@dataclass(frozen=True)
class DraftFieldItem:
    key: str
    label: str
    kind: FieldKind
    kind_label: str
    section: str | None
    anchor: str
    label_anchor: str | None
    fill_pattern: FillPattern
    placeholder: str | None
    extra_example_anchors: tuple[str, ...]
    lock: FieldLock
    matched_key: str | None
    match_kind: MatchKind
    rule: MissingRule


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


@dataclass(frozen=True)
class StoredDraft:
    draft_id: str
    docx_bytes: bytes
    file_name: str
    version_number: int
    active_version_number: int
    uploaded_by: uuid.UUID
    parsed: ParsedTemplateDraft
    expires_at: float


def normalize_label(label: str) -> str:
    cleaned = re.sub(r"[\s]+", " ", label.strip().lower())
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


def _extract_active_options(active_schema: dict[str, Any] | None) -> list[ActiveFieldOption]:
    if not active_schema:
        return []
    raw_fields = active_schema.get("fields", [])
    options: list[ActiveFieldOption] = []
    for raw in raw_fields:
        if not isinstance(raw, dict):
            continue
        key = str(raw.get("key", "")).strip()
        label = str(raw.get("label", "")).strip()
        if not key or not label:
            continue
        policy = raw.get("missing_policy") or raw.get("rule") or "leave_blank"
        rule: MissingRule = "remove_line" if policy == "remove_line" else "leave_blank"
        raw_lock = raw.get("lock")
        lock: FieldLock = raw_lock if raw_lock in ("contact", "manual") else None
        if lock is not None:
            rule = "leave_blank"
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
        raise TemplateParseError(
            code="no_fields",
            message=f'We couldn\'t find any fields in "{file_name}". '
            "Is it the candidate report template?",
        )

    parsed_raw = await ai_client.generate_structured(
        instructions=TEMPLATE_PARSE_INSTRUCTIONS,
        input_text=outline.render_for_prompt(),
        schema=TEMPLATE_PARSE_JSON_SCHEMA,
    )

    raw_fields = parsed_raw.get("fields") or []
    if not isinstance(raw_fields, list):
        raw_fields = []

    raw_cv_fields = [
        f for f in raw_fields if isinstance(f, dict) and f.get("lock") != "manual"
    ]
    if not raw_cv_fields:
        raise TemplateParseError(
            code="no_fields",
            message=f'We couldn\'t find any fields in "{file_name}". '
            "Is it the candidate report template?",
        )

    date_format = parsed_raw.get("date_format")
    if not isinstance(date_format, str) or not date_format.strip():
        date_format = None
    else:
        date_format = date_format.strip()

    cover_metadata: list[CoverMetadataAnchor] = []
    for item in parsed_raw.get("cover_metadata") or []:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        anchor = str(item.get("anchor", "")).strip()
        if kind not in ("job_title", "hiring_company", "date", "prepared_by") or not anchor:
            continue
        fill_pattern = item.get("fill_pattern")
        if fill_pattern not in ("whole_line", "label_value", "inline", "table_cell"):
            fill_pattern = "whole_line"
        cover_metadata.append(
            CoverMetadataAnchor(
                kind=kind,
                label=str(item.get("label") or kind).strip(),
                anchor=anchor,
                fill_pattern=fill_pattern,
                placeholder=item.get("placeholder")
                if isinstance(item.get("placeholder"), str)
                else None,
            )
        )

    instructions: list[DraftInstruction] = []
    for idx, inst in enumerate(parsed_raw.get("instructions") or [], start=1):
        if not isinstance(inst, dict):
            continue
        text = str(inst.get("text", "")).strip()
        if not text:
            continue
        raw_anchors = inst.get("anchors") or []
        anchors = tuple(str(a).strip() for a in raw_anchors if str(a).strip())
        instructions.append(DraftInstruction(id=f"inst_{idx}", text=text, anchors=anchors))

    # Build normalized draft entries with unique draft-local keys.
    used_draft_keys: set[str] = set()
    staged_fields: list[dict[str, Any]] = []
    for item in raw_fields:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label", "")).strip()
        anchor = str(item.get("anchor", "")).strip()
        if not label or not anchor:
            continue
        kind = item.get("kind")
        if kind not in ("single", "list", "section_list", "section_nested"):
            kind = "single"
        raw_lock = item.get("lock")
        lock: FieldLock = raw_lock if raw_lock in ("contact", "manual") else None
        fill_pattern = item.get("fill_pattern")
        if fill_pattern not in ("whole_line", "label_value", "inline", "table_cell"):
            fill_pattern = "whole_line"
        default_rule: MissingRule = (
            "remove_line"
            if lock is None and item.get("default_rule") == "remove_line"
            else "leave_blank"
        )
        draft_key = slugify_key(label, used_draft_keys)
        staged_fields.append(
            {
                "key": draft_key,
                "label": label,
                "kind": kind,
                "kind_label": _coerce_kind_label(kind, lock, item.get("kind_label")),
                "section": item.get("section").strip()
                if isinstance(item.get("section"), str) and item.get("section").strip()
                else None,
                "anchor": anchor,
                "label_anchor": item.get("label_anchor").strip()
                if isinstance(item.get("label_anchor"), str) and item.get("label_anchor").strip()
                else None,
                "fill_pattern": fill_pattern,
                "placeholder": item.get("placeholder")
                if isinstance(item.get("placeholder"), str)
                else None,
                "extra_example_anchors": tuple(
                    str(a).strip()
                    for a in (item.get("extra_example_anchors") or [])
                    if str(a).strip()
                ),
                "lock": lock,
                "rule": default_rule,
                "matched_key": None,
                "match_kind": "new",
            }
        )

    if not any(f["lock"] != "manual" for f in staged_fields):
        raise TemplateParseError(
            code="no_fields",
            message=f'We couldn\'t find any fields in "{file_name}". '
            "Is it the candidate report template?",
        )

    active_options = _extract_active_options(active_schema)
    active_by_key = {opt.key: opt for opt in active_options}
    claimed_active_keys: set[str] = set()

    # Pass 1: Deterministic exact normalized-label match against Active template
    if active_options:
        active_by_norm: dict[str, list[ActiveFieldOption]] = {}
        for opt in active_options:
            active_by_norm.setdefault(normalize_label(opt.label), []).append(opt)

        for entry in staged_fields:
            norm = normalize_label(entry["label"])
            candidates = [
                opt for opt in active_by_norm.get(norm, []) if opt.key not in claimed_active_keys
            ]
            if candidates:
                matched = candidates[0]
                claimed_active_keys.add(matched.key)
                entry["matched_key"] = matched.key
                entry["match_kind"] = "same_label"
                if entry["lock"] is None:
                    entry["rule"] = matched.rule

        # Pass 2: AI semantic matching ONLY when unmatched draft AND unclaimed active fields remain
        unmatched_entries = [e for e in staged_fields if e["matched_key"] is None]
        unclaimed_active = [opt for opt in active_options if opt.key not in claimed_active_keys]

        if unmatched_entries and unclaimed_active:
            match_input = json.dumps(
                {
                    "unmatched_draft_fields": [
                        {"label": e["label"], "kind": e["kind"], "lock": e["lock"]}
                        for e in unmatched_entries
                    ],
                    "unclaimed_active_fields": [
                        {"key": opt.key, "label": opt.label, "lock": opt.lock}
                        for opt in unclaimed_active
                    ],
                },
                indent=2,
            )
            match_raw = await ai_client.generate_structured(
                instructions=FIELD_MATCH_INSTRUCTIONS,
                input_text=match_input,
                schema=FIELD_MATCH_JSON_SCHEMA,
            )
            unmatched_by_norm = {normalize_label(e["label"]): e for e in unmatched_entries}
            for suggestion in match_raw.get("matches") or []:
                if not isinstance(suggestion, dict):
                    continue
                draft_label = suggestion.get("draft_label")
                active_key = suggestion.get("matched_active_key")
                if not isinstance(draft_label, str) or not isinstance(active_key, str):
                    continue
                target_entry = unmatched_by_norm.get(normalize_label(draft_label))
                if target_entry is None or target_entry["matched_key"] is not None:
                    continue
                if active_key not in active_by_key or active_key in claimed_active_keys:
                    continue
                matched = active_by_key[active_key]
                claimed_active_keys.add(matched.key)
                target_entry["matched_key"] = matched.key
                target_entry["match_kind"] = "suggested"
                if target_entry["lock"] is None:
                    target_entry["rule"] = matched.rule

    final_draft_fields = tuple(
        DraftFieldItem(
            key=e["key"],
            label=e["label"],
            kind=e["kind"],
            kind_label=e["kind_label"],
            section=e["section"],
            anchor=e["anchor"],
            label_anchor=e["label_anchor"],
            fill_pattern=e["fill_pattern"],
            placeholder=e["placeholder"],
            extra_example_anchors=e["extra_example_anchors"],
            lock=e["lock"],
            matched_key=e["matched_key"],
            match_kind=e["match_kind"],
            rule=e["rule"],
        )
        for e in staged_fields
    )

    dropped_labels = tuple(
        opt.label for opt in active_options if opt.key not in claimed_active_keys
    )

    return ParsedTemplateDraft(
        file_name=file_name,
        date_format=date_format,
        cover_metadata=tuple(cover_metadata),
        fields=final_draft_fields,
        instructions=tuple(instructions),
        active_fields=tuple(active_options),
        dropped_labels=dropped_labels,
    )


def finalize_template_schema(
    *,
    draft: ParsedTemplateDraft,
    confirmation: ConfirmTemplateInput,
) -> dict[str, Any]:
    """Apply Manager decisions (Dismiss, rematches, rules) and validate all schema guardrails."""
    draft_fields_by_key = {f.key: f for f in draft.fields}
    active_keys = {opt.key for opt in draft.active_fields}
    draft_instructions_by_id = {inst.id: inst for inst in draft.instructions}

    seen_draft_keys: set[str] = set()
    claimed_matched_keys: set[str] = set()
    selected_pairs: list[tuple[DraftFieldItem, ConfirmFieldInput]] = []

    for submitted in confirmation.fields:
        if submitted.key in seen_draft_keys:
            raise TemplateValidationError(
                f"Duplicate draft field key '{submitted.key}' in confirmation."
            )
        draft_field = draft_fields_by_key.get(submitted.key)
        if draft_field is None:
            raise TemplateValidationError(f"Unknown draft field key '{submitted.key}'.")
        seen_draft_keys.add(submitted.key)

        # Enforce contact and manual locks
        if draft_field.lock in ("contact", "manual") and submitted.rule == "remove_line":
            raise TemplateValidationError(
                f"Field '{draft_field.label}' is locked ({draft_field.lock}) and cannot be "
                "set to remove_line."
            )

        # Validate matched_key and 1:1 uniqueness
        if submitted.matched_key is not None:
            if submitted.matched_key not in active_keys:
                raise TemplateValidationError(
                    f"Matched key '{submitted.matched_key}' does not exist on the active template."
                )
            if submitted.matched_key in claimed_matched_keys:
                raise TemplateValidationError(
                    f"Matched key '{submitted.matched_key}' must be unique across fields."
                )
            claimed_matched_keys.add(submitted.matched_key)

        selected_pairs.append((draft_field, submitted))

    # Require at least 1 active CV field (non-manual)
    if not any(df.lock != "manual" for df, _ in selected_pairs):
        raise TemplateValidationError(
            "A template must retain at least one CV field before it can be confirmed."
        )

    # Validate kept instruction IDs (dismissed instructions are omitted)
    kept_instructions: list[dict[str, Any]] = []
    seen_instruction_ids: set[str] = set()
    for inst_id in confirmation.instruction_ids:
        if inst_id in seen_instruction_ids:
            continue
        inst = draft_instructions_by_id.get(inst_id)
        if inst is None:
            raise TemplateValidationError(f"Unknown instruction id '{inst_id}'.")
        seen_instruction_ids.add(inst_id)
        kept_instructions.append(inst.to_schema_dict())

    # Assign final permanent keys: matched_key wins 1:1; new fields receive collision-free slugs
    used_final_keys: set[str] = set(claimed_matched_keys)
    final_fields: list[dict[str, Any]] = []

    for draft_field, submitted in selected_pairs:
        if submitted.matched_key is not None:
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
        else:
            missing_policy = submitted.rule

        final_fields.append(
            {
                "key": final_key,
                "label": draft_field.label,
                "kind": draft_field.kind,
                "kind_label": draft_field.kind_label,
                "section": draft_field.section,
                "anchor": draft_field.anchor,
                "label_anchor": draft_field.label_anchor,
                "fill_pattern": draft_field.fill_pattern,
                "placeholder": draft_field.placeholder,
                "extra_example_anchors": list(draft_field.extra_example_anchors),
                "lock": draft_field.lock,
                "missing_policy": missing_policy,
            }
        )

    return {
        "date_format": draft.date_format,
        "cover_metadata": [item.to_schema_dict() for item in draft.cover_metadata],
        "fields": final_fields,
        "instructions": kept_instructions,
    }


class DraftStore:
    """Ephemeral in-memory template draft store (owner-scoped, 30-minute TTL)."""

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_DRAFT_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._clock = clock
        self._drafts: dict[str, StoredDraft] = {}
        self._expired_owners: dict[str, uuid.UUID] = {}

    def _prune_expired(self) -> None:
        now = self._clock()
        expired_ids = [
            draft_id for draft_id, draft in self._drafts.items() if draft.expires_at <= now
        ]
        for draft_id in expired_ids:
            draft = self._drafts.pop(draft_id)
            self._remember_expired(draft_id, draft.uploaded_by)

    def _remember_expired(self, draft_id: str, owner_id: uuid.UUID) -> None:
        self._expired_owners[draft_id] = owner_id
        while len(self._expired_owners) > _MAX_EXPIRED_HISTORY:
            oldest = next(iter(self._expired_owners))
            self._expired_owners.pop(oldest, None)

    def put(
        self,
        *,
        docx_bytes: bytes,
        file_name: str,
        version_number: int,
        active_version_number: int,
        uploaded_by: uuid.UUID,
        parsed: ParsedTemplateDraft,
    ) -> str:
        self._prune_expired()
        draft_id = str(uuid.uuid4())
        self._drafts[draft_id] = StoredDraft(
            draft_id=draft_id,
            docx_bytes=docx_bytes,
            file_name=file_name,
            version_number=version_number,
            active_version_number=active_version_number,
            uploaded_by=uploaded_by,
            parsed=parsed,
            expires_at=self._clock() + self._ttl_seconds,
        )
        return draft_id

    def get(self, draft_id: str, *, owner_id: uuid.UUID) -> StoredDraft:
        self._prune_expired()
        draft = self._drafts.get(draft_id)
        if draft is not None:
            if draft.uploaded_by != owner_id:
                raise DraftForbiddenError("Only the Manager who uploaded this draft can access it.")
            return draft

        expired_owner = self._expired_owners.get(draft_id)
        if expired_owner is not None:
            if expired_owner != owner_id:
                raise DraftForbiddenError("Only the Manager who uploaded this draft can access it.")
            raise DraftExpiredError("This template draft expired. Please upload the .docx again.")

        raise DraftNotFoundError("Template draft not found.")

    def evict(self, draft_id: str) -> None:
        self._drafts.pop(draft_id, None)
        self._expired_owners.pop(draft_id, None)

    def delete(self, draft_id: str, *, owner_id: uuid.UUID) -> None:
        self.get(draft_id, owner_id=owner_id)
        self.evict(draft_id)

    def clear(self) -> None:
        self._drafts.clear()
        self._expired_owners.clear()
