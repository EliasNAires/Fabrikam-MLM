from dataclasses import dataclass
from io import BytesIO
from typing import Literal
from zipfile import BadZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table
from docx.text.paragraph import Paragraph

TemplateParseErrorCode = Literal["not_docx", "unreadable", "no_fields"]


class TemplateParseError(Exception):
    """Structured parse error raised when an uploaded .docx template cannot be processed."""

    def __init__(self, code: TemplateParseErrorCode, message: str) -> None:
        super().__init__(message)
        self.code: TemplateParseErrorCode = code
        self.message = message


@dataclass(frozen=True)
class OutlineItem:
    index: str
    kind: Literal["paragraph", "table_cell", "header_paragraph", "footer_paragraph"]
    text: str
    style: str | None = None
    has_tab: bool = False
    is_bold: bool = False
    table_index: int | None = None
    row_index: int | None = None
    col_index: int | None = None


@dataclass(frozen=True)
class DocxOutline:
    file_name: str
    items: tuple[OutlineItem, ...]

    def render_for_prompt(self) -> str:
        lines: list[str] = []
        for item in self.items:
            tags: list[str] = []
            if item.style and item.style != "Normal":
                tags.append(item.style)
            if item.is_bold:
                tags.append("bold")
            if item.has_tab:
                tags.append("tab")
            meta = f" [{', '.join(tags)}]" if tags else ""
            display_text = item.text.replace("\t", "\\t")
            lines.append(f'{item.index}{meta}: "{display_text}"')
        return "\n".join(lines)


def _paragraph_is_bold(paragraph: Paragraph) -> bool:
    non_empty_runs = [run for run in paragraph.runs if run.text.strip()]
    if non_empty_runs and all(bool(run.bold) for run in non_empty_runs):
        return True
    style_name = paragraph.style.name if paragraph.style is not None else ""
    return bool(style_name and style_name.lower().startswith("heading"))


def _paragraph_style(paragraph: Paragraph) -> str | None:
    if paragraph.style is None:
        return None
    return paragraph.style.name


def _collect_section_part(
    items: list[OutlineItem],
    paragraphs: list[Paragraph],
    *,
    prefix: str,
    kind: Literal["header_paragraph", "footer_paragraph"],
) -> None:
    for p_idx, paragraph in enumerate(paragraphs):
        text = paragraph.text
        if text.strip():
            items.append(
                OutlineItem(
                    index=f"{prefix}_p{p_idx}",
                    kind=kind,
                    text=text,
                    style=_paragraph_style(paragraph),
                    has_tab="\t" in text,
                    is_bold=_paragraph_is_bold(paragraph),
                )
            )


def extract_docx_outline(docx_bytes: bytes, file_name: str) -> DocxOutline:
    """Validate a .docx file and walk its XML structure into a numbered outline."""
    if not file_name.lower().endswith(".docx"):
        raise TemplateParseError(
            code="not_docx",
            message=f'"{file_name}" isn\'t a Word .docx file.',
        )

    if not docx_bytes:
        raise TemplateParseError(
            code="unreadable",
            message=f'"{file_name}" is empty or could not be opened as a Word document.',
        )

    try:
        document = Document(BytesIO(docx_bytes))
    except (BadZipFile, PackageNotFoundError, KeyError, ValueError, OSError) as exc:
        raise TemplateParseError(
            code="unreadable",
            message=f'"{file_name}" could not be read as a valid Word .docx file.',
        ) from exc
    except Exception as exc:
        raise TemplateParseError(
            code="unreadable",
            message=f'"{file_name}" contains unreadable Word XML.',
        ) from exc

    items: list[OutlineItem] = []

    for section_idx, section in enumerate(document.sections):
        if section_idx == 0 or not section.header.is_linked_to_previous:
            _collect_section_part(
                items,
                list(section.header.paragraphs),
                prefix=f"h{section_idx}",
                kind="header_paragraph",
            )
        if section_idx == 0 or not section.footer.is_linked_to_previous:
            _collect_section_part(
                items,
                list(section.footer.paragraphs),
                prefix=f"f{section_idx}",
                kind="footer_paragraph",
            )

    paragraph_idx = 0
    table_idx = 0

    for block in document.iter_inner_content():
        if isinstance(block, Paragraph):
            text = block.text
            if text.strip():
                items.append(
                    OutlineItem(
                        index=f"p{paragraph_idx}",
                        kind="paragraph",
                        text=text,
                        style=_paragraph_style(block),
                        has_tab="\t" in text,
                        is_bold=_paragraph_is_bold(block),
                    )
                )
            paragraph_idx += 1
        elif isinstance(block, Table):
            for row_idx, row in enumerate(block.rows):
                seen_tcs: set[int] = set()
                row_cells: list[tuple[int, str, bool]] = []
                for col_idx, cell in enumerate(row.cells):
                    tc_id = id(cell._tc)
                    if tc_id in seen_tcs:
                        continue
                    seen_tcs.add(tc_id)
                    cell_text = cell.text.strip()
                    cell_bold = any(
                        _paragraph_is_bold(p) for p in cell.paragraphs if p.text.strip()
                    )
                    row_cells.append((col_idx, cell_text, cell_bold))

                if any(cell_text for _, cell_text, _ in row_cells):
                    for col_idx, cell_text, cell_bold in row_cells:
                        items.append(
                            OutlineItem(
                                index=f"t{table_idx}_r{row_idx}_c{col_idx}",
                                kind="table_cell",
                                text=cell_text,
                                has_tab="\t" in cell_text,
                                is_bold=cell_bold,
                                table_index=table_idx,
                                row_index=row_idx,
                                col_index=col_idx,
                            )
                        )
            table_idx += 1

    return DocxOutline(file_name=file_name, items=tuple(items))
