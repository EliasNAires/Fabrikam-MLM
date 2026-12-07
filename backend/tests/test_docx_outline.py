from io import BytesIO

import pytest
from docx import Document

from app.services.docx_outline import TemplateParseError, extract_docx_outline


def _build_docx_bytes(builder) -> bytes:
    doc = Document()
    builder(doc)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_rejects_non_docx_extension() -> None:
    with pytest.raises(TemplateParseError) as exc_info:
        extract_docx_outline(b"not a docx", "report.pdf")

    assert exc_info.value.code == "not_docx"


def test_rejects_corrupt_docx_bytes() -> None:
    with pytest.raises(TemplateParseError) as exc_info:
        extract_docx_outline(b"PK\x03\x04corrupted-garbage", "broken.docx")

    assert exc_info.value.code == "unreadable"


def test_extracts_body_paragraphs_and_tables_in_document_order_with_exact_indices() -> None:
    def _build(doc: Document) -> None:
        doc.add_paragraph("CONFIDENTIAL")
        # Empty spacing paragraph at p1 — indices must still match doc.paragraphs
        doc.add_paragraph("")
        doc.add_paragraph("Anna Lindqvist")
        doc.add_paragraph("Prepared by:\tconsultant@fabrikam.example")
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Mobile"
        table.cell(0, 1).text = ""
        table.cell(1, 0).text = "Email"
        table.cell(1, 1).text = "anna@example.com"
        doc.add_paragraph("Confidential for [Client Name]")

    outline = extract_docx_outline(_build_docx_bytes(_build), "template.docx")

    indices = [item.index for item in outline.items]
    assert indices == [
        "p0",
        "p2",
        "p3",
        "t0_r0_c0",
        "t0_r0_c1",
        "t0_r1_c0",
        "t0_r1_c1",
        "p4",
    ]

    by_index = {item.index: item for item in outline.items}
    assert by_index["p0"].text == "CONFIDENTIAL"
    assert by_index["p2"].text == "Anna Lindqvist"
    assert by_index["p3"].has_tab is True
    assert by_index["t0_r0_c0"].text == "Mobile"
    assert by_index["t0_r0_c1"].text == ""
    assert by_index["p4"].text == "Confidential for [Client Name]"


def test_extracts_header_and_footer_paragraphs() -> None:
    def _build(doc: Document) -> None:
        section = doc.sections[0]
        section.header.paragraphs[0].text = "Fabrikam Executive Search · Confidential"
        section.footer.paragraphs[0].text = "Prepared for [Hiring Company]"
        doc.add_paragraph("Candidate Profile")

    outline = extract_docx_outline(_build_docx_bytes(_build), "header_footer.docx")

    by_index = {item.index: item for item in outline.items}
    assert by_index["h0_p0"].text == "Fabrikam Executive Search · Confidential"
    assert by_index["f0_p0"].text == "Prepared for [Hiring Company]"
    assert by_index["p0"].text == "Candidate Profile"


def test_render_for_prompt_includes_indices_and_text() -> None:
    def _build(doc: Document) -> None:
        doc.add_paragraph("Candidate Name")
        table = doc.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Phone"
        table.cell(0, 1).text = ""

    outline = extract_docx_outline(_build_docx_bytes(_build), "sample.docx")
    rendered = outline.render_for_prompt()

    assert "p0:" in rendered
    assert "Candidate Name" in rendered
    assert "t0_r0_c0:" in rendered
    assert "Phone" in rendered
    assert "t0_r0_c1:" in rendered
