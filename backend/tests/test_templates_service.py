import uuid
from io import BytesIO
from typing import Any

import pytest
from docx import Document

from app.adapters.ai import MockAIClient
from app.services.docx_outline import TemplateParseError
from app.services.templates import (
    AnchorTarget,
    ConfirmFieldInput,
    ConfirmTemplateInput,
    DraftExpiredError,
    DraftForbiddenError,
    DraftNotFoundError,
    DraftStore,
    TemplateValidationError,
    finalize_template_schema,
    parse_and_match_template,
)


def _sample_docx() -> bytes:
    doc = Document()
    doc.add_paragraph("Candidate Name")
    table = doc.add_table(rows=3, cols=2)
    table.cell(0, 0).text = "Email"
    table.cell(0, 1).text = ""
    table.cell(1, 0).text = "Family status"
    table.cell(1, 1).text = ""
    table.cell(2, 0).text = "Notice period"
    table.cell(2, 1).text = ""
    doc.add_paragraph("[Write your comments on the candidate here.]")
    doc.add_paragraph("List education oldest first.")
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _single_template_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests count AI calls for one read; re-reads are covered separately."""
    monkeypatch.setattr("app.services.templates.TEMPLATE_PARSE_MAX_ATTEMPTS", 1)


class RecordingAIClient:
    """Test double at the AI adapter boundary recording every structured call."""

    def __init__(
        self,
        *,
        parse_result: dict[str, Any],
        match_result: dict[str, Any] | None = None,
    ) -> None:
        self._parse_result = parse_result
        self._match_result = match_result or {"matches": []}
        self.calls: list[dict[str, Any]] = []

    async def generate_structured(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "instructions": instructions,
                "input_text": input_text,
                "schema_title": schema.get("title"),
            }
        )
        if schema.get("title") == "TemplateFieldMatches":
            return self._match_result
        return self._parse_result


def _parsed_payload_with_fields() -> dict[str, Any]:
    return {
        "date_format": "D MMMM YYYY",
        "cover_metadata": [
            {
                "kind": "date",
                "label": "Date",
                "anchor": "p0",
                "fill_pattern": "label_value",
                "placeholder": None,
            }
        ],
        "fields": [
            {
                "label": "Email:",
                "kind": "single",
                "kind_label": "Contact detail",
                "section": "Personal Details",
                "targets": [
                    {
                        "anchor": "t0_r0_c1",
                        "label_anchor": "t0_r0_c0",
                        "fill_pattern": "table_cell",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": "contact",
                "default_rule": "remove_line",  # lock must override to leave_blank
            },
            {
                "label": "Family status",
                "kind": "single",
                "kind_label": "Single value",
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
                "lock": None,
                "default_rule": "leave_blank",
            },
            {
                "label": "Notice period",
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
                "default_rule": "leave_blank",
            },
            {
                "label": "Consultant comments",
                "kind": "single",
                "kind_label": "Filled in by hand",
                "section": "Comments",
                "targets": [
                    {
                        "anchor": "p1",
                        "label_anchor": None,
                        "fill_pattern": "whole_line",
                        "placeholder": "[Write your comments on the candidate here.]",
                    }
                ],
                "extra_example_anchors": [],
                "lock": "manual",
                "default_rule": "remove_line",  # lock must override to leave_blank/keep_placeholder
            },
        ],
        "instructions": [
            {
                "text": "List education oldest first.",
                "anchors": ["p2"],
            }
        ],
    }


async def test_bootstrap_skips_pass_2_and_enforces_lock_defaults() -> None:
    ai = RecordingAIClient(parse_result=_parsed_payload_with_fields())

    draft = await parse_and_match_template(
        docx_bytes=_sample_docx(),
        file_name="v1.docx",
        active_schema=None,
        ai_client=ai,
    )

    assert len(ai.calls) == 1  # parse only; Pass 2 skipped on bootstrap
    assert draft.date_format == "D MMMM YYYY"
    assert len(draft.fields) == 4
    assert len({f.key for f in draft.fields}) == 4
    assert all(f.match_kind == "new" and f.matched_key is None for f in draft.fields)

    by_label = {f.label: f for f in draft.fields}
    assert by_label["Email:"].lock == "contact"
    assert by_label["Email:"].rule == "leave_blank"
    assert by_label["Consultant comments"].lock == "manual"
    assert by_label["Consultant comments"].rule == "leave_blank"


async def test_pass_1_exact_match_skips_pass_2_when_all_fields_match() -> None:
    active_schema = {
        "fields": [
            {"key": "contact_email", "label": "Email", "missing_policy": "leave_blank"},
            {"key": "family_status", "label": "Family Status", "missing_policy": "remove_line"},
            {"key": "notice_period", "label": "Notice period", "missing_policy": "remove_line"},
            {
                "key": "comments",
                "label": "Consultant comments",
                "missing_policy": "keep_placeholder",
            },
        ]
    }
    ai = RecordingAIClient(parse_result=_parsed_payload_with_fields())

    draft = await parse_and_match_template(
        docx_bytes=_sample_docx(),
        file_name="v2.docx",
        active_schema=active_schema,
        ai_client=ai,
    )

    assert len(ai.calls) == 1  # zero-AI fast path: 100% matched by Pass 1
    by_label = {f.label: f for f in draft.fields}
    assert by_label["Email:"].matched_key == "contact_email"
    assert by_label["Email:"].match_kind == "same_label"
    assert by_label["Email:"].label == "Email:"  # new visible label preserved
    assert by_label["Family status"].matched_key == "family_status"
    assert by_label["Family status"].rule == "remove_line"  # inherited from active
    assert by_label["Notice period"].matched_key == "notice_period"
    assert by_label["Notice period"].rule == "remove_line"


async def test_pass_2_semantic_match_runs_only_for_unmatched_and_prevents_collisions() -> None:
    active_schema = {
        "fields": [
            {"key": "contact_email", "label": "Email", "missing_policy": "leave_blank"},
            {"key": "marital_status", "label": "Marital status", "missing_policy": "remove_line"},
            {
                "key": "comments",
                "label": "Comments",
                "lock": "manual",
                "missing_policy": "keep_placeholder",
            },
        ]
    }
    # AI erroneously suggests the same active key ("marital_status") for two draft fields;
    # 1:1 enforcement must grant it only once and treat the second as new.
    # Manual slots are excluded from matching and active_fields.
    ai = RecordingAIClient(
        parse_result=_parsed_payload_with_fields(),
        match_result={
            "matches": [
                {
                    "draft_key": "family_status",
                    "draft_label": "Family status",
                    "matched_active_key": "marital_status",
                },
                {
                    "draft_key": "notice_period",
                    "draft_label": "Notice period",
                    "matched_active_key": "marital_status",
                },
            ]
        },
    )

    draft = await parse_and_match_template(
        docx_bytes=_sample_docx(),
        file_name="v2.docx",
        active_schema=active_schema,
        ai_client=ai,
    )

    assert len(ai.calls) == 2  # Pass 1 matched Email; Pass 2 ran for the remaining CV fields
    pass2_input = ai.calls[1]["input_text"]
    assert "contact_email" not in pass2_input  # already claimed in Pass 1
    assert "marital_status" in pass2_input
    assert "comments" not in pass2_input  # manual slots excluded from matching

    by_label = {f.label: f for f in draft.fields}
    assert by_label["Email:"].match_kind == "same_label"
    assert by_label["Family status"].match_kind == "suggested"
    assert by_label["Family status"].matched_key == "marital_status"
    assert by_label["Family status"].rule == "remove_line"
    assert by_label["Family status"].label == "Family status"
    assert by_label["Notice period"].match_kind == "new"
    assert by_label["Notice period"].matched_key is None
    assert by_label["Consultant comments"].matched_key is None
    assert by_label["Consultant comments"].match_kind == "new"
    assert [opt.key for opt in draft.active_fields] == ["contact_email", "marital_status"]


async def test_pass_2_matches_duplicate_label_fields_by_draft_key() -> None:
    active_schema = {
        "fields": [
            {"key": "edu_dates", "label": "Education period", "missing_policy": "leave_blank"},
            {"key": "career_dates", "label": "Employment dates", "missing_policy": "remove_line"},
        ]
    }
    parse_payload = {
        "date_format": None,
        "cover_metadata": [],
        "fields": [
            {
                "label": "Dates",
                "kind": "single",
                "kind_label": "Single value",
                "section": "Education",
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
                "default_rule": "leave_blank",
            },
            {
                "label": "Dates",
                "kind": "single",
                "kind_label": "Single value",
                "section": "Career",
                "targets": [
                    {
                        "anchor": "p2",
                        "label_anchor": None,
                        "fill_pattern": "label_value",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": None,
                "default_rule": "leave_blank",
            },
        ],
        "instructions": [],
    }
    ai = RecordingAIClient(
        parse_result=parse_payload,
        match_result={
            "matches": [
                {
                    "draft_key": "dates",
                    "draft_label": "Dates",
                    "matched_active_key": "edu_dates",
                },
                {
                    "draft_key": "dates_2",
                    "draft_label": "Dates",
                    "matched_active_key": "career_dates",
                },
            ]
        },
    )

    draft = await parse_and_match_template(
        docx_bytes=_sample_docx(),
        file_name="dup_labels.docx",
        active_schema=active_schema,
        ai_client=ai,
    )

    by_key = {f.key: f for f in draft.fields}
    assert by_key["dates"].matched_key == "edu_dates"
    assert by_key["dates_2"].matched_key == "career_dates"
    assert by_key["dates_2"].rule == "remove_line"


async def test_raises_no_fields_when_parser_finds_no_cv_fields() -> None:
    ai = RecordingAIClient(
        parse_result={
            "date_format": None,
            "cover_metadata": [],
            "fields": [],
            "instructions": [],
        }
    )

    with pytest.raises(TemplateParseError) as exc_info:
        await parse_and_match_template(
            docx_bytes=_sample_docx(),
            file_name="empty.docx",
            active_schema=None,
            ai_client=ai,
        )

    assert exc_info.value.code == "no_fields"


async def test_finalize_omits_dismissed_items_and_enforces_guardrails() -> None:
    active_schema = {
        "fields": [
            {"key": "contact_email", "label": "Email", "missing_policy": "leave_blank"},
            {"key": "marital_status", "label": "Marital status", "missing_policy": "remove_line"},
        ]
    }
    ai = RecordingAIClient(
        parse_result=_parsed_payload_with_fields(),
        match_result={
            "matches": [{"draft_label": "Family status", "matched_active_key": "marital_status"}]
        },
    )
    draft = await parse_and_match_template(
        docx_bytes=_sample_docx(),
        file_name="v2.docx",
        active_schema=active_schema,
        ai_client=ai,
    )
    by_label = {f.label: f for f in draft.fields}
    email_f = by_label["Email:"]
    family_f = by_label["Family status"]
    notice_f = by_label["Notice period"]
    manual_f = by_label["Consultant comments"]

    # Dismiss Notice period and the instruction, keep Email, Family status, and Consultant comments
    finalized = finalize_template_schema(
        draft=draft,
        confirmation=ConfirmTemplateInput(
            fields=[
                ConfirmFieldInput(
                    key=email_f.key, matched_key="contact_email", rule="leave_blank"
                ),
                ConfirmFieldInput(
                    key=family_f.key, matched_key="marital_status", rule="remove_line"
                ),
                ConfirmFieldInput(key=manual_f.key, matched_key=None, rule="leave_blank"),
            ],
            instruction_ids=[],
        ),
    )

    assert finalized["date_format"] == "D MMMM YYYY"
    assert finalized["date_format_detected"] == "D MMMM YYYY"
    active_instructions = [i for i in finalized["instructions"] if not i.get("dismissed")]
    assert active_instructions == []
    assert len(finalized["instructions"]) == 1
    assert finalized["instructions"][0]["dismissed"] is True

    active_fields = [f for f in finalized["fields"] if not f.get("dismissed")]
    dismissed_fields = [f for f in finalized["fields"] if f.get("dismissed")]
    assert [f["key"] for f in active_fields] == [
        "contact_email",
        "marital_status",
        manual_f.key,
    ]
    assert [f["label"] for f in dismissed_fields] == ["Notice period"]
    assert active_fields[1]["label"] == "Family status"  # new label preserved
    assert active_fields[2]["missing_policy"] == "keep_placeholder"

    # Guardrail 1: zero remaining CV fields (only manual slot left) is rejected
    with pytest.raises(TemplateValidationError, match="locked|at least one"):
        finalize_template_schema(
            draft=draft,
            confirmation=ConfirmTemplateInput(
                fields=[ConfirmFieldInput(key=manual_f.key, matched_key=None, rule="leave_blank")],
                instruction_ids=[],
            ),
        )

    # Guardrail 2: contact lock cannot be set to remove_line
    with pytest.raises(TemplateValidationError, match="locked"):
        finalize_template_schema(
            draft=draft,
            confirmation=ConfirmTemplateInput(
                fields=[
                    ConfirmFieldInput(
                        key=email_f.key, matched_key="contact_email", rule="remove_line"
                    ),
                    ConfirmFieldInput(key=manual_f.key, matched_key=None, rule="leave_blank"),
                ],
                instruction_ids=[],
            ),
        )

    # Guardrail 3: manual lock cannot be set to remove_line
    with pytest.raises(TemplateValidationError, match="locked"):
        finalize_template_schema(
            draft=draft,
            confirmation=ConfirmTemplateInput(
                fields=[
                    ConfirmFieldInput(
                        key=email_f.key, matched_key="contact_email", rule="leave_blank"
                    ),
                    ConfirmFieldInput(key=manual_f.key, matched_key=None, rule="remove_line"),
                ],
                instruction_ids=[],
            ),
        )

    # Guardrail 4: duplicate matched_key breaks 1:1 uniqueness
    with pytest.raises(TemplateValidationError, match="unique"):
        finalize_template_schema(
            draft=draft,
            confirmation=ConfirmTemplateInput(
                fields=[
                    ConfirmFieldInput(
                        key=email_f.key, matched_key="contact_email", rule="leave_blank"
                    ),
                    ConfirmFieldInput(
                        key=family_f.key, matched_key="marital_status", rule="remove_line"
                    ),
                    ConfirmFieldInput(
                        key=notice_f.key, matched_key="marital_status", rule="leave_blank"
                    ),
                    ConfirmFieldInput(key=manual_f.key, matched_key=None, rule="leave_blank"),
                ],
                instruction_ids=[],
            ),
        )

    # Guardrail 5: locked fields (contact or manual) cannot be dismissed
    with pytest.raises(TemplateValidationError, match="locked"):
        finalize_template_schema(
            draft=draft,
            confirmation=ConfirmTemplateInput(
                fields=[
                    ConfirmFieldInput(
                        key=email_f.key, matched_key="contact_email", rule="leave_blank"
                    ),
                    ConfirmFieldInput(
                        key=family_f.key, matched_key="marital_status", rule="remove_line"
                    ),
                ],
                instruction_ids=[],
            ),
        )


def test_draft_store_enforces_owner_check_and_30m_ttl() -> None:
    now = 1_000.0
    store = DraftStore(ttl_seconds=1800, clock=lambda: now)
    owner_id = uuid.uuid4()
    other_id = uuid.uuid4()

    draft_id = store.put(
        docx_bytes=b"docx",
        file_name="v2.docx",
        version_number=2,
        active_version_number=1,
        uploaded_by=owner_id,
        parsed=None,  # type: ignore[arg-type]
    )

    with pytest.raises(DraftForbiddenError):
        store.get(draft_id, owner_id=other_id)

    # Owner can still read it after non-owner attempt
    stored = store.get(draft_id, owner_id=owner_id)
    assert stored.file_name == "v2.docx"

    # Unknown draft raises DraftNotFoundError
    with pytest.raises(DraftNotFoundError):
        store.get("nonexistent", owner_id=owner_id)

    # Advance clock past 30 minutes -> raises DraftExpiredError (410)
    now += 1801.0
    with pytest.raises(DraftExpiredError):
        store.get(draft_id, owner_id=owner_id)


async def test_multi_anchor_field_persists_all_targets_and_dismiss_omits_all() -> None:
    parse_payload = {
        "date_format": None,
        "cover_metadata": [],
        "fields": [
            {
                "label": "Email",
                "kind": "single",
                "kind_label": "Contact detail",
                "section": "Personal Details",
                "targets": [
                    {
                        "anchor": "p2",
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
                    {
                        "anchor": "t0_r0_c1",
                        "label_anchor": "t0_r0_c0",
                        "fill_pattern": "table_cell",
                        "placeholder": None,
                    },
                ],
                "extra_example_anchors": [],
                "lock": "contact",
                "default_rule": "leave_blank",
            },
            {
                "label": "Current position",
                "kind": "single",
                "kind_label": "Single value",
                "section": "Summary",
                "targets": [
                    {
                        "anchor": "p3",
                        "label_anchor": None,
                        "fill_pattern": "inline",
                        "placeholder": "[Current Role]",
                    },
                    {
                        "anchor": "t0_r1_c1",
                        "label_anchor": "t0_r1_c0",
                        "fill_pattern": "table_cell",
                        "placeholder": None,
                    },
                ],
                "extra_example_anchors": [],
                "lock": None,
                "default_rule": "leave_blank",
            },
        ],
        "instructions": [],
    }
    ai = RecordingAIClient(parse_result=parse_payload)

    draft = await parse_and_match_template(
        docx_bytes=_sample_docx(),
        file_name="multi.docx",
        active_schema=None,
        ai_client=ai,
    )

    assert len(draft.fields) == 2
    by_label = {f.label: f for f in draft.fields}
    assert by_label["Email"].targets == (
        AnchorTarget(anchor="p2", label_anchor=None, fill_pattern="label_value", placeholder=None),
        AnchorTarget(
            anchor="t0_r0_c1",
            label_anchor="t0_r0_c0",
            fill_pattern="table_cell",
            placeholder=None,
        ),
    )
    assert len(by_label["Current position"].targets) == 2

    # Confirm keeping Email and dismissing Current position -> Email stays active with both targets;
    # dismissed Current position is persisted with dismissed=True so Edit rules can restore it.
    finalized = finalize_template_schema(
        draft=draft,
        confirmation=ConfirmTemplateInput(
            fields=[
                ConfirmFieldInput(
                    key=by_label["Email"].key, matched_key=None, rule="leave_blank"
                ),
            ],
            instruction_ids=[],
        ),
    )

    active_fields = [f for f in finalized["fields"] if not f["dismissed"]]
    dismissed_fields = [f for f in finalized["fields"] if f["dismissed"]]
    assert len(active_fields) == 1
    assert [f["label"] for f in dismissed_fields] == ["Current position"]
    saved_email = active_fields[0]
    assert saved_email["key"] == "email"
    assert saved_email["targets"] == [
        {
            "anchor": "p2",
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
    ]


async def test_mock_parser_groups_repeated_cv_fields_from_unseen_docx() -> None:
    doc = Document()
    doc.add_paragraph("Candidate Name")
    doc.add_paragraph("Email:\tanna@example.com")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Candidate Name"
    table.cell(0, 1).text = ""
    table.cell(1, 0).text = "Email"
    table.cell(1, 1).text = ""
    buf = BytesIO()
    doc.save(buf)

    draft = await parse_and_match_template(
        docx_bytes=buf.getvalue(),
        file_name="repeated_fields.docx",
        active_schema=None,
        ai_client=MockAIClient(),
    )

    assert len(draft.fields) == 2
    by_label = {f.label: f for f in draft.fields}
    assert [t.anchor for t in by_label["Candidate Name"].targets] == ["p0", "t0_r0_c1"]
    assert [t.fill_pattern for t in by_label["Candidate Name"].targets] == [
        "whole_line",
        "table_cell",
    ]
    assert by_label["Email"].lock == "contact"
    assert [t.anchor for t in by_label["Email"].targets] == ["p1", "t0_r1_c1"]
    assert [t.label_anchor for t in by_label["Email"].targets] == [None, "t0_r1_c0"]


async def test_instructions_carry_type_and_scope_and_date_format_override_persists() -> None:
    from app.services.templates import (
        RevisionFieldInput,
        RevisionInstructionInput,
        TemplateRevisionInput,
        build_template_revision_schema,
    )

    parse_payload = {
        "date_format": "MMMM YYYY",
        "cover_metadata": [],
        "fields": [
            {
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
                "default_rule": "leave_blank",
            },
            {
                "label": "Hobbies",
                "kind": "single",
                "kind_label": "Single value",
                "section": "Personal Details",
                "targets": [
                    {
                        "anchor": "p4",
                        "label_anchor": None,
                        "fill_pattern": "label_value",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": None,
                "default_rule": "remove_line",
            },
        ],
        "instructions": [
            {
                "text": "List from oldest to most recent.",
                "type": "ordering",
                "scope": "Education",
                "anchors": ["p2"],
            },
            {
                "text": "Highest degree in bold.",
                "type": "formatting",
                "scope": "Education",
                "anchors": ["p3"],
            },
            {
                "text": "Only the last 10 years.",
                "type": "content_guidance",
                "scope": None,
                "anchors": ["p5"],
            },
        ],
    }
    ai = RecordingAIClient(parse_result=parse_payload)

    draft = await parse_and_match_template(
        docx_bytes=_sample_docx(),
        file_name="typed_instructions.docx",
        active_schema=None,
        ai_client=ai,
    )

    assert [(i.type, i.scope.label, i.scope.section_key) for i in draft.instructions] == [
        ("ordering", "Education", "education"),
        ("formatting", "Education", "education"),
        ("content_guidance", None, None),
    ]

    # Confirm keeping Education (dismissing Hobbies), keeping inst_1 & inst_2 (dismissing inst_3),
    # and overriding date_format to DD/MM/YYYY.
    by_label = {f.label: f for f in draft.fields}
    confirmed = finalize_template_schema(
        draft=draft,
        confirmation=ConfirmTemplateInput(
            fields=[
                ConfirmFieldInput(
                    key=by_label["Education"].key, matched_key=None, rule="leave_blank"
                ),
            ],
            instruction_ids=["inst_1", "inst_2"],
            date_format="DD/MM/YYYY",
            date_format_set=True,
        ),
    )

    assert confirmed["date_format_detected"] == "MMMM YYYY"
    assert confirmed["date_format"] == "DD/MM/YYYY"
    inst_by_id = {i["id"]: i for i in confirmed["instructions"]}
    assert inst_by_id["inst_1"]["type"] == "ordering"
    assert inst_by_id["inst_1"]["scope"]["label"] == "Education"
    assert inst_by_id["inst_1"]["dismissed"] is False
    assert inst_by_id["inst_3"]["type"] == "content_guidance"
    assert inst_by_id["inst_3"]["dismissed"] is True

    # Dismissed field Hobbies must NOT appear in active_fields when matching a future upload
    next_draft = await parse_and_match_template(
        docx_bytes=_sample_docx(),
        file_name="next_upload.docx",
        active_schema=confirmed,
        ai_client=RecordingAIClient(parse_result=parse_payload),
    )
    assert [opt.key for opt in next_draft.active_fields] == ["education"]

    # Edit existing rules (zero AI): flip Education to remove_line, restore Hobbies,
    # dismiss inst_2 and restore inst_3, and reset date_format to detected (None -> MMMM YYYY).
    revised = build_template_revision_schema(
        source_schema=confirmed,
        revision=TemplateRevisionInput(
            fields=[
                RevisionFieldInput(key="education", rule="remove_line", dismissed=False),
                RevisionFieldInput(key="hobbies", rule="leave_blank", dismissed=False),
            ],
            instructions=[
                RevisionInstructionInput(id="inst_1", dismissed=False),
                RevisionInstructionInput(id="inst_2", dismissed=True),
                RevisionInstructionInput(id="inst_3", dismissed=False),
            ],
            date_format="MMMM YYYY",
            date_format_set=True,
        ),
    )

    assert revised["date_format_detected"] == "MMMM YYYY"
    assert revised["date_format"] == "MMMM YYYY"
    rev_fields = {f["key"]: f for f in revised["fields"]}
    assert rev_fields["education"]["missing_policy"] == "remove_line"
    assert rev_fields["education"]["dismissed"] is False
    assert rev_fields["hobbies"]["missing_policy"] == "leave_blank"
    assert rev_fields["hobbies"]["dismissed"] is False
    rev_insts = {i["id"]: i for i in revised["instructions"]}
    assert rev_insts["inst_2"]["dismissed"] is True
    assert rev_insts["inst_3"]["dismissed"] is False

    # Revision guardrail: dismissing all CV fields is rejected
    with pytest.raises(TemplateValidationError, match="at least one"):
        build_template_revision_schema(
            source_schema=confirmed,
            revision=TemplateRevisionInput(
                fields=[
                    RevisionFieldInput(key="education", rule="leave_blank", dismissed=True),
                    RevisionFieldInput(key="hobbies", rule="remove_line", dismissed=True),
                ],
                instructions=[],
            ),
        )


async def test_mock_parser_detects_typed_scoped_instructions_and_null_date_format() -> None:
    doc = Document()
    doc.add_paragraph("Date:\t")
    doc.add_paragraph("Education")
    doc.add_paragraph("List from oldest to most recent.")
    doc.add_paragraph("Highest degree in bold.")
    doc.add_paragraph("Professional Career")
    doc.add_paragraph("Only the last 10 years.")
    buf = BytesIO()
    doc.save(buf)

    draft = await parse_and_match_template(
        docx_bytes=buf.getvalue(),
        file_name="scoped.docx",
        active_schema=None,
        ai_client=MockAIClient(),
    )

    assert draft.date_format is None
    assert [(i.type, i.scope.label) for i in draft.instructions] == [
        ("ordering", "Education"),
        ("formatting", "Education"),
        ("content_guidance", "Professional Career"),
    ]


async def test_rebase_draft_resets_unmatched_fields_to_parsed_default_rule() -> None:
    from app.services.templates import rebase_draft_against_active

    parse_payload = {
        "date_format": None,
        "cover_metadata": [],
        "fields": [
            {
                "label": "Location",
                "kind": "single",
                "kind_label": "Single value",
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
                "lock": None,
                "default_rule": "leave_blank",
            }
        ],
        "instructions": [],
    }
    v1_schema = {
        "fields": [
            {"key": "location", "label": "Location", "missing_policy": "remove_line"}
        ]
    }
    draft = await parse_and_match_template(
        docx_bytes=_sample_docx(),
        file_name="v2.docx",
        active_schema=v1_schema,
        ai_client=RecordingAIClient(parse_result=parse_payload),
    )
    assert draft.fields[0].rule == "remove_line"

    # Rebase against an active schema that no longer has Location -> restores default_rule
    rebased = await rebase_draft_against_active(
        parsed=draft,
        active_schema={"fields": []},
        ai_client=RecordingAIClient(parse_result=parse_payload),
    )
    assert rebased.fields[0].match_kind == "new"
    assert rebased.fields[0].matched_key is None
    assert rebased.fields[0].rule == "leave_blank"
