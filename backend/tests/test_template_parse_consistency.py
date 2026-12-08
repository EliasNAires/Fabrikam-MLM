"""Template reads with skipped placeholders are retried and the most complete read wins."""

from io import BytesIO
from typing import Any

from docx import Document

from app.services.docx_outline import extract_docx_outline
from app.services.templates import parse_and_match_template, template_parse_coverage_gaps


def _docx() -> bytes:
    doc = Document()
    doc.add_paragraph("Candidate: [Candidate Name]")  # p0
    doc.add_paragraph("Email: [Email]")  # p1
    doc.add_paragraph("Fabrikam confidential")  # p2 (boilerplate, no placeholder)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _field(anchor: str) -> dict[str, Any]:
    return {
        "label": "Email",
        "kind": "single",
        "targets": [
            {
                "anchor": anchor,
                "label_anchor": None,
                "fill_pattern": "label_value",
                "placeholder": "[Email]",
            }
        ],
        "extra_example_anchors": [],
        "lock": None,
        "default_rule": "leave_blank",
    }


INCOMPLETE = {
    "date_format": None,
    "cover_metadata": [],
    "fields": [_field("p1")],
    "instructions": [],
}
COMPLETE = {
    "date_format": None,
    "cover_metadata": [
        {
            "kind": "candidate_name",
            "label": "Candidate",
            "anchor": "p0",
            "fill_pattern": "inline",
            "placeholder": "[Candidate Name]",
        }
    ],
    "fields": [_field("p1")],
    "instructions": [],
}


class SequenceAI:
    def __init__(self, reads: list[dict[str, Any]]) -> None:
        self.reads = reads
        self.parse_calls = 0

    async def generate_structured(
        self, *, instructions: str, input_text: str, schema: dict[str, Any]
    ) -> dict[str, Any]:
        if schema.get("title") == "TemplateFieldMatches":
            return {"matches": []}
        read = self.reads[min(self.parse_calls, len(self.reads) - 1)]
        self.parse_calls += 1
        return read


def test_coverage_gaps_flags_skipped_placeholder_and_missing_candidate_name() -> None:
    outline = extract_docx_outline(_docx(), "t.docx")
    assert template_parse_coverage_gaps(outline, COMPLETE) == 0
    # p0 placeholder unreferenced + no candidate_name slot
    assert template_parse_coverage_gaps(outline, INCOMPLETE) == 2


async def test_incomplete_read_is_retried_and_complete_read_kept() -> None:
    ai = SequenceAI([INCOMPLETE, COMPLETE])
    draft = await parse_and_match_template(
        docx_bytes=_docx(), file_name="t.docx", active_schema=None, ai_client=ai
    )
    assert ai.parse_calls == 2
    assert [c.kind for c in draft.cover_metadata] == ["candidate_name"]


async def test_complete_first_read_makes_one_call() -> None:
    ai = SequenceAI([COMPLETE])
    await parse_and_match_template(
        docx_bytes=_docx(), file_name="t.docx", active_schema=None, ai_client=ai
    )
    assert ai.parse_calls == 1


async def test_retries_are_capped_and_best_read_wins() -> None:
    ai = SequenceAI([INCOMPLETE, INCOMPLETE, INCOMPLETE, COMPLETE])
    draft = await parse_and_match_template(
        docx_bytes=_docx(), file_name="t.docx", active_schema=None, ai_client=ai
    )
    assert ai.parse_calls == 3
    assert draft.cover_metadata == ()
