import uuid
from io import BytesIO
from unittest.mock import AsyncMock

import httpx
import pytest
from docx import Document

from app.api.templates import (
    delete_blob_dependency,
    get_draft_store,
    upload_blob_dependency,
)
from app.main import app
from app.models import Candidate, Position, Report, Template, User
from app.services.seed import DEFAULT_MANAGER_SEED_PASSWORD
from app.services.templates import DraftStore
from tests.conftest import AsyncSessionAdapter, seed_password_for_email

MANAGER_EMAIL = "daniel.okafor@fabrikam.example"
CONSULTANT_EMAIL = "clara.whitfield@fabrikam.example"
SECOND_MANAGER_EMAIL = "manager2@fabrikam.example"

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _make_template_docx(
    *,
    fields: list[tuple[str, str]],
    include_comments: bool = True,
    instruction: str | None = None,
) -> bytes:
    doc = Document()
    doc.add_paragraph("CONFIDENTIAL")
    doc.add_paragraph("Date:\t2 November 2026")
    doc.add_paragraph("Prepared by:\tconsultant@fabrikam.example")
    table = doc.add_table(rows=len(fields), cols=2)
    for idx, (label, sample) in enumerate(fields):
        table.cell(idx, 0).text = label
        table.cell(idx, 1).text = sample
    if include_comments:
        doc.add_paragraph("[Write your comments on the candidate here.]")
    if instruction:
        doc.add_paragraph(instruction)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


async def _login(client: httpx.AsyncClient, email: str) -> None:
    password = (
        DEFAULT_MANAGER_SEED_PASSWORD
        if email == SECOND_MANAGER_EMAIL
        else seed_password_for_email(email)
    )
    response = await client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
    )
    assert response.status_code == 200


@pytest.fixture
def fake_blobs() -> tuple[dict[str, bytes], list[str]]:
    uploaded: dict[str, bytes] = {}
    deleted: list[str] = []

    async def _upload(path: str, data: bytes, _content_type: str | None = None) -> None:
        uploaded[path] = data

    async def _delete(path: str) -> None:
        deleted.append(path)
        uploaded.pop(path, None)

    app.dependency_overrides[upload_blob_dependency] = lambda: _upload
    app.dependency_overrides[delete_blob_dependency] = lambda: _delete
    return uploaded, deleted


@pytest.fixture
def draft_store() -> DraftStore:
    store = DraftStore(ttl_seconds=1800)
    app.dependency_overrides[get_draft_store] = lambda: store
    return store


async def test_unauthenticated_template_requests_return_401(
    api_client: httpx.AsyncClient,
) -> None:
    assert (await api_client.get("/api/templates")).status_code == 401
    assert (
        await api_client.post(
            "/api/templates/upload",
            files={"file": ("v1.docx", b"abc", DOCX_MIME)},
        )
    ).status_code == 401


async def test_consultant_can_list_templates_but_cannot_mutate(
    api_client: httpx.AsyncClient,
    seeded_users: dict[str, User],
    fake_blobs: tuple[dict[str, bytes], list[str]],
    draft_store: DraftStore,
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)

    listed = await api_client.get("/api/templates")
    assert listed.status_code == 200
    assert listed.json() == []

    docx_bytes = _make_template_docx(fields=[("Email", ""), ("Location", "")])
    upload = await api_client.post(
        "/api/templates/upload",
        files={"file": ("v1.docx", docx_bytes, DOCX_MIME)},
    )
    assert upload.status_code == 403

    confirm = await api_client.post(
        "/api/templates/drafts/some-id/confirm",
        json={"fields": [], "instruction_ids": []},
    )
    assert confirm.status_code == 403

    cancel = await api_client.delete("/api/templates/drafts/some-id")
    assert cancel.status_code == 403

    reactivate = await api_client.post(
        "/api/templates/00000000-0000-0000-0000-000000000001/reactivate"
    )
    assert reactivate.status_code == 403


async def test_upload_parse_errors_return_structured_codes_and_write_nothing(
    api_client: httpx.AsyncClient,
    seeded_users: dict[str, User],
    fake_blobs: tuple[dict[str, bytes], list[str]],
    draft_store: DraftStore,
) -> None:
    uploaded_blobs, _ = fake_blobs
    await _login(api_client, MANAGER_EMAIL)

    not_docx = await api_client.post(
        "/api/templates/upload",
        files={"file": ("notes.pdf", b"%PDF-1.4", "application/pdf")},
    )
    assert not_docx.status_code == 422
    assert not_docx.json()["detail"]["code"] == "not_docx"

    corrupt = await api_client.post(
        "/api/templates/upload",
        files={"file": ("broken.docx", b"not-a-zip", DOCX_MIME)},
    )
    assert corrupt.status_code == 422
    assert corrupt.json()["detail"]["code"] == "unreadable"

    empty_doc = Document()
    empty_doc.add_paragraph("CONFIDENTIAL")
    buf = BytesIO()
    empty_doc.save(buf)
    no_fields = await api_client.post(
        "/api/templates/upload",
        files={"file": ("blank.docx", buf.getvalue(), DOCX_MIME)},
    )
    assert no_fields.status_code == 422
    assert no_fields.json()["detail"]["code"] == "no_fields"
    assert uploaded_blobs == {}


async def test_upload_review_confirm_match_and_reactivate_end_to_end(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
    fake_blobs: tuple[dict[str, bytes], list[str]],
    draft_store: DraftStore,
) -> None:
    uploaded_blobs, _ = fake_blobs
    await _login(api_client, MANAGER_EMAIL)

    # 1. Upload v1 (bootstrap): zero DB or Blob writes before confirm
    v1_docx = _make_template_docx(
        fields=[("Email", ""), ("Marital status", ""), ("Location", "")],
        instruction="List education oldest first.",
    )
    up1 = await api_client.post(
        "/api/templates/upload",
        files={"file": ("Fabrikam_v1.docx", v1_docx, DOCX_MIME)},
    )
    assert up1.status_code == 200
    d1 = up1.json()
    assert d1["version_number"] == 1
    assert d1["active_version_number"] == 0
    assert d1["date_format"] == "D MMMM YYYY"
    assert len(d1["instructions"]) == 1
    assert uploaded_blobs == {}
    assert (await api_client.get("/api/templates")).json() == []

    # 2. Confirm v1 with Marital status = remove_line, keeping the instruction
    confirm1_fields = [
        {
            "key": f["key"],
            "matched_key": f["matched_key"],
            "rule": "remove_line" if f["label"] == "Marital status" else "leave_blank",
        }
        for f in d1["fields"]
    ]
    c1 = await api_client.post(
        f"/api/templates/drafts/{d1['draft_id']}/confirm",
        json={
            "fields": confirm1_fields,
            "instruction_ids": [d1["instructions"][0]["id"]],
        },
    )
    assert c1.status_code == 201
    v1 = c1.json()
    assert v1["version_number"] == 1
    assert v1["status"] == "active"
    assert v1["field_count"] == len(confirm1_fields)
    assert v1["uploaded_by_name"] == "Daniel Okafor"
    assert f"templates/{v1['id']}.docx" in uploaded_blobs

    # Seed a Report pointing to v1 so we verify report_count projection
    manager = seeded_users[MANAGER_EMAIL]
    pos = Position(created_by=manager.id, job_title="CFO", hiring_company="Halden")
    db_session.add(pos)
    await db_session.flush()
    cand = Candidate(
        position_id=pos.id, full_name="Anna Lindqvist", cv_file_path="positions/p/cvs/a.pdf"
    )
    db_session.add(cand)
    await db_session.flush()
    db_session.add(
        Report(
            candidate_id=cand.id,
            template_id=uuid.UUID(v1["id"]),
            generated_by=manager.id,
            status="ready",
            extracted_data={},
            blank_fields=[],
            docx_file_path="positions/p/reports/a.docx",
        )
    )
    await db_session.commit()

    # 3. Upload v2 renaming "Marital status" -> "Family status" (Pass 2 match)
    v2_docx = _make_template_docx(
        fields=[("Email", ""), ("Family status", ""), ("Notice period", "")],
    )
    up2 = await api_client.post(
        "/api/templates/upload",
        files={"file": ("Fabrikam_v2.docx", v2_docx, DOCX_MIME)},
    )
    assert up2.status_code == 200
    d2 = up2.json()
    assert d2["version_number"] == 2
    assert d2["active_version_number"] == 1
    by_label = {f["label"]: f for f in d2["fields"]}
    assert by_label["Email"]["match_kind"] == "same_label"
    assert by_label["Family status"]["match_kind"] == "suggested"
    assert by_label["Family status"]["rule"] == "remove_line"
    assert "Location" in d2["dropped_labels"]

    # Confirm v2 while dismissing Notice period
    confirm2_fields = [
        {"key": f["key"], "matched_key": f["matched_key"], "rule": f["rule"]}
        for f in d2["fields"]
        if f["label"] != "Notice period"
    ]
    c2 = await api_client.post(
        f"/api/templates/drafts/{d2['draft_id']}/confirm",
        json={"fields": confirm2_fields, "instruction_ids": []},
    )
    assert c2.status_code == 201
    v2 = c2.json()
    assert v2["version_number"] == 2
    assert v2["status"] == "active"

    # List shows v2 active, v1 archived with report_count == 1
    listed = (await api_client.get("/api/templates")).json()
    assert [t["version_number"] for t in listed] == [2, 1]
    assert listed[0]["status"] == "active"
    assert listed[1]["status"] == "archived"
    assert listed[1]["report_count"] == 1

    # 4. Reactivate v1 atomically
    react = await api_client.post(f"/api/templates/{v1['id']}/reactivate")
    assert react.status_code == 200
    assert react.json()["status"] == "active"

    listed_after = (await api_client.get("/api/templates")).json()
    assert listed_after[0]["status"] == "archived"
    assert listed_after[1]["status"] == "active"


async def test_cancel_expired_owner_and_guardrail_errors(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
    fake_blobs: tuple[dict[str, bytes], list[str]],
) -> None:
    now = 100.0
    store = DraftStore(ttl_seconds=1800, clock=lambda: now)
    app.dependency_overrides[get_draft_store] = lambda: store

    # Add a second manager to verify owner-scoped draft isolation
    from app.services.auth import hash_password

    second_manager = User(
        email=SECOND_MANAGER_EMAIL,
        name="Elena Vance",
        role="manager",
        password_hash=hash_password(DEFAULT_MANAGER_SEED_PASSWORD),
    )
    db_session.add(second_manager)
    await db_session.commit()

    await _login(api_client, MANAGER_EMAIL)
    docx_bytes = _make_template_docx(fields=[("Email", ""), ("Location", "")])
    up = await api_client.post(
        "/api/templates/upload",
        files={"file": ("v1.docx", docx_bytes, DOCX_MIME)},
    )
    assert up.status_code == 200
    draft = up.json()
    draft_id = draft["draft_id"]

    # Lock violation returns 422
    email_field = next(f for f in draft["fields"] if f["label"] == "Email")
    lock_err = await api_client.post(
        f"/api/templates/drafts/{draft_id}/confirm",
        json={
            "fields": [
                {"key": email_field["key"], "matched_key": None, "rule": "remove_line"}
            ],
            "instruction_ids": [],
        },
    )
    assert lock_err.status_code == 422

    # Zero-field confirmation returns 422
    zero_err = await api_client.post(
        f"/api/templates/drafts/{draft_id}/confirm",
        json={"fields": [], "instruction_ids": []},
    )
    assert zero_err.status_code == 422

    # Another Manager cannot confirm or cancel this draft -> 403
    await _login(api_client, SECOND_MANAGER_EMAIL)
    assert (await api_client.delete(f"/api/templates/drafts/{draft_id}")).status_code == 403
    assert (
        await api_client.post(
            f"/api/templates/drafts/{draft_id}/confirm",
            json={
                "fields": [
                    {"key": email_field["key"], "matched_key": None, "rule": "leave_blank"}
                ],
                "instruction_ids": [],
            },
        )
    ).status_code == 403

    # Owner can cancel cleanly (204), and a second cancel returns 404
    await _login(api_client, MANAGER_EMAIL)
    assert (await api_client.delete(f"/api/templates/drafts/{draft_id}")).status_code == 204
    assert (await api_client.delete(f"/api/templates/drafts/{draft_id}")).status_code == 404

    # Upload another draft, advance clock past 30m -> Confirm returns 410 Gone
    up2 = await api_client.post(
        "/api/templates/upload",
        files={"file": ("v1b.docx", docx_bytes, DOCX_MIME)},
    )
    draft2_id = up2.json()["draft_id"]
    now += 1801.0
    expired = await api_client.post(
        f"/api/templates/drafts/{draft2_id}/confirm",
        json={
            "fields": [
                {"key": email_field["key"], "matched_key": None, "rule": "leave_blank"}
            ],
            "instruction_ids": [],
        },
    )
    assert expired.status_code == 410


async def test_confirm_cleans_up_blob_when_db_commit_fails(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
    fake_blobs: tuple[dict[str, bytes], list[str]],
    draft_store: DraftStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uploaded_blobs, deleted_blobs = fake_blobs
    await _login(api_client, MANAGER_EMAIL)

    docx_bytes = _make_template_docx(fields=[("Email", "")])
    up = await api_client.post(
        "/api/templates/upload",
        files={"file": ("v1.docx", docx_bytes, DOCX_MIME)},
    )
    draft = up.json()

    # Simulate DB commit failure after blob upload
    monkeypatch.setattr(db_session, "commit", AsyncMock(side_effect=RuntimeError("DB down")))

    with pytest.raises(RuntimeError, match="DB down"):
        await api_client.post(
            f"/api/templates/drafts/{draft['draft_id']}/confirm",
            json={
                "fields": [
                    {"key": f["key"], "matched_key": None, "rule": f["rule"]}
                    for f in draft["fields"]
                ],
                "instruction_ids": [],
            },
        )

    assert len(deleted_blobs) == 1
    assert deleted_blobs[0].startswith("templates/")
    assert uploaded_blobs == {}
    # Ensure no Template row was persisted
    saved = await db_session.scalars(Template.__table__.select())
    assert list(saved.all()) == []


async def test_repeated_cv_field_produces_single_review_row_and_persists_all_targets(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
    fake_blobs: tuple[dict[str, bytes], list[str]],
    draft_store: DraftStore,
) -> None:
    await _login(api_client, MANAGER_EMAIL)

    doc = Document()
    doc.add_paragraph("Candidate Name")
    doc.add_paragraph("Email:\tanna@example.com")
    table = doc.add_table(rows=3, cols=2)
    table.cell(0, 0).text = "Candidate Name"
    table.cell(0, 1).text = ""
    table.cell(1, 0).text = "Email"
    table.cell(1, 1).text = ""
    table.cell(2, 0).text = "Location"
    table.cell(2, 1).text = ""
    buf = BytesIO()
    doc.save(buf)

    up = await api_client.post(
        "/api/templates/upload",
        files={"file": ("multi_anchor.docx", buf.getvalue(), DOCX_MIME)},
    )
    assert up.status_code == 200
    draft = up.json()

    # Repeated fields appear as ONE row each with target_count == 2
    assert [f["label"] for f in draft["fields"]] == ["Candidate Name", "Email", "Location"]
    by_label = {f["label"]: f for f in draft["fields"]}
    assert by_label["Candidate Name"]["target_count"] == 2
    assert by_label["Email"]["target_count"] == 2
    assert by_label["Location"]["target_count"] == 1

    # Dismiss Candidate Name, keep Email and Location
    kept = [
        {"key": f["key"], "matched_key": None, "rule": f["rule"]}
        for f in draft["fields"]
        if f["label"] != "Candidate Name"
    ]
    confirm = await api_client.post(
        f"/api/templates/drafts/{draft['draft_id']}/confirm",
        json={"fields": kept, "instruction_ids": []},
    )
    assert confirm.status_code == 201
    created_id = uuid.UUID(confirm.json()["id"])

    saved_template = await db_session.get(Template, created_id)
    assert saved_template is not None
    saved_fields = saved_template.schema["fields"]
    active_saved = [f for f in saved_fields if not f.get("dismissed")]
    dismissed_saved = [f for f in saved_fields if f.get("dismissed")]
    assert [f["label"] for f in active_saved] == ["Email", "Location"]
    assert [f["label"] for f in dismissed_saved] == ["Candidate Name"]
    assert confirm.json()["field_count"] == 2
    assert active_saved[0]["targets"] == [
        {
            "anchor": "p1",
            "label_anchor": None,
            "fill_pattern": "label_value",
            "placeholder": None,
        },
        {
            "anchor": "t0_r1_c1",
            "label_anchor": "t0_r1_c0",
            "fill_pattern": "table_cell",
            "placeholder": None,
        },
    ]
    assert len(active_saved[1]["targets"]) == 1


async def test_confirm_template_keeps_committed_blob_if_post_commit_refresh_fails(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
    fake_blobs: tuple[dict[str, bytes], list[str]],
    draft_store: DraftStore,
) -> None:
    uploaded, deleted = fake_blobs
    await _login(api_client, MANAGER_EMAIL)

    docx_bytes = _make_template_docx(fields=[("Email", "a@b.com")])
    up = await api_client.post(
        "/api/templates/upload",
        files={"file": ("v1.docx", docx_bytes, DOCX_MIME)},
    )
    assert up.status_code == 200
    draft = up.json()

    orig_refresh = db_session.refresh

    async def _boom_refresh(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("Post-commit refresh error")

    db_session.refresh = _boom_refresh  # type: ignore[method-assign]
    try:
        with pytest.raises(RuntimeError, match="Post-commit refresh error"):
            await api_client.post(
                f"/api/templates/drafts/{draft['draft_id']}/confirm",
                json={
                    "fields": [
                        {"key": f["key"], "matched_key": None, "rule": f["rule"]}
                        for f in draft["fields"]
                    ],
                    "instruction_ids": [],
                },
            )
    finally:
        db_session.refresh = orig_refresh  # type: ignore[method-assign]

    # DB committed cleanly, so the uploaded template blob must NOT have been deleted
    assert len(uploaded) == 1
    assert deleted == []


async def test_template_file_download_edit_revisions_and_conflict_handling(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
    fake_blobs: tuple[dict[str, bytes], list[str]],
    draft_store: DraftStore,
) -> None:
    from app.api.templates import download_blob_dependency

    uploaded, _deleted = fake_blobs

    async def _download(path: str) -> bytes:
        if path not in uploaded:
            raise FileNotFoundError(path)
        return uploaded[path]

    app.dependency_overrides[download_blob_dependency] = lambda: _download

    # 1. Manager uploads & confirms v1 with one dismissed field, one dismissed instruction,
    #    and a custom date_format override.
    await _login(api_client, MANAGER_EMAIL)
    v1_docx = _make_template_docx(
        fields=[("Email", ""), ("Location", ""), ("Hobbies", "")],
        include_comments=True,
        instruction="List from oldest to most recent.",
    )
    up1 = await api_client.post(
        "/api/templates/upload",
        files={"file": ("Fabrikam candidate report.docx", v1_docx, DOCX_MIME)},
    )
    assert up1.status_code == 200
    d1 = up1.json()
    assert d1["instructions"][0]["type"] == "ordering"
    assert d1["date_format"] == "D MMMM YYYY"

    confirm1_fields = [
        {"key": f["key"], "matched_key": None, "rule": f["rule"]}
        for f in d1["fields"]
        if f["label"] != "Hobbies"
    ]
    c1 = await api_client.post(
        f"/api/templates/drafts/{d1['draft_id']}/confirm",
        json={
            "fields": confirm1_fields,
            "instruction_ids": [],
            "date_format": "DD/MM/YYYY",
        },
    )
    assert c1.status_code == 201
    v1 = c1.json()
    assert v1["version_number"] == 1
    assert v1["field_count"] == 3  # Email, Location, Comments (Hobbies is dismissed)
    assert v1["created_by_email"] == MANAGER_EMAIL
    assert v1["derived_from_version"] is None

    # 2. Consultant is blocked (403) from /file, /schema, and /revisions
    await _login(api_client, CONSULTANT_EMAIL)
    assert (await api_client.get(f"/api/templates/{v1['id']}/file")).status_code == 403
    assert (await api_client.get(f"/api/templates/{v1['id']}/schema")).status_code == 403
    assert (
        await api_client.post(
            f"/api/templates/{v1['id']}/revisions",
            json={"fields": [], "instructions": []},
        )
    ).status_code == 403

    # 3. Manager downloads v1 .docx with versioned filename
    await _login(api_client, MANAGER_EMAIL)
    dl = await api_client.get(f"/api/templates/{v1['id']}/file")
    assert dl.status_code == 200
    assert dl.content == v1_docx
    assert "Fabrikam candidate report (v1).docx" in dl.headers["content-disposition"]

    # 4. Manager opens Edit rules on Active v1 -> sees dismissed Hobbies & dismissed instruction
    edit_res = await api_client.get(f"/api/templates/{v1['id']}/schema")
    assert edit_res.status_code == 200
    edit_data = edit_res.json()
    assert edit_data["version_number"] == 1
    assert edit_data["next_version_number"] == 2
    assert edit_data["date_format_detected"] == "D MMMM YYYY"
    assert edit_data["date_format"] == "DD/MM/YYYY"
    fields_by_label = {f["label"]: f for f in edit_data["fields"]}
    assert fields_by_label["Hobbies"]["dismissed"] is True
    assert fields_by_label["Location"]["dismissed"] is False
    assert edit_data["instructions"][0]["dismissed"] is True

    # 5. Save revision as v2 (zero AI calls, zero extra blob uploads):
    #    restore Hobbies + instruction, flip Location to remove_line, reset date_format
    blobs_before = len(uploaded)
    rev_fields = [
        {
            "key": f["key"],
            "rule": "remove_line" if f["label"] == "Location" else f["rule"],
            "dismissed": False,
        }
        for f in edit_data["fields"]
    ]
    rev_res = await api_client.post(
        f"/api/templates/{v1['id']}/revisions",
        json={
            "fields": rev_fields,
            "instructions": [{"id": edit_data["instructions"][0]["id"], "dismissed": False}],
            "date_format": "D MMMM YYYY",
        },
    )
    assert rev_res.status_code == 201
    v2 = rev_res.json()
    assert v2["version_number"] == 2
    assert v2["status"] == "active"
    assert v2["derived_from_version"] == 1
    assert v2["field_count"] == 4  # Hobbies restored
    assert len(uploaded) == blobs_before  # Reused v1 blob path!

    # Both v1 and v2 share the same docx_file_path and v1 download still works
    saved_v1 = await db_session.get(Template, uuid.UUID(v1["id"]))
    saved_v2 = await db_session.get(Template, uuid.UUID(v2["id"]))
    assert saved_v1 is not None and saved_v2 is not None
    assert saved_v1.status == "archived"
    assert saved_v2.docx_file_path == saved_v1.docx_file_path
    assert (await api_client.get(f"/api/templates/{v1['id']}/file")).status_code == 200

    # 6. Archived version cannot be edited -> 409 Conflict with active_version_number=2
    archived_schema = await api_client.get(f"/api/templates/{v1['id']}/schema")
    assert archived_schema.status_code == 409
    assert archived_schema.json()["detail"]["active_version_number"] == 2

    stale_rev = await api_client.post(
        f"/api/templates/{v1['id']}/revisions",
        json={"fields": rev_fields, "instructions": []},
    )
    assert stale_rev.status_code == 409
    assert stale_rev.json()["detail"]["active_version_number"] == 2

    # 7. Concurrent active-version change during draft review -> 409 on confirm, rebase recovers
    up_draft = await api_client.post(
        "/api/templates/upload",
        files={"file": ("v3_upload.docx", v1_docx, DOCX_MIME)},
    )
    assert up_draft.status_code == 200
    d3 = up_draft.json()
    assert d3["active_version_number"] == 2

    # Meanwhile, someone reactivates v1
    assert (await api_client.post(f"/api/templates/{v1['id']}/reactivate")).status_code == 200

    stale_confirm = await api_client.post(
        f"/api/templates/drafts/{d3['draft_id']}/confirm",
        json={
            "fields": [
                {"key": f["key"], "matched_key": f["matched_key"], "rule": f["rule"]}
                for f in d3["fields"]
            ],
            "instruction_ids": [],
        },
    )
    assert stale_confirm.status_code == 409
    assert stale_confirm.json()["detail"]["active_version_number"] == 1

    # Rebase draft against v1 and confirm cleanly
    rebased = await api_client.post(f"/api/templates/drafts/{d3['draft_id']}/rebase")
    assert rebased.status_code == 200
    d3_rebased = rebased.json()
    assert d3_rebased["active_version_number"] == 1
    c3 = await api_client.post(
        f"/api/templates/drafts/{d3_rebased['draft_id']}/confirm",
        json={
            "fields": [
                {"key": f["key"], "matched_key": f["matched_key"], "rule": f["rule"]}
                for f in d3_rebased["fields"]
            ],
            "instruction_ids": [],
        },
    )
    assert c3.status_code == 201
    assert c3.json()["version_number"] == 3


async def test_reactivate_template_maps_integrity_error_to_409(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy.exc import IntegrityError

    manager = seeded_users["daniel.okafor@fabrikam.example"]
    t1 = Template(
        uploaded_by=manager.id,
        version_number=1,
        status="archived",
        file_name="v1.docx",
        schema={"fields": [], "cover_metadata": [], "instructions": []},
        docx_file_path="templates/v1.docx",
    )
    t2 = Template(
        uploaded_by=manager.id,
        version_number=2,
        status="active",
        file_name="v2.docx",
        schema={"fields": [], "cover_metadata": [], "instructions": []},
        docx_file_path="templates/v2.docx",
    )
    db_session.add_all([t1, t2])
    await db_session.commit()

    await _login(api_client, manager.email)

    original_commit = db_session.commit
    failed_once = False

    async def _conflict_commit() -> None:
        nonlocal failed_once
        if not failed_once:
            failed_once = True
            raise IntegrityError(
                "UPDATE templates SET status = 'active'",
                {},
                Exception("UNIQUE constraint failed: uq_templates_single_active"),
            )
        await original_commit()

    monkeypatch.setattr(db_session, "commit", _conflict_commit)

    res = await api_client.post(f"/api/templates/{t1.id}/reactivate")
    assert res.status_code == 409
    assert res.json()["detail"]["code"] == "active_version_changed"
    assert res.json()["detail"]["active_version_number"] == 2


