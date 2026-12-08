import copy
import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from typing import Any, Literal

from docx import Document
from docx.table import Table, _Cell, _Row
from docx.text.paragraph import Paragraph
from docx.text.run import Run

from app.services.cv_extraction import template_has_bold_instruction
from app.services.templates import normalize_label

logger = logging.getLogger(__name__)

DEFAULT_DATE_STRFTIME = "%-d %B %Y"

_HUMAN_DATE_TOKEN_RE = re.compile(r"\b(YYYY|YY|MMMM|MMM|MM|DD|D)\b")
_HUMAN_DATE_TOKEN_MAP = {
    "YYYY": "%Y",
    "YY": "%y",
    "MMMM": "%B",
    "MMM": "%b",
    "MM": "%m",
    "DD": "%d",
    "D": "%-d",
}

AnchorKind = Literal["paragraph", "table_cell", "header_paragraph", "footer_paragraph"]


@dataclass(frozen=True)
class RenderedReport:
    docx_bytes: bytes
    blank_fields: tuple[str, ...]


@dataclass
class _AnchorRef:
    anchor: str
    order_rank: int
    kind: AnchorKind
    paragraph: Paragraph | None = None
    cell: _Cell | None = None
    row: _Row | None = None
    table: Table | None = None

    @property
    def structural_element(self) -> Any:
        if self.row is not None:
            return self.row._tr
        if self.paragraph is not None:
            return self.paragraph._p
        return None


def _safe_strftime(dt: datetime, fmt: str) -> str:
    try:
        return dt.strftime(fmt)
    except ValueError:
        return dt.strftime(DEFAULT_DATE_STRFTIME.replace("%-d", "%d")).lstrip("0")


def format_report_date(dt: datetime, date_format: str | None) -> str:
    """Format report generation date from TEMPLATE.schema.date_format with %-d %B %Y fallback."""
    if not date_format or not date_format.strip():
        return _safe_strftime(dt, DEFAULT_DATE_STRFTIME)

    raw = date_format.strip()
    if "%" in raw:
        try:
            formatted = dt.strftime(raw)
            if formatted and formatted != raw:
                return formatted
        except ValueError:
            pass
        return _safe_strftime(dt, DEFAULT_DATE_STRFTIME)

    if not _HUMAN_DATE_TOKEN_RE.search(raw):
        return _safe_strftime(dt, DEFAULT_DATE_STRFTIME)

    converted = _HUMAN_DATE_TOKEN_RE.sub(lambda m: _HUMAN_DATE_TOKEN_MAP[m.group(1)], raw)
    return _safe_strftime(dt, converted)


def _build_anchor_map(document: Document) -> tuple[dict[str, _AnchorRef], list[_AnchorRef]]:
    """Pre-resolve all outline anchors to live python-docx / lxml references before any mutation."""
    anchors: dict[str, _AnchorRef] = {}
    body_paragraphs: list[_AnchorRef] = []
    rank = 0

    for section_idx, section in enumerate(document.sections):
        if section_idx == 0 or not section.header.is_linked_to_previous:
            for p_idx, paragraph in enumerate(section.header.paragraphs):
                key = f"h{section_idx}_p{p_idx}"
                anchors[key] = _AnchorRef(
                    anchor=key,
                    order_rank=rank,
                    kind="header_paragraph",
                    paragraph=paragraph,
                )
                rank += 1
        if section_idx == 0 or not section.footer.is_linked_to_previous:
            for p_idx, paragraph in enumerate(section.footer.paragraphs):
                key = f"f{section_idx}_p{p_idx}"
                anchors[key] = _AnchorRef(
                    anchor=key,
                    order_rank=rank,
                    kind="footer_paragraph",
                    paragraph=paragraph,
                )
                rank += 1

    paragraph_idx = 0
    table_idx = 0
    for block in document.iter_inner_content():
        if isinstance(block, Paragraph):
            key = f"p{paragraph_idx}"
            ref = _AnchorRef(
                anchor=key,
                order_rank=rank,
                kind="paragraph",
                paragraph=block,
            )
            anchors[key] = ref
            body_paragraphs.append(ref)
            paragraph_idx += 1
            rank += 1
        elif isinstance(block, Table):
            for row_idx, row in enumerate(block.rows):
                seen_tcs: set[int] = set()
                for col_idx, cell in enumerate(row.cells):
                    tc_id = id(cell._tc)
                    if tc_id in seen_tcs:
                        continue
                    seen_tcs.add(tc_id)
                    key = f"t{table_idx}_r{row_idx}_c{col_idx}"
                    anchors[key] = _AnchorRef(
                        anchor=key,
                        order_rank=rank,
                        kind="table_cell",
                        paragraph=cell.paragraphs[0] if cell.paragraphs else None,
                        cell=cell,
                        row=row,
                        table=block,
                    )
                    rank += 1
            table_idx += 1

    return anchors, body_paragraphs


def _set_paragraph_text(paragraph: Paragraph, text: str, *, bold: bool | None = None) -> None:
    """Replace paragraph text in the first run, keeping its style and clearing extra runs."""
    if paragraph.runs:
        paragraph.runs[0].text = text
        if bold is not None:
            paragraph.runs[0].bold = bold
        for extra in paragraph.runs[1:]:
            extra.text = ""
            if bold is not None:
                extra.bold = bold
    else:
        run = paragraph.add_run(text)
        if bold is not None:
            run.bold = bold


def _set_cell_text(cell: _Cell, text: str, *, bold: bool | None = None) -> None:
    if not cell.paragraphs:
        para = cell.add_paragraph()
        _set_paragraph_text(para, text, bold=bold)
        return
    _set_paragraph_text(cell.paragraphs[0], text, bold=bold)
    for extra_para in cell.paragraphs[1:]:
        _set_paragraph_text(extra_para, "", bold=bold)


def _set_label_value(paragraph: Paragraph, value: str, fallback_label: str) -> None:
    """Preserve the label prefix (up to tab or colon) and replace only the value portion."""
    full_text = paragraph.text
    sep_idx = full_text.find("\t")
    if sep_idx != -1:
        prefix_len = sep_idx + 1
    else:
        colon_idx = full_text.find(":")
        if colon_idx != -1:
            prefix_len = colon_idx + 1
            if prefix_len < len(full_text) and full_text[prefix_len] == " ":
                prefix_len += 1
        else:
            prefix = f"{fallback_label}: " if fallback_label else ""
            text_out = f"{prefix}{value}".rstrip() if value else prefix.rstrip()
            _set_paragraph_text(paragraph, text_out)
            return

    runs = paragraph.runs
    if not runs:
        prefix = full_text[:prefix_len]
        paragraph.add_run(f"{prefix}{value}" if value else prefix)
        return

    # Walk runs to keep label runs untouched (preserving bold label vs. regular value formatting).
    consumed = 0
    value_written = False
    for idx, run in enumerate(runs):
        run_text = run.text
        run_len = len(run_text)
        if consumed + run_len <= prefix_len:
            consumed += run_len
            if consumed == prefix_len and not value_written:
                if idx + 1 < len(runs):
                    runs[idx + 1].text = value
                    for rest in runs[idx + 2 :]:
                        rest.text = ""
                else:
                    run.text = run_text + value
                value_written = True
                break
        else:
            split_at = prefix_len - consumed
            run.text = run_text[:split_at] + value
            for rest in runs[idx + 1 :]:
                rest.text = ""
            value_written = True
            break

    if not value_written:
        prefix = full_text[:prefix_len]
        _set_paragraph_text(paragraph, f"{prefix}{value}")


def _log_missing_anchor(
    *,
    template_id: str | None,
    anchor_id: str,
    field_key: str,
) -> None:
    logger.warning(
        "docx_missing_anchor template_id=%s anchor_id=%s field_key=%s",
        template_id or "unknown",
        anchor_id,
        field_key,
        extra={
            "fields": {
                "event": "docx_missing_anchor",
                "template_id": template_id,
                "anchor_id": anchor_id,
                "field_key": field_key,
            }
        },
    )


def _log_missing_inline_placeholder(
    *,
    template_id: str | None,
    anchor_id: str,
    field_key: str,
) -> None:
    logger.warning(
        "docx_inline_placeholder_missing template_id=%s anchor_id=%s field_key=%s",
        template_id or "unknown",
        anchor_id,
        field_key,
        extra={
            "fields": {
                "event": "docx_inline_placeholder_missing",
                "template_id": template_id,
                "anchor_id": anchor_id,
                "field_key": field_key,
            }
        },
    )


def _resolve_anchor(
    anchors: dict[str, _AnchorRef],
    anchor_id: str,
    *,
    template_id: str | None,
    field_key: str,
) -> _AnchorRef | None:
    ref = anchors.get(anchor_id)
    if ref is None:
        _log_missing_anchor(
            template_id=template_id,
            anchor_id=anchor_id,
            field_key=field_key,
        )
    return ref


def _replace_span_in_runs(runs: list[Run], start: int, end: int, value: str) -> None:
    """Replace character range [start, end) across runs while keeping surrounding run styles."""
    consumed = 0
    for run in runs:
        run_text = run.text
        run_start = consumed
        run_end = consumed + len(run_text)
        consumed = run_end
        if run_end <= start or run_start >= end:
            continue
        if run_start <= start < run_end:
            prefix = run_text[: start - run_start]
            suffix = run_text[end - run_start :] if end <= run_end else ""
            run.text = f"{prefix}{value}{suffix}"
        elif run_end <= end:
            run.text = ""
        else:
            run.text = run_text[end - run_start :]


def _set_inline(
    paragraph: Paragraph,
    placeholder: str | None,
    value: str,
    *,
    template_id: str | None = None,
    anchor_id: str = "",
    field_key: str = "",
) -> None:
    """Replace placeholder span(s) in-place, preserving surrounding intra-paragraph run styles."""
    full_text = paragraph.text
    if not placeholder or placeholder not in full_text:
        _log_missing_inline_placeholder(
            template_id=template_id,
            anchor_id=anchor_id,
            field_key=field_key,
        )
        _set_paragraph_text(paragraph, value)
        return

    runs = list(paragraph.runs)
    joined_runs = "".join(run.text for run in runs)
    if not runs or placeholder not in joined_runs:
        _set_paragraph_text(paragraph, full_text.replace(placeholder, value))
        return

    matches: list[int] = []
    cursor = 0
    step = len(placeholder)
    while True:
        idx = joined_runs.find(placeholder, cursor)
        if idx == -1:
            break
        matches.append(idx)
        cursor = idx + step

    for start in reversed(matches):
        _replace_span_in_runs(runs, start, start + step, value)


def _apply_scalar_target(
    ref: _AnchorRef,
    *,
    fill_pattern: str,
    placeholder: str | None,
    label: str,
    value: str,
    template_id: str | None = None,
    field_key: str = "",
) -> None:
    if fill_pattern == "table_cell" and ref.cell is not None:
        _set_cell_text(ref.cell, value)
        return
    paragraph = ref.paragraph
    if paragraph is None:
        return
    if fill_pattern == "label_value":
        _set_label_value(paragraph, value, label)
    elif fill_pattern == "inline":
        _set_inline(
            paragraph,
            placeholder,
            value,
            template_id=template_id,
            anchor_id=ref.anchor,
            field_key=field_key,
        )
    else:
        _set_paragraph_text(paragraph, value)


def _remove_xml_element(element: Any) -> None:
    parent = element.getparent()
    if parent is not None:
        parent.remove(element)


def _extract_section_list_parts(item: dict[str, Any]) -> tuple[str, str]:
    period = str(item.get("period") or "").strip()
    title = str(item.get("title") or "").strip()
    details = str(item.get("details") or "").strip()
    desc = f"{title}, {details}" if title and details else (title or details)
    return period, desc


def _join_period_desc(period: str, desc: str, *, use_tab: bool) -> str:
    if use_tab and period:
        return f"{period}\t{desc}" if desc else period
    if period and desc:
        return f"{period} — {desc}"
    return desc or period


def _clone_paragraph_after(
    anchor_p: Any,
    proto_p: Any,
    text: str,
    *,
    bold: bool | None = None,
) -> Any:
    cloned = copy.deepcopy(proto_p)
    para = Paragraph(cloned, None)  # type: ignore[arg-type]
    _set_paragraph_text(para, text, bold=bold)
    anchor_p.addnext(cloned)
    return cloned


def _clone_row_after(
    anchor_tr: Any,
    proto_tr: Any,
    table: Table,
    left_text: str,
    right_text: str,
    *,
    bold: bool | None = None,
) -> Any:
    cloned_tr = copy.deepcopy(proto_tr)
    row = _Row(cloned_tr, table)
    seen: list[_Cell] = []
    seen_ids: set[int] = set()
    for cell in row.cells:
        if id(cell._tc) not in seen_ids:
            seen_ids.add(id(cell._tc))
            seen.append(cell)
    if len(seen) >= 2:
        _set_cell_text(seen[0], left_text, bold=bold)
        _set_cell_text(seen[1], right_text, bold=bold)
    elif seen:
        combined = _join_period_desc(left_text, right_text, use_tab=False)
        _set_cell_text(seen[0], combined, bold=bold)
    anchor_tr.addnext(cloned_tr)
    return cloned_tr


def _find_section_heading_above(
    body_paragraphs: list[_AnchorRef],
    *,
    section_name: str,
    before_rank: int,
) -> _AnchorRef | None:
    target_norm = normalize_label(section_name)
    if not target_norm:
        return None
    best: _AnchorRef | None = None
    for ref in body_paragraphs:
        if ref.order_rank >= before_rank:
            break
        if ref.paragraph is not None and normalize_label(ref.paragraph.text) == target_norm:
            best = ref
    return best


def _is_missing_value(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, list):
        return len(value) == 0
    return False


def _schedule_scalar_list(
    *,
    targets: list[dict[str, Any]],
    anchors: dict[str, _AnchorRef],
    label: str,
    items: list[str],
    clones: list[tuple[int, Callable[[], None]]],
    template_id: str | None = None,
    field_key: str = "",
) -> None:
    joined = ", ".join(items)
    for target in targets:
        anchor_id = str(target.get("anchor") or "")
        ref = _resolve_anchor(
            anchors, anchor_id, template_id=template_id, field_key=field_key
        )
        if ref is None:
            continue
        pattern = str(target.get("fill_pattern") or "whole_line")
        if pattern in ("label_value", "table_cell", "inline"):
            _apply_scalar_target(
                ref,
                fill_pattern=pattern,
                placeholder=target.get("placeholder"),
                label=label,
                value=joined,
                template_id=template_id,
                field_key=field_key,
            )
        elif ref.paragraph is not None:
            proto_p = ref.paragraph._p
            is_heading_only = normalize_label(ref.paragraph.text) == normalize_label(label)

            def _do_clone(
                _proto: Any = proto_p,
                _items: list[str] = items,
                _keep_proto: bool = is_heading_only,
            ) -> None:
                cursor = _proto
                for item_text in _items:
                    cursor = _clone_paragraph_after(
                        cursor,
                        _proto,
                        item_text,
                        bold=False if _keep_proto else None,
                    )
                if not _keep_proto:
                    _remove_xml_element(_proto)

            clones.append((ref.order_rank, _do_clone))


def _schedule_section_list(
    *,
    targets: list[dict[str, Any]],
    anchors: dict[str, _AnchorRef],
    label: str,
    dict_items: list[dict[str, Any]],
    allow_bold: bool,
    clones: list[tuple[int, Callable[[], None]]],
    style_proto_ref: _AnchorRef | None = None,
    template_id: str | None = None,
    field_key: str = "",
) -> None:
    for target in targets:
        anchor_id = str(target.get("anchor") or "")
        ref = _resolve_anchor(
            anchors, anchor_id, template_id=template_id, field_key=field_key
        )
        if ref is None:
            continue
        if ref.row is not None and ref.table is not None:
            anchor_tr = ref.row._tr
            proto_tr = (
                style_proto_ref.row._tr
                if style_proto_ref is not None and style_proto_ref.row is not None
                else anchor_tr
            )
            tbl = ref.table

            def _do_clone_table(
                _anchor_tr: Any = anchor_tr,
                _proto_tr: Any = proto_tr,
                _tbl: Table = tbl,
                _items: list[dict[str, Any]] = dict_items,
            ) -> None:
                cursor = _anchor_tr
                for item in _items:
                    period, desc = _extract_section_list_parts(item)
                    bold_override = True if (allow_bold and item.get("is_primary")) else None
                    cursor = _clone_row_after(
                        cursor, _proto_tr, _tbl, period, desc, bold=bold_override
                    )
                _remove_xml_element(_anchor_tr)

            clones.append((ref.order_rank, _do_clone_table))
        elif ref.paragraph is not None:
            anchor_p = ref.paragraph._p
            style_p_ref = (
                style_proto_ref
                if style_proto_ref is not None and style_proto_ref.paragraph is not None
                else ref
            )
            assert style_p_ref.paragraph is not None
            proto_p = style_p_ref.paragraph._p
            use_tab = "\t" in style_p_ref.paragraph.text
            is_heading_only = normalize_label(ref.paragraph.text) == normalize_label(label)

            def _do_clone_para(
                _anchor: Any = anchor_p,
                _proto: Any = proto_p,
                _items: list[dict[str, Any]] = dict_items,
                _use_tab: bool = use_tab,
                _keep_proto: bool = is_heading_only,
            ) -> None:
                cursor = _anchor
                for item in _items:
                    period, desc = _extract_section_list_parts(item)
                    line = _join_period_desc(period, desc, use_tab=_use_tab)
                    if allow_bold and item.get("is_primary"):
                        bold_override: bool | None = True
                    elif _keep_proto:
                        bold_override = False
                    else:
                        bold_override = None
                    cursor = _clone_paragraph_after(cursor, _proto, line, bold=bold_override)
                if not _keep_proto:
                    _remove_xml_element(_anchor)

            clones.append((ref.order_rank, _do_clone_para))


def _schedule_section_nested(
    *,
    targets: list[dict[str, Any]],
    anchors: dict[str, _AnchorRef],
    label: str,
    companies: list[dict[str, Any]],
    clones: list[tuple[int, Callable[[], None]]],
    template_id: str | None = None,
    field_key: str = "",
) -> None:
    for target in targets:
        anchor_id = str(target.get("anchor") or "")
        ref = _resolve_anchor(
            anchors, anchor_id, template_id=template_id, field_key=field_key
        )
        if ref is None:
            continue
        if ref.row is not None and ref.table is not None:
            proto_tr = ref.row._tr
            tbl = ref.table

            def _do_clone_table(
                _proto_tr: Any = proto_tr,
                _tbl: Table = tbl,
                _companies: list[dict[str, Any]] = companies,
            ) -> None:
                cursor = _proto_tr
                for comp in _companies:
                    comp_name = str(comp.get("company") or "").strip()
                    comp_period = str(comp.get("company_period") or "").strip()
                    comp_desc = str(comp.get("company_description") or "").strip()
                    right_header = f"{comp_name} — {comp_desc}" if comp_desc else comp_name
                    cursor = _clone_row_after(
                        cursor, _proto_tr, _tbl, comp_period, right_header, bold=True
                    )
                    for role in comp.get("roles") or []:
                        if not isinstance(role, dict):
                            continue
                        r_period = str(role.get("period") or "").strip()
                        r_title = str(role.get("title") or "").strip()
                        highlights = [
                            str(h).strip()
                            for h in (role.get("highlights") or [])
                            if str(h).strip()
                        ]
                        r_body = "\n".join([r_title, *(f"• {h}" for h in highlights)])
                        cursor = _clone_row_after(
                            cursor, _proto_tr, _tbl, r_period, r_body, bold=False
                        )
                _remove_xml_element(_proto_tr)

            clones.append((ref.order_rank, _do_clone_table))
        elif ref.paragraph is not None:
            proto_p = ref.paragraph._p
            use_tab = "\t" in ref.paragraph.text
            is_heading_only = normalize_label(ref.paragraph.text) == normalize_label(label)

            def _do_clone_para(
                _proto: Any = proto_p,
                _companies: list[dict[str, Any]] = companies,
                _use_tab: bool = use_tab,
                _keep_proto: bool = is_heading_only,
            ) -> None:
                cursor = _proto
                for comp in _companies:
                    comp_name = str(comp.get("company") or "").strip()
                    comp_period = str(comp.get("company_period") or "").strip()
                    comp_desc = str(comp.get("company_description") or "").strip()
                    header_line = _join_period_desc(comp_period, comp_name, use_tab=_use_tab)
                    if header_line:
                        cursor = _clone_paragraph_after(cursor, _proto, header_line, bold=True)
                    if comp_desc:
                        cursor = _clone_paragraph_after(cursor, _proto, comp_desc, bold=False)
                    for role in comp.get("roles") or []:
                        if not isinstance(role, dict):
                            continue
                        r_period = str(role.get("period") or "").strip()
                        r_title = str(role.get("title") or "").strip()
                        role_line = _join_period_desc(r_period, r_title, use_tab=_use_tab)
                        if role_line:
                            cursor = _clone_paragraph_after(cursor, _proto, role_line, bold=False)
                        for highlight in role.get("highlights") or []:
                            h_text = str(highlight).strip()
                            if h_text:
                                cursor = _clone_paragraph_after(
                                    cursor, _proto, f"• {h_text}", bold=False
                                )
                if not _keep_proto:
                    _remove_xml_element(_proto)

            clones.append((ref.order_rank, _do_clone_para))


def _protect_manual_targets(
    template_schema: dict[str, Any],
    anchors: dict[str, _AnchorRef],
    body_paragraphs: list[_AnchorRef],
) -> tuple[dict[str, _AnchorRef], list[_AnchorRef]]:
    """Hide manual-lock target elements from every other render path.

    Manual slots must survive verbatim, but other fields' extra example anchors,
    instruction anchors, cover metadata, or overlapping targets could otherwise delete
    or overwrite them. Refs in the same table row share the row as structural element,
    so a protected row is protected for all of its cells.
    """
    protected: set[Any] = set()
    for field in template_schema.get("fields") or []:
        if not isinstance(field, dict):
            continue
        if field.get("lock") != "manual" and field.get("missing_policy") != "keep_placeholder":
            continue
        for target in field.get("targets") or []:
            if not isinstance(target, dict):
                continue
            ref = anchors.get(str(target.get("anchor") or ""))
            if ref is not None and ref.structural_element is not None:
                protected.add(ref.structural_element)
    if not protected:
        return anchors, body_paragraphs
    kept = {k: r for k, r in anchors.items() if r.structural_element not in protected}
    kept_body = [r for r in body_paragraphs if r.structural_element not in protected]
    return kept, kept_body


def render_candidate_report(
    *,
    template_docx_bytes: bytes,
    template_schema: dict[str, Any],
    extracted_data: dict[str, Any],
    job_title: str,
    hiring_company: str,
    prepared_by_email: str,
    generated_at: datetime,
    template_id: uuid.UUID | str | None = None,
) -> RenderedReport:
    """Deterministically populate a .docx template from TEMPLATE.schema + extracted_data."""
    tpl_id_str = str(template_id) if template_id is not None else None
    document = Document(BytesIO(template_docx_bytes))
    anchors, body_paragraphs = _build_anchor_map(document)
    anchors, body_paragraphs = _protect_manual_targets(template_schema, anchors, body_paragraphs)

    full_name = str(extracted_data.get("full_name") or "").strip()
    field_values: dict[str, Any] = extracted_data.get("fields") or {}
    allow_bold = template_has_bold_instruction(template_schema)
    effective_date_format = template_schema.get("date_format") or template_schema.get(
        "date_format_detected"
    )
    formatted_date = format_report_date(generated_at, effective_date_format)

    # 1. Cover / header metadata (in-place edits only)
    cover_values = {
        "candidate_name": full_name,
        "job_title": job_title,
        "hiring_company": hiring_company,
        "date": formatted_date,
        "prepared_by": prepared_by_email,
    }
    for meta in template_schema.get("cover_metadata") or []:
        if not isinstance(meta, dict):
            continue
        kind = str(meta.get("kind") or "")
        if kind not in cover_values:
            continue
        anchor_id = str(meta.get("anchor") or "")
        cover_key = f"cover:{kind}"
        ref = _resolve_anchor(
            anchors, anchor_id, template_id=tpl_id_str, field_key=cover_key
        )
        if ref is None:
            continue
        _apply_scalar_target(
            ref,
            fill_pattern=str(meta.get("fill_pattern") or "whole_line"),
            placeholder=meta.get("placeholder"),
            label=str(meta.get("label") or kind),
            value=cover_values[kind],
            template_id=tpl_id_str,
            field_key=cover_key,
        )

    # Structural operations queued with order_rank and executed bottom-to-top.
    deletions: dict[int, tuple[int, Any]] = {}
    clones: list[tuple[int, Callable[[], None]]] = []
    blank_fields: list[str] = []

    def _schedule_delete(ref: _AnchorRef | None) -> None:
        if ref is not None and ref.structural_element is not None:
            deletions[id(ref.structural_element)] = (ref.order_rank, ref.structural_element)

    def _record_blank(label: str) -> None:
        if label and label not in blank_fields:
            blank_fields.append(label)

    # 2. Strip all active generator instruction paragraphs (D3)
    instruction_anchor_ids: set[str] = set()
    for inst in template_schema.get("instructions") or []:
        if not isinstance(inst, dict) or inst.get("dismissed"):
            continue
        inst_key = f"instruction:{inst.get('id') or 'unknown'}"
        for anchor_id in inst.get("anchors") or []:
            aid = str(anchor_id)
            instruction_anchor_ids.add(aid)
            _schedule_delete(
                _resolve_anchor(anchors, aid, template_id=tpl_id_str, field_key=inst_key)
            )

    section_kept_count: dict[str, int] = {}
    section_removed_min_rank: dict[str, int] = {}

    # 3. Populate CV fields and queue structural deletions / XML node clones
    for field in template_schema.get("fields") or []:
        if not isinstance(field, dict) or field.get("dismissed"):
            continue

        lock = field.get("lock")
        field_key = str(field.get("key") or "")
        label = str(field.get("label") or field_key).strip()
        section = str(field.get("section") or "").strip() or None
        kind = str(field.get("kind") or "single")
        missing_policy = str(field.get("missing_policy") or "leave_blank")
        targets = [t for t in (field.get("targets") or []) if isinstance(t, dict)]
        extra_anchors = [str(a) for a in (field.get("extra_example_anchors") or [])]

        if lock == "manual" or missing_policy == "keep_placeholder":
            if section:
                section_kept_count[section] = section_kept_count.get(section, 0) + 1
            continue

        for extra_id in extra_anchors:
            _schedule_delete(
                _resolve_anchor(anchors, extra_id, template_id=tpl_id_str, field_key=field_key)
            )

        value = field_values.get(field_key)
        if _is_missing_value(value):
            effective_policy = "leave_blank" if lock == "contact" else missing_policy
            if effective_policy == "remove_line":
                min_rank: int | None = None
                for target in targets:
                    ref = _resolve_anchor(
                        anchors,
                        str(target.get("anchor") or ""),
                        template_id=tpl_id_str,
                        field_key=field_key,
                    )
                    if ref is not None:
                        _schedule_delete(ref)
                        if min_rank is None or ref.order_rank < min_rank:
                            min_rank = ref.order_rank
                if kind in ("section_list", "section_nested") and min_rank is not None:
                    heading = _find_section_heading_above(
                        body_paragraphs,
                        section_name=section or label,
                        before_rank=min_rank,
                    )
                    _schedule_delete(heading)
                    continue
                if kind == "list" and min_rank is not None:
                    # A list shown as its own heading + one value line (e.g. "Core
                    # Competencies") must lose the heading too, not leave it orphaned.
                    _schedule_delete(
                        _find_section_heading_above(
                            body_paragraphs, section_name=label, before_rank=min_rank
                        )
                    )
                if section and min_rank is not None:
                    prev = section_removed_min_rank.get(section)
                    section_removed_min_rank[section] = (
                        min(prev, min_rank) if prev is not None else min_rank
                    )
            else:
                _record_blank(label)
                if section:
                    section_kept_count[section] = section_kept_count.get(section, 0) + 1
                for target in targets:
                    ref = _resolve_anchor(
                        anchors,
                        str(target.get("anchor") or ""),
                        template_id=tpl_id_str,
                        field_key=field_key,
                    )
                    if ref is None:
                        continue
                    is_heading = (
                        kind in ("list", "section_list", "section_nested")
                        and ref.paragraph is not None
                        and normalize_label(ref.paragraph.text) == normalize_label(label)
                    )
                    if is_heading:
                        continue
                    if kind in ("section_list", "section_nested") and ref.row is not None:
                        # Repeating sections own their whole prototype row: clear every
                        # cell so sibling example text (e.g. a sample degree) cannot leak.
                        for cell in ref.row.cells:
                            _set_cell_text(cell, "")
                        continue
                    _apply_scalar_target(
                        ref,
                        fill_pattern=str(target.get("fill_pattern") or "whole_line"),
                        placeholder=target.get("placeholder"),
                        label=label,
                        value="",
                        template_id=tpl_id_str,
                        field_key=field_key,
                    )
            continue

        if section:
            section_kept_count[section] = section_kept_count.get(section, 0) + 1

        if kind == "single":
            text_value = str(value).strip()
            for target in targets:
                ref = _resolve_anchor(
                    anchors,
                    str(target.get("anchor") or ""),
                    template_id=tpl_id_str,
                    field_key=field_key,
                )
                if ref is not None:
                    _apply_scalar_target(
                        ref,
                        fill_pattern=str(target.get("fill_pattern") or "whole_line"),
                        placeholder=target.get("placeholder"),
                        label=label,
                        value=text_value,
                        template_id=tpl_id_str,
                        field_key=field_key,
                    )
        elif kind == "list":
            _schedule_scalar_list(
                targets=targets,
                anchors=anchors,
                label=label,
                items=[str(v).strip() for v in value if str(v).strip()],
                clones=clones,
                template_id=tpl_id_str,
                field_key=field_key,
            )
        elif kind == "section_list":
            # If the primary target also holds an editorial instruction, borrow styling
            # from the first non-instruction example anchor so cloned rows stay body-styled.
            style_proto_ref: _AnchorRef | None = None
            first_anchor = str(targets[0].get("anchor") or "") if targets else ""
            if first_anchor in instruction_anchor_ids:
                for extra_id in extra_anchors:
                    if extra_id not in instruction_anchor_ids and extra_id in anchors:
                        style_proto_ref = anchors[extra_id]
                        break
            _schedule_section_list(
                targets=targets,
                anchors=anchors,
                label=label,
                dict_items=[item for item in value if isinstance(item, dict)],
                allow_bold=allow_bold,
                clones=clones,
                style_proto_ref=style_proto_ref,
                template_id=tpl_id_str,
                field_key=field_key,
            )
        elif kind == "section_nested":
            _schedule_section_nested(
                targets=targets,
                anchors=anchors,
                label=label,
                companies=[c for c in value if isinstance(c, dict)],
                clones=clones,
                template_id=tpl_id_str,
                field_key=field_key,
            )

    # 4. Drop headings of scalar sections where every single field was removed (FR-13)
    for section_name, min_rank in section_removed_min_rank.items():
        if section_kept_count.get(section_name, 0) == 0:
            heading = _find_section_heading_above(
                body_paragraphs,
                section_name=section_name,
                before_rank=min_rank,
            )
            _schedule_delete(heading)

    # 5. Execute all structural mutations in reverse document order (bottom-to-top).
    # With reverse=True, prio=1 runs BEFORE prio=0 at the same order_rank so clones
    # execute while an overlapping instruction/prototype anchor is still attached.
    operations: list[tuple[int, int, Callable[[], None]]] = []
    for rank, fn in clones:
        operations.append((rank, 1, fn))
    for rank, xml_el in deletions.values():
        operations.append((rank, 0, lambda _el=xml_el: _remove_xml_element(_el)))

    operations.sort(key=lambda op: (op[0], op[1]), reverse=True)
    for _rank, _prio, op_fn in operations:
        op_fn()

    for tbl in list(document.tables):
        if len(tbl.rows) == 0:
            _remove_xml_element(tbl._tbl)

    output = BytesIO()
    document.save(output)
    return RenderedReport(docx_bytes=output.getvalue(), blank_fields=tuple(blank_fields))
