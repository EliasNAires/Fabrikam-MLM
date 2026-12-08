from datetime import UTC, datetime
from io import BytesIO
from typing import Any

import pytest
from docx import Document
from docx.shared import Pt, RGBColor

from app.services.docx_renderer import format_report_date, render_candidate_report


def _save_doc(doc: Document) -> bytes:
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.mark.parametrize(
    "bypass", ["extra_example_anchors", "instruction", "cover_metadata", "remove_line"]
)
def test_manual_placeholder_survives_overlapping_anchors(bypass: str) -> None:
    placeholder = "[Consultant to complete manually.]"
    doc = Document()
    doc.add_paragraph("Comments")  # p0
    doc.add_paragraph(placeholder)  # p1
    doc.add_paragraph("Education")  # p2
    doc.add_paragraph("Example degree")  # p3
    schema: dict[str, Any] = {
        "fields": [
            {
                "key": "comments",
                "label": "Comments",
                "kind": "single",
                "lock": "manual",
                "missing_policy": "leave_blank",
                "targets": [{"anchor": "p1", "fill_pattern": "whole_line"}],
            }
        ],
    }
    if bypass == "extra_example_anchors":
        schema["fields"].append(
            {
                "key": "education",
                "label": "Education",
                "kind": "section_list",
                "section": "Education",
                "targets": [{"anchor": "p3", "fill_pattern": "whole_line"}],
                "extra_example_anchors": ["p1"],
                "missing_policy": "remove_line",
            }
        )
    elif bypass == "instruction":
        schema["instructions"] = [{"text": "Remove this instruction", "anchors": ["p1"]}]
    elif bypass == "cover_metadata":
        schema["cover_metadata"] = [
            {"kind": "candidate_name", "anchor": "p1", "fill_pattern": "whole_line"}
        ]
    elif bypass == "remove_line":
        schema["fields"].append(
            {
                "key": "missing_scalar",
                "label": "Missing scalar",
                "kind": "single",
                "lock": None,
                "missing_policy": "remove_line",
                "targets": [{"anchor": "p1", "fill_pattern": "whole_line"}],
            }
        )

    rendered = render_candidate_report(
        template_docx_bytes=_save_doc(doc),
        template_schema=schema,
        extracted_data={"full_name": "Nora Lind", "fields": {}},
        job_title="CEO",
        hiring_company="Acme",
        prepared_by_email="mgr@fabrikam.example",
        generated_at=datetime(2026, 12, 7, 10, 0, tzinfo=UTC),
    )

    out_doc = Document(BytesIO(rendered.docx_bytes))
    assert placeholder in [p.text for p in out_doc.paragraphs]


def test_missing_list_remove_line_removes_only_matching_heading_and_value() -> None:
    cases = [
        (
            "core_competencies",
            "Core Competencies",
            "whole_line",
            [
                "Core Competencies",
                "Enterprise Redesign, Portfolio Governance",
                "Languages",
                "English, French",
            ],
            ["Languages", "English, French", "Role:\tCFO"],
        ),
        (
            "languages",
            "Languages",
            "label_value",
            ["Languages used across international teams", "Languages:\tEnglish"],
            ["Languages used across international teams", "Role:\tCFO"],
        ),
    ]
    for key, label, fill_pattern, paragraphs, expected in cases:
        doc = Document()
        for text in paragraphs:
            doc.add_paragraph(text)
        doc.add_paragraph("Role:\tExample role")
        schema: dict[str, Any] = {
            "fields": [
                {
                    "key": key,
                    "label": label,
                    "kind": "list",
                    "missing_policy": "remove_line",
                    "targets": [{"anchor": "p1", "fill_pattern": fill_pattern}],
                },
                {
                    "key": "role",
                    "label": "Role",
                    "kind": "single",
                    "targets": [{"anchor": f"p{len(paragraphs)}", "fill_pattern": "label_value"}],
                },
            ],
        }

        rendered = render_candidate_report(
            template_docx_bytes=_save_doc(doc),
            template_schema=schema,
            extracted_data={"full_name": "Nora Lind", "fields": {key: [], "role": "CFO"}},
            job_title="CEO",
            hiring_company="Acme",
            prepared_by_email="mgr@fabrikam.example",
            generated_at=datetime(2026, 12, 7, 10, 0, tzinfo=UTC),
        )

        out_doc = Document(BytesIO(rendered.docx_bytes))
        assert [p.text for p in out_doc.paragraphs] == expected, key
        assert rendered.blank_fields == ()


def _build_synthetic_template_docx() -> tuple[bytes, dict[str, Any]]:
    """Build a realistic unseen synthetic .docx exercising all 4 fill patterns, headers,
    multi-anchor targets, tables, repeating lists, nested career blocks, locks, and instructions."""
    doc = Document()

    # Header: h0_p0
    header_p = doc.sections[0].header.paragraphs[0]
    header_run = header_p.add_run("Candidate Name")
    header_run.font.size = Pt(9)
    header_run.font.color.rgb = RGBColor(0x1E, 0x3A, 0x5F)

    # p0: Cover candidate name (whole_line)
    p0 = doc.add_paragraph()
    r0 = p0.add_run("Anna Lindqvist")
    r0.bold = True
    r0.font.size = Pt(18)

    # p1: Inline confidentiality notice split across multiple runs!
    p1 = doc.add_paragraph()
    r1a = p1.add_run("Confidential for [Client ")
    r1a.italic = True
    r1a.font.color.rgb = RGBColor(0x1E, 0x3A, 0x5F)
    p1.add_run("Name] — ")
    p1.add_run("strictly private.")

    # p2: Job title (label_value)
    p2 = doc.add_paragraph()
    p2_lbl = p2.add_run("Position:\t")
    p2_lbl.bold = True
    p2.add_run("Chief Operating Officer")

    # p3: Date (label_value)
    doc.add_paragraph("Date:\t2 November 2026")

    # p4: Prepared by (label_value)
    doc.add_paragraph("Prepared by: consultant@fabrikam.example")

    # p5: Summary Email (multi-anchor target #1)
    doc.add_paragraph("Email:\tanna@example.com")

    # Table 0: Personal Details
    table = doc.add_table(rows=4, cols=2)
    table.rows[0].cells[0].text = "Email"
    table.rows[0].cells[1].text = "anna@example.com"
    table.rows[1].cells[0].text = "Mobile"
    table.rows[1].cells[1].text = "+46 70 000 0000"
    table.rows[2].cells[0].text = "Marital status"
    table.rows[2].cells[1].text = "Married"
    table.rows[3].cells[0].text = "Nationality"
    table.rows[3].cells[1].text = "Swedish"

    # p6: Education heading
    doc.add_paragraph("Education")
    # p7: Generator instruction (must be stripped)
    doc.add_paragraph("List Education oldest-first and bold the most important degree.")
    # p8: Prototype education row
    p8 = doc.add_paragraph()
    r8 = p8.add_run("2010 - 2012\tExample Degree, Example University")
    r8.font.size = Pt(10)
    # p9: Extra example row (must be deleted)
    doc.add_paragraph("2006 - 2010\tSecond Example Degree")

    # p10: Optional section heading (Board Memberships)
    doc.add_paragraph("Board Memberships")
    # p11: Prototype board row
    doc.add_paragraph("2020 - Present\tExample Board")

    # p12: Professional Career heading
    doc.add_paragraph("Professional Career")
    # p13: Prototype career row
    p13 = doc.add_paragraph()
    r13 = p13.add_run("2018 - Present\tExample Company — Example Role")
    r13.font.size = Pt(10)
    # p14: Extra example career row (must be deleted)
    doc.add_paragraph("2015 - 2018\tOlder Example Company — Role")

    # p15: Manual Comments slot (kept verbatim, excluded from blank_fields)
    doc.add_paragraph("[Write your comments on the candidate here.]")

    schema: dict[str, Any] = {
        "date_format": "D MMMM YYYY",
        "cover_metadata": [
            {
                "kind": "candidate_name",
                "label": "Candidate Name",
                "anchor": "h0_p0",
                "fill_pattern": "whole_line",
                "placeholder": None,
            },
            {
                "kind": "candidate_name",
                "label": "Candidate Name",
                "anchor": "p0",
                "fill_pattern": "whole_line",
                "placeholder": None,
            },
            {
                "kind": "hiring_company",
                "label": "Hiring Company",
                "anchor": "p1",
                "fill_pattern": "inline",
                "placeholder": "[Client Name]",
            },
            {
                "kind": "job_title",
                "label": "Job Title",
                "anchor": "p2",
                "fill_pattern": "label_value",
                "placeholder": None,
            },
            {
                "kind": "date",
                "label": "Date",
                "anchor": "p3",
                "fill_pattern": "label_value",
                "placeholder": None,
            },
            {
                "kind": "prepared_by",
                "label": "Prepared by",
                "anchor": "p4",
                "fill_pattern": "label_value",
                "placeholder": None,
            },
        ],
        "fields": [
            {
                "key": "email",
                "label": "Email",
                "kind": "single",
                "kind_label": "Contact detail",
                "section": "Personal Details",
                "targets": [
                    {
                        "anchor": "p5",
                        "label_anchor": None,
                        "fill_pattern": "label_value",
                        "placeholder": None,
                    },
                    {
                        "anchor": "t0_r0_c1",
                        "label_anchor": "t0_r0_c0",
                        "fill_pattern": "table_cell",
                        "placeholder": None,
                    },
                ],
                "extra_example_anchors": [],
                "lock": "contact",
                "missing_policy": "leave_blank",
            },
            {
                "key": "mobile",
                "label": "Mobile",
                "kind": "single",
                "kind_label": "Contact detail",
                "section": "Personal Details",
                "targets": [
                    {
                        "anchor": "t0_r1_c1",
                        "label_anchor": "t0_r1_c0",
                        "fill_pattern": "table_cell",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": "contact",
                "missing_policy": "leave_blank",
            },
            {
                "key": "marital_status",
                "label": "Marital status",
                "kind": "single",
                "kind_label": "Single value",
                "section": "Personal Details",
                "targets": [
                    {
                        "anchor": "t0_r2_c1",
                        "label_anchor": "t0_r2_c0",
                        "fill_pattern": "table_cell",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": None,
                "missing_policy": "remove_line",
            },
            {
                "key": "nationality",
                "label": "Nationality",
                "kind": "single",
                "kind_label": "Single value",
                "section": "Personal Details",
                "targets": [
                    {
                        "anchor": "t0_r3_c1",
                        "label_anchor": "t0_r3_c0",
                        "fill_pattern": "table_cell",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": None,
                "missing_policy": "leave_blank",
            },
            {
                "key": "education",
                "label": "Education",
                "kind": "section_list",
                "kind_label": "Section · list",
                "section": "Education",
                "targets": [
                    {
                        "anchor": "p8",
                        "label_anchor": None,
                        "fill_pattern": "whole_line",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": ["p9"],
                "lock": None,
                "missing_policy": "leave_blank",
            },
            {
                "key": "board_memberships",
                "label": "Board Memberships",
                "kind": "section_list",
                "kind_label": "Section · list",
                "section": "Board Memberships",
                "targets": [
                    {
                        "anchor": "p11",
                        "label_anchor": None,
                        "fill_pattern": "whole_line",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": None,
                "missing_policy": "remove_line",
            },
            {
                "key": "professional_career",
                "label": "Professional Career",
                "kind": "section_nested",
                "kind_label": "Section · nested list",
                "section": "Professional Career",
                "targets": [
                    {
                        "anchor": "p13",
                        "label_anchor": None,
                        "fill_pattern": "whole_line",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": ["p14"],
                "lock": None,
                "missing_policy": "leave_blank",
            },
            {
                "key": "comments",
                "label": "Comments",
                "kind": "single",
                "kind_label": "Filled in by hand",
                "section": "Comments",
                "targets": [
                    {
                        "anchor": "p15",
                        "label_anchor": None,
                        "fill_pattern": "whole_line",
                        "placeholder": "[Write your comments on the candidate here.]",
                    }
                ],
                "extra_example_anchors": [],
                "lock": "manual",
                "missing_policy": "keep_placeholder",
            },
        ],
        "instructions": [
            {
                "id": "inst_1",
                "text": "List Education oldest-first and bold the most important degree.",
                "anchors": ["p7"],
            }
        ],
    }

    return _save_doc(doc), schema


def test_date_format_supports_tokens_strftime_and_fallback() -> None:
    dt = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
    assert format_report_date(dt, "D MMMM YYYY") == "6 December 2026"
    assert format_report_date(dt, "MMMM YYYY") == "December 2026"
    assert format_report_date(dt, "%B %Y") == "December 2026"
    assert format_report_date(dt, None) == "6 December 2026"
    assert format_report_date(dt, "not-a-valid-date-format") == "6 December 2026"


def test_renders_all_patterns_cloning_missing_rules_locks_and_strips_instructions() -> None:
    template_bytes, schema = _build_synthetic_template_docx()
    extracted = {
        "full_name": "Elena Lindholm",
        "current_role": "Chief Financial Officer",
        "current_company": "Nordic Grid AB",
        "fields": {
            "email": "elena@example.test",
            "mobile": None,  # lock: contact -> kept blank + in blank_fields
            "marital_status": None,  # remove_line -> row deleted, NOT in blank_fields
            "nationality": None,  # leave_blank -> kept blank + in blank_fields
            "education": [
                {
                    "period": "2008 – 2010",
                    "title": "MSc Finance",
                    "details": "Stockholm School of Economics",
                    "is_primary": True,
                },
                {
                    "period": "2005 – 2008",
                    "title": "BSc Economics",
                    "details": "Uppsala University",
                    "is_primary": False,
                },
            ],
            "board_memberships": [],  # remove_line -> empty section heading + example row deleted
            "professional_career": [
                {
                    "company": "Nordic Grid AB",
                    "company_period": "2020 – Present",
                    "company_description": "Energy transmission operator",
                    "roles": [
                        {
                            "period": "2022 – Present",
                            "title": "Chief Financial Officer",
                            "highlights": ["Led EUR 1.2B refinancing."],
                        },
                        {
                            "period": "2020 – 2022",
                            "title": "VP Group Treasury",
                            "highlights": ["Built treasury risk team."],
                        },
                    ],
                }
            ],
        },
    }

    rendered = render_candidate_report(
        template_docx_bytes=template_bytes,
        template_schema=schema,
        extracted_data=extracted,
        job_title="Group CFO",
        hiring_company="Contoso Energy",
        prepared_by_email="clara.whitfield@fabrikam.example",
        generated_at=datetime(2026, 12, 6, 14, 0, tzinfo=UTC),
    )

    assert list(rendered.blank_fields) == ["Mobile", "Nationality"]

    out_doc = Document(BytesIO(rendered.docx_bytes))

    # Header and cover metadata populated with run style preserved
    header_p = out_doc.sections[0].header.paragraphs[0]
    assert header_p.text == "Elena Lindholm"
    assert header_p.runs[0].font.color.rgb == RGBColor(0x1E, 0x3A, 0x5F)

    body_texts = [p.text for p in out_doc.paragraphs]
    assert body_texts[0] == "Elena Lindholm"
    assert out_doc.paragraphs[0].runs[0].bold is True

    # Run-split inline replacement worked and kept first run style
    assert body_texts[1] == "Confidential for Contoso Energy — strictly private."
    assert out_doc.paragraphs[1].runs[0].italic is True
    assert out_doc.paragraphs[1].runs[0].font.color.rgb == RGBColor(0x1E, 0x3A, 0x5F)

    assert body_texts[2] == "Position:\tGroup CFO"
    assert out_doc.paragraphs[2].runs[0].bold is True
    assert body_texts[3] == "Date:\t6 December 2026"
    assert body_texts[4] == "Prepared by: clara.whitfield@fabrikam.example"

    # Multi-anchor Email populated in BOTH summary line and table cell
    assert body_texts[5] == "Email:\telena@example.test"
    table = out_doc.tables[0]
    row_map = {row.cells[0].text.strip(): row.cells[1].text.strip() for row in table.rows}
    assert row_map["Email"] == "elena@example.test"
    assert row_map["Mobile"] == ""  # contact locked leave_blank
    assert "Marital status" not in row_map  # remove_line deleted table row
    assert row_map["Nationality"] == ""  # leave_blank

    # Generator instruction stripped; prototype/extra example rows deleted
    all_text = "\n".join(body_texts)
    assert "bold the most important degree" not in all_text
    assert "Example Degree" not in all_text
    assert "Second Example Degree" not in all_text
    assert "Older Example Company" not in all_text

    # Empty optional section ("Board Memberships") removed cleanly
    assert "Board Memberships" not in all_text
    assert "Example Board" not in all_text

    # Education cloned with template-scoped bolding on is_primary=True only
    msc_para = next(p for p in out_doc.paragraphs if "MSc Finance" in p.text)
    bsc_para = next(p for p in out_doc.paragraphs if "BSc Economics" in p.text)
    assert all(r.bold is True for r in msc_para.runs if r.text.strip())
    assert not any(r.bold is True for r in bsc_para.runs if r.text.strip())

    # Nested career block rendered both roles + highlights
    assert "Nordic Grid AB" in all_text
    assert "Chief Financial Officer" in all_text
    assert "VP Group Treasury" in all_text
    assert "EUR 1.2B refinancing" in all_text

    # Manual slot preserved 100% verbatim
    assert "[Write your comments on the candidate here.]" in body_texts


def test_skips_bolding_when_template_has_no_bold_instruction() -> None:
    template_bytes, schema = _build_synthetic_template_docx()
    schema["instructions"] = []

    rendered = render_candidate_report(
        template_docx_bytes=template_bytes,
        template_schema=schema,
        extracted_data={
            "full_name": "Samira Patel",
            "current_role": "CTO",
            "current_company": "Helios Tech",
            "fields": {
                "email": "samira@example.test",
                "mobile": "+44 7700 900077",
                "marital_status": None,
                "nationality": "British",
                "education": [
                    {
                        "period": "2011",
                        "title": "PhD Computer Science",
                        "details": "Imperial College",
                        "is_primary": True,
                    }
                ],
                "board_memberships": [],
                "professional_career": [],
            },
        },
        job_title="CTO",
        hiring_company="Helios",
        prepared_by_email="clara.whitfield@fabrikam.example",
        generated_at=datetime(2026, 12, 6, 14, 0, tzinfo=UTC),
    )

    out_doc = Document(BytesIO(rendered.docx_bytes))
    phd_para = next(p for p in out_doc.paragraphs if "PhD Computer Science" in p.text)
    assert not any(r.bold is True for r in phd_para.runs if r.text.strip())


def test_clones_table_rows_for_repeating_sections_and_removes_empty_scalar_section() -> None:
    doc = Document()
    doc.add_paragraph("Personal Extras")
    doc.add_paragraph("Hobbies:\tSailing")
    doc.add_paragraph("Education")
    edu_table = doc.add_table(rows=2, cols=2)
    edu_table.rows[0].cells[0].text = "2010 - 2012"
    edu_table.rows[0].cells[1].text = "Example Degree"
    edu_table.rows[1].cells[0].text = "2006 - 2010"
    edu_table.rows[1].cells[1].text = "Extra Example Degree"

    schema: dict[str, Any] = {
        "date_format": None,
        "cover_metadata": [],
        "fields": [
            {
                "key": "hobbies",
                "label": "Hobbies",
                "kind": "single",
                "kind_label": "Single value",
                "section": "Personal Extras",
                "targets": [
                    {
                        "anchor": "p1",
                        "label_anchor": None,
                        "fill_pattern": "label_value",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": None,
                "missing_policy": "remove_line",
            },
            {
                "key": "education",
                "label": "Education",
                "kind": "section_list",
                "kind_label": "Section · list",
                "section": "Education",
                "targets": [
                    {
                        "anchor": "t0_r0_c1",
                        "label_anchor": "t0_r0_c0",
                        "fill_pattern": "table_cell",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": ["t0_r1_c0"],
                "lock": None,
                "missing_policy": "leave_blank",
            },
        ],
        "instructions": [],
    }

    rendered = render_candidate_report(
        template_docx_bytes=_save_doc(doc),
        template_schema=schema,
        extracted_data={
            "full_name": "Nora Lind",
            "current_role": None,
            "current_company": None,
            "fields": {
                "hobbies": None,
                "education": [
                    {"period": "2014", "title": "MBA", "details": "INSEAD", "is_primary": False},
                    {"period": "2010", "title": "BSc", "details": "ETH", "is_primary": False},
                ],
            },
        },
        job_title="CEO",
        hiring_company="Acme",
        prepared_by_email="mgr@fabrikam.example",
        generated_at=datetime(2026, 12, 6, 14, 0, tzinfo=UTC),
    )

    assert rendered.blank_fields == ()
    out_doc = Document(BytesIO(rendered.docx_bytes))
    body_texts = [p.text for p in out_doc.paragraphs]
    assert "Personal Extras" not in body_texts
    assert not any("Hobbies" in t for t in body_texts)
    assert len(out_doc.tables[0].rows) == 2
    assert out_doc.tables[0].rows[0].cells[0].text == "2014"
    assert "MBA" in out_doc.tables[0].rows[0].cells[1].text
    assert out_doc.tables[0].rows[1].cells[0].text == "2010"
    assert "ETH" in out_doc.tables[0].rows[1].cells[1].text


def test_preserves_prototype_bold_and_heading_only_blank_list_anchor() -> None:
    doc = Document()
    p_heading = doc.add_paragraph("Languages")
    p_heading.runs[0].bold = True
    p_proto = doc.add_paragraph()
    r_proto = p_proto.add_run("2010\tExample Entry")
    r_proto.bold = True

    schema: dict[str, Any] = {
        "date_format": None,
        "cover_metadata": [],
        "fields": [
            {
                "key": "languages",
                "label": "Languages",
                "kind": "list",
                "kind_label": "List",
                "section": "Languages",
                "targets": [
                    {
                        "anchor": "p0",
                        "label_anchor": None,
                        "fill_pattern": "whole_line",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": None,
                "missing_policy": "leave_blank",
            },
            {
                "key": "awards",
                "label": "Awards",
                "kind": "section_list",
                "kind_label": "Section · list",
                "section": "Awards",
                "targets": [
                    {
                        "anchor": "p1",
                        "label_anchor": None,
                        "fill_pattern": "whole_line",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": None,
                "missing_policy": "leave_blank",
            },
        ],
        "instructions": [],
    }

    rendered = render_candidate_report(
        template_docx_bytes=_save_doc(doc),
        template_schema=schema,
        extracted_data={
            "full_name": "Nora Lind",
            "current_role": None,
            "current_company": None,
            "fields": {
                "languages": [],
                "awards": [
                    {
                        "period": "2024",
                        "title": "CFO of the Year",
                        "details": None,
                        "is_primary": False,
                    }
                ],
            },
        },
        job_title="CFO",
        hiring_company="Acme",
        prepared_by_email="mgr@fabrikam.example",
        generated_at=datetime(2026, 12, 6, 14, 0, tzinfo=UTC),
    )

    assert rendered.blank_fields == ("Languages",)
    out_doc = Document(BytesIO(rendered.docx_bytes))
    assert out_doc.paragraphs[0].text == "Languages"
    award_para = next(p for p in out_doc.paragraphs if "CFO of the Year" in p.text)
    assert award_para.runs[0].bold is True


def test_clones_section_when_instruction_shares_exact_prototype_anchor() -> None:
    """When a template puts a generator instruction directly on the prototype row (e.g. p1),
    cloned entries must still be inserted before the prototype/instruction paragraph is removed."""
    doc = Document()
    doc.add_paragraph("Education")
    p_proto = doc.add_paragraph("Education in chronological order, most important in bold")
    p_proto.runs[0].italic = True

    schema: dict[str, Any] = {
        "date_format": None,
        "cover_metadata": [],
        "fields": [
            {
                "key": "education",
                "label": "Education",
                "kind": "section_list",
                "kind_label": "Section · list",
                "section": "Education",
                "targets": [
                    {
                        "anchor": "p1",
                        "label_anchor": None,
                        "fill_pattern": "whole_line",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": None,
                "missing_policy": "remove_line",
            }
        ],
        "instructions": [
            {
                "id": "inst_1",
                "text": "Education in chronological order, most important in bold",
                "anchors": ["p1"],
            }
        ],
    }

    rendered = render_candidate_report(
        template_docx_bytes=_save_doc(doc),
        template_schema=schema,
        extracted_data={
            "full_name": "Henrik Dahl",
            "current_role": None,
            "current_company": None,
            "fields": {
                "education": [
                    {
                        "period": "1998 to 2003",
                        "title": "MSc Industrial Engineering",
                        "details": "Northbrook Institute",
                        "is_primary": True,
                    }
                ]
            },
        },
        job_title="CFO",
        hiring_company="Contoso",
        prepared_by_email="clara@fabrikam.example",
        generated_at=datetime(2026, 12, 7, 10, 0, tzinfo=UTC),
    )

    out_doc = Document(BytesIO(rendered.docx_bytes))
    texts = [p.text for p in out_doc.paragraphs]
    assert "Education" in texts
    assert not any("chronological order" in t for t in texts)
    assert any("MSc Industrial Engineering" in t for t in texts)
    edu_para = next(p for p in out_doc.paragraphs if "MSc Industrial Engineering" in p.text)
    assert edu_para.runs[0].bold is True


def test_empty_education_clears_entire_prototype_row_when_target_is_first_cell() -> None:
    doc = Document()
    doc.add_paragraph("Education")
    table = doc.add_table(rows=1, cols=2)
    example_period = "2009 – 2011"
    example_degree = "Placeholder School of Economics"
    table.cell(0, 0).text = example_period
    table.cell(0, 1).text = example_degree

    schema: dict[str, Any] = {
        "date_format": None,
        "cover_metadata": [],
        "fields": [
            {
                "key": "education",
                "label": "Education",
                "kind": "section_list",
                "kind_label": "Section · list",
                "section": "Education",
                "targets": [
                    {
                        "anchor": "t0_r0_c0",
                        "label_anchor": None,
                        "fill_pattern": "table_cell",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": None,
                "missing_policy": "leave_blank",
            }
        ],
        "instructions": [],
    }

    rendered = render_candidate_report(
        template_docx_bytes=_save_doc(doc),
        template_schema=schema,
        extracted_data={
            "full_name": "Nora Lind",
            "current_role": None,
            "current_company": None,
            "fields": {"education": []},
        },
        job_title="CEO",
        hiring_company="Acme",
        prepared_by_email="mgr@fabrikam.example",
        generated_at=datetime(2026, 12, 7, 10, 0, tzinfo=UTC),
    )

    out_doc = Document(BytesIO(rendered.docx_bytes))
    rendered_text = "\n".join(out_doc.element.body.itertext())
    assert example_degree not in rendered_text
    assert example_period not in rendered_text
    assert rendered.blank_fields == ("Education",)
    assert [cell.text for cell in out_doc.tables[0].rows[0].cells] == ["", ""]


def test_renderer_ignores_dismissed_fields_and_dismissed_instructions() -> None:
    doc = Document()
    doc.add_paragraph("Email:\tanna@example.com")
    doc.add_paragraph("Disclaimer:\tKeep confidential")
    doc.add_paragraph("False positive note: never strip me")
    doc.add_paragraph("Date:\tMarch 2025")

    schema: dict[str, Any] = {
        "date_format_detected": "MMMM YYYY",
        "date_format": "DD/MM/YYYY",
        "cover_metadata": [
            {
                "kind": "date",
                "label": "Date",
                "anchor": "p3",
                "fill_pattern": "label_value",
                "placeholder": None,
            }
        ],
        "fields": [
            {
                "key": "email",
                "label": "Email",
                "kind": "single",
                "kind_label": "Contact detail",
                "section": None,
                "targets": [
                    {
                        "anchor": "p0",
                        "label_anchor": None,
                        "fill_pattern": "label_value",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": "contact",
                "missing_policy": "leave_blank",
                "dismissed": False,
            },
            {
                "key": "disclaimer",
                "label": "Disclaimer",
                "kind": "single",
                "kind_label": "Single value",
                "section": None,
                "targets": [
                    {
                        "anchor": "p1",
                        "label_anchor": None,
                        "fill_pattern": "label_value",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": None,
                "missing_policy": "remove_line",
                "dismissed": True,
            },
        ],
        "instructions": [
            {
                "id": "inst_1",
                "type": "content_guidance",
                "scope": {"section_key": None, "field_key": None, "label": None},
                "text": "False positive note: never strip me",
                "anchors": ["p2"],
                "dismissed": True,
            }
        ],
    }

    rendered = render_candidate_report(
        template_docx_bytes=_save_doc(doc),
        template_schema=schema,
        extracted_data={
            "full_name": "Nora Lind",
            "current_role": None,
            "current_company": None,
            "fields": {"email": "nora@example.com"},
        },
        job_title="CEO",
        hiring_company="Acme",
        prepared_by_email="mgr@fabrikam.example",
        generated_at=datetime(2026, 12, 8, 10, 0, tzinfo=UTC),
    )

    out_doc = Document(BytesIO(rendered.docx_bytes))
    paragraphs = [p.text for p in out_doc.paragraphs]
    assert paragraphs == [
        "Email:\tnora@example.com",
        "Disclaimer:\tKeep confidential",
        "False positive note: never strip me",
        "Date:\t08/12/2026",
    ]
    assert rendered.blank_fields == ()


def test_renderer_logs_structured_non_pii_warnings_for_missing_anchors_and_inline_placeholders(
    caplog: Any,
) -> None:
    import logging

    doc = Document()
    doc.add_paragraph("Prepared for Fabrikam")

    schema: dict[str, Any] = {
        "date_format": "D MMMM YYYY",
        "cover_metadata": [
            {
                "kind": "candidate_name",
                "label": "Candidate Name",
                "anchor": "p99",
                "fill_pattern": "whole_line",
                "placeholder": None,
            }
        ],
        "fields": [
            {
                "key": "email",
                "label": "Email",
                "kind": "single",
                "section": "Personal Details",
                "targets": [
                    {
                        "anchor": "p88",
                        "fill_pattern": "label_value",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": "contact",
                "missing_policy": "leave_blank",
            },
            {
                "key": "summary",
                "label": "Summary",
                "kind": "single",
                "section": "Overview",
                "targets": [
                    {
                        "anchor": "p0",
                        "fill_pattern": "inline",
                        "placeholder": "[MISSING_TAG]",
                    }
                ],
                "extra_example_anchors": [],
                "lock": None,
                "missing_policy": "leave_blank",
            },
        ],
        "instructions": [],
    }

    with caplog.at_level(logging.WARNING, logger="app.services.docx_renderer"):
        render_candidate_report(
            template_docx_bytes=_save_doc(doc),
            template_schema=schema,
            extracted_data={
                "full_name": "Secret Candidate Name",
                "fields": {
                    "email": "secret@candidate.example",
                    "summary": "Confidential executive bio",
                },
            },
            job_title="CFO",
            hiring_company="Halden",
            prepared_by_email="mgr@fabrikam.example",
            generated_at=datetime(2026, 12, 8, 10, 0, tzinfo=UTC),
            template_id="tpl-123",
        )

    records = [r for r in caplog.records if r.name == "app.services.docx_renderer"]
    assert len(records) == 3

    fields_by_anchor = {getattr(r, "fields", {}).get("anchor_id"): r for r in records}
    assert set(fields_by_anchor) == {"p99", "p88", "p0"}
    assert fields_by_anchor["p99"].fields["event"] == "docx_missing_anchor"
    assert fields_by_anchor["p99"].fields["template_id"] == "tpl-123"
    assert fields_by_anchor["p99"].fields["field_key"] == "cover:candidate_name"

    assert fields_by_anchor["p88"].fields["event"] == "docx_missing_anchor"
    assert fields_by_anchor["p88"].fields["template_id"] == "tpl-123"
    assert fields_by_anchor["p88"].fields["field_key"] == "email"

    assert fields_by_anchor["p0"].fields["event"] == "docx_inline_placeholder_missing"
    assert fields_by_anchor["p0"].fields["template_id"] == "tpl-123"
    assert fields_by_anchor["p0"].fields["field_key"] == "summary"

    all_log_text = "\n".join(r.getMessage() for r in records)
    assert "Secret Candidate Name" not in all_log_text
    assert "secret@candidate.example" not in all_log_text
    assert "Confidential executive bio" not in all_log_text


def test_set_inline_preserves_intra_paragraph_run_styling_across_split_runs() -> None:
    doc = Document()
    p = doc.add_paragraph()
    r0 = p.add_run("Confidential for ")
    r0.bold = True
    r1 = p.add_run("[Client ")
    r1.bold = False
    r1.italic = True
    r2 = p.add_run("Name]")
    r2.bold = False
    r2.italic = True
    r3 = p.add_run(" — Internal")
    r3.bold = False
    r3.underline = True

    schema: dict[str, Any] = {
        "date_format": "D MMMM YYYY",
        "cover_metadata": [
            {
                "kind": "hiring_company",
                "label": "Hiring Company",
                "anchor": "p0",
                "fill_pattern": "inline",
                "placeholder": "[Client Name]",
            }
        ],
        "fields": [],
        "instructions": [],
    }

    rendered = render_candidate_report(
        template_docx_bytes=_save_doc(doc),
        template_schema=schema,
        extracted_data={"full_name": "Nora Lind", "fields": {}},
        job_title="CFO",
        hiring_company="Halden Maritime",
        prepared_by_email="mgr@fabrikam.example",
        generated_at=datetime(2026, 12, 8, 10, 0, tzinfo=UTC),
    )

    out_doc = Document(BytesIO(rendered.docx_bytes))
    out_p = out_doc.paragraphs[0]
    assert out_p.text == "Confidential for Halden Maritime — Internal"

    non_empty_runs = [r for r in out_p.runs if r.text]
    assert [(r.text, r.bold, r.italic, r.underline) for r in non_empty_runs] == [
        ("Confidential for ", True, None, None),
        ("Halden Maritime", False, True, None),
        (" — Internal", False, None, True),
    ]

