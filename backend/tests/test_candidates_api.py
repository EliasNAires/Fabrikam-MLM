import asyncio
import logging
import uuid
import zipfile
from io import BytesIO
from typing import Any

import httpx
import pymupdf
import pytest
from docx import Document

from app.adapters.ai import MockAIClient
from app.api.candidates import (
    BlobOps,
    get_blob_ops_dependency,
    get_cv_pipeline_dependency,
    get_event_hub_dependency,
    get_sse_heartbeat_seconds,
    get_sse_max_frames,
)
from app.main import app
from app.models import Candidate, Position, Report, Template, User
from app.services.cv_pipeline import CvPipeline
from app.services.events import PositionEventHub
from app.services.seed import DEFAULT_SEED_PASSWORD
from app.services.token_bucket import SlidingWindowTokenBucket
from tests.conftest import AsyncSessionAdapter

MANAGER_EMAIL = "daniel.okafor@fabrikam.example"
CONSULTANT_EMAIL = "clara.whitfield@fabrikam.example"
SECOND_CONSULTANT_EMAIL = "priya.shah@fabrikam.example"


def _make_pdf(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def _make_template_docx_and_schema(version_marker: str = "v1") -> tuple[bytes, dict[str, Any]]:
    doc = Document()
    doc.add_paragraph("Candidate Name")
    doc.add_paragraph("Confidential for [Client Name]")
    doc.add_paragraph("Date:\t2 November 2026")
    doc.add_paragraph("Prepared by: consultant@fabrikam.example")
    doc.add_paragraph(f"Template Marker: {version_marker}")
    table = doc.add_table(rows=3, cols=2)
    table.rows[0].cells[0].text = "Email"
    table.rows[0].cells[1].text = "example@fabrikam.example"
    table.rows[1].cells[0].text = "Mobile"
    table.rows[1].cells[1].text = "+46 70 000 0000"
    table.rows[2].cells[0].text = "Marital status"
    table.rows[2].cells[1].text = "Married"
    doc.add_paragraph("[Write your comments on the candidate here.]")

    buf = BytesIO()
    doc.save(buf)
    schema = {
        "date_format": "D MMMM YYYY",
        "cover_metadata": [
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
                "kind": "date",
                "label": "Date",
                "anchor": "p2",
                "fill_pattern": "label_value",
                "placeholder": None,
            },
            {
                "kind": "prepared_by",
                "label": "Prepared by",
                "anchor": "p3",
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
                        "anchor": "t0_r0_c1",
                        "label_anchor": "t0_r0_c0",
                        "fill_pattern": "table_cell",
                        "placeholder": None,
                    }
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
                "key": "comments",
                "label": "Comments",
                "kind": "single",
                "kind_label": "Filled in by hand",
                "section": "Comments",
                "targets": [
                    {
                        "anchor": "p5",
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
        "instructions": [],
    }
    return buf.getvalue(), schema


async def _login(client: httpx.AsyncClient, email: str) -> None:
    resp = await client.post(
        "/api/auth/login",
        json={"email": email, "password": DEFAULT_SEED_PASSWORD},
    )
    assert resp.status_code == 200


class _SessionCtx:
    def __init__(self, session: AsyncSessionAdapter) -> None:
        self._session = session

    async def __aenter__(self) -> AsyncSessionAdapter:
        return self._session

    async def __aexit__(self, *_args: Any) -> None:
        return None


@pytest.fixture
async def pipeline_env(
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
) -> dict[str, Any]:
    blobs: dict[str, bytes] = {}
    deleted_blobs: list[str] = []
    deleted_prefixes: list[str] = []

    async def _upload(path: str, data: bytes, _content_type: str | None = None) -> None:
        blobs[path] = data

    async def _download(path: str) -> bytes:
        if path not in blobs:
            raise FileNotFoundError(path)
        return blobs[path]

    async def _delete(path: str) -> None:
        deleted_blobs.append(path)
        blobs.pop(path, None)

    async def _delete_prefix(prefix: str) -> None:
        deleted_prefixes.append(prefix)
        for key in [k for k in blobs if k.startswith(prefix)]:
            deleted_blobs.append(key)
            blobs.pop(key, None)

    blob_ops = BlobOps(
        upload=_upload,
        download=_download,
        delete=_delete,
        delete_prefix=_delete_prefix,
    )
    event_hub = PositionEventHub()
    ai_client = MockAIClient()
    token_bucket = SlidingWindowTokenBucket(tpm_limit=10_000)

    pipeline = CvPipeline(
        session_factory=lambda: _SessionCtx(db_session),
        ai_client=ai_client,
        blob_ops=blob_ops,
        token_bucket=token_bucket,
        event_hub=event_hub,
        worker_count=2,
    )
    await pipeline.start()

    # Seed an active template + one position
    tpl_bytes, tpl_schema = _make_template_docx_and_schema("v1")
    tpl_id = uuid.uuid4()
    tpl_path = f"templates/{tpl_id}.docx"
    blobs[tpl_path] = tpl_bytes
    template = Template(
        id=tpl_id,
        uploaded_by=seeded_users[MANAGER_EMAIL].id,
        version_number=1,
        status="active",
        file_name="fabrikam_v1.docx",
        schema=tpl_schema,
        docx_file_path=tpl_path,
    )
    position = Position(
        created_by=seeded_users[CONSULTANT_EMAIL].id,
        job_title="Chief Financial Officer",
        hiring_company="Contoso Energy",
    )
    db_session.add(template)
    db_session.add(position)
    await db_session.commit()

    app.dependency_overrides[get_blob_ops_dependency] = lambda: blob_ops
    app.dependency_overrides[get_event_hub_dependency] = lambda: event_hub
    app.dependency_overrides[get_cv_pipeline_dependency] = lambda: pipeline
    app.dependency_overrides[get_sse_heartbeat_seconds] = lambda: 0.05
    app.dependency_overrides[get_sse_max_frames] = lambda: 2

    try:
        yield {
            "blobs": blobs,
            "deleted_blobs": deleted_blobs,
            "deleted_prefixes": deleted_prefixes,
            "blob_ops": blob_ops,
            "event_hub": event_hub,
            "pipeline": pipeline,
            "ai_client": ai_client,
            "position": position,
            "template": template,
            "users": seeded_users,
        }
    finally:
        await pipeline.stop()


async def test_unauthenticated_candidate_endpoints_return_401(
    api_client: httpx.AsyncClient,
    pipeline_env: dict[str, Any],
) -> None:
    pos_id = pipeline_env["position"].id
    cand_id = uuid.uuid4()
    assert (await api_client.get(f"/api/positions/{pos_id}/events")).status_code == 401
    assert (
        await api_client.post(
            f"/api/positions/{pos_id}/candidates/upload",
            files=[("files", ("cv.pdf", b"%PDF-1.4\n", "application/pdf"))],
            data={"client_ids": ["u-1"]},
        )
    ).status_code == 401
    assert (
        await api_client.post(
            f"/api/positions/{pos_id}/candidates/{cand_id}/cv",
            files={"file": ("cv.pdf", b"%PDF-1.4\n", "application/pdf")},
        )
    ).status_code == 401
    assert (await api_client.post(f"/api/positions/{pos_id}/regenerate")).status_code == 401
    assert (
        await api_client.post(f"/api/positions/{pos_id}/candidates/{cand_id}/regenerate")
    ).status_code == 401
    assert (
        await api_client.delete(f"/api/positions/{pos_id}/candidates/{cand_id}")
    ).status_code == 401
    assert (
        await api_client.get(f"/api/positions/{pos_id}/candidates/{cand_id}/report")
    ).status_code == 401
    assert (await api_client.get(f"/api/positions/{pos_id}/reports.zip")).status_code == 401


async def test_batch_upload_validates_extracts_renders_flags_isolates_invalid_and_logs_no_pii(
    api_client: httpx.AsyncClient,
    pipeline_env: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    pos_id = pipeline_env["position"].id
    uploader_id = pipeline_env["users"][CONSULTANT_EMAIL].id
    other_user_id = pipeline_env["users"][SECOND_CONSULTANT_EMAIL].id
    event_hub: PositionEventHub = pipeline_env["event_hub"]
    pipeline: CvPipeline = pipeline_env["pipeline"]

    uploader_events: list[dict[str, Any]] = []
    other_events: list[dict[str, Any]] = []

    async def _collect(user_id: uuid.UUID, sink: list[dict[str, Any]]) -> None:
        async with event_hub.subscribe(pos_id, user_id) as queue:
            while True:
                sink.append(await queue.get())

    t1 = asyncio.create_task(_collect(uploader_id, uploader_events))
    t2 = asyncio.create_task(_collect(other_user_id, other_events))
    await asyncio.sleep(0.01)

    good_pdf = _make_pdf(
        "Henrik Dahl\n"
        "Chief Operating Officer at Nordic Energy\n"
        "Email: henrik.dahl@example.test\n"
        "Mobile: +46 70 111 2233\n"
        "Experience: Led international operations for 12 years across Northern Europe."
    )
    cover_pdf = _make_pdf(
        "Dear Hiring Committee,\n"
        "I am writing to express my strong interest in the CFO role at Contoso.\n"
        "Please find my enclosed application materials for your review."
    )
    german_pdf = _make_pdf(
        "Lebenslauf\n"
        "Berufserfahrung als Geschaeftsfuehrer in Muenchen und Hamburg seit 2015.\n"
        "Ausbildung: Diplom-Kaufmann an der Universitaet Muenchen."
    )
    missing_contact_pdf = _make_pdf(
        "Maya Soren\n"
        "VP Finance at Boreal Group\n"
        "Email: maya.soren@example.test\n"
        "Experience: Directed corporate finance, M&A, and investor relations for 10 years."
    )

    with caplog.at_level(logging.INFO):
        resp = await api_client.post(
            f"/api/positions/{pos_id}/candidates/upload",
            files=[
                ("files", ("henrik_dahl_cv.pdf", good_pdf, "application/pdf")),
                ("files", ("cover_letter.pdf", cover_pdf, "application/pdf")),
                ("files", ("non_english_german.pdf", german_pdf, "application/pdf")),
                ("files", ("missing_contact_maya.pdf", missing_contact_pdf, "application/pdf")),
                ("files", ("corrupt.pdf", b"not a pdf", "application/pdf")),
            ],
            data={
                "client_ids": ["c-good", "c-cover", "c-de", "c-missing", "c-bad"],
                "skip_validation": "false",
            },
        )
        assert resp.status_code == 202
        body = resp.json()
        assert set(body["accepted"]) == {"c-good", "c-cover", "c-de", "c-missing"}
        assert len(body["rejected"]) == 1
        assert body["rejected"][0]["client_id"] == "c-bad"

        await pipeline.wait_idle()
        await asyncio.sleep(0.02)

    t1.cancel()
    t2.cancel()

    # SSE privacy: uploader got job events; other viewer got ONLY shared report events
    good_stages = [
        e["job"]["kind"]
        for e in uploader_events
        if e["type"] == "job" and e["client_id"] == "c-good"
    ]
    assert "validating" in good_stages
    assert "extracting" in good_stages
    assert "generating" in good_stages
    assert good_stages[-1] == "ready"

    cover_final = [
        e["job"] for e in uploader_events if e["type"] == "job" and e["client_id"] == "c-cover"
    ][-1]
    assert cover_final == {"kind": "flagged", "reason": "not_cv"}

    german_final = [
        e["job"] for e in uploader_events if e["type"] == "job" and e["client_id"] == "c-de"
    ][-1]
    assert german_final == {"kind": "flagged", "reason": "not_english"}

    assert all(e["type"] == "report" for e in other_events)
    assert len(other_events) == 2

    # Position detail now has ONLY the 2 valid candidates (flagged/invalid were never saved)
    detail = (await api_client.get(f"/api/positions/{pos_id}")).json()
    assert detail["candidate_count"] == 2
    assert detail["ready_count"] == 2
    by_name = {c["full_name"]: c for c in detail["candidates"]}
    assert "Henrik Dahl" in by_name
    assert "Maya Soren" in by_name
    assert by_name["Maya Soren"]["blank_fields"] == ["Mobile"]

    # Download individual .docx and verify cover metadata + manual slot
    henrik_id = by_name["Henrik Dahl"]["id"]
    dl = await api_client.get(f"/api/positions/{pos_id}/candidates/{henrik_id}/report")
    assert dl.status_code == 200
    doc = Document(BytesIO(dl.content))
    full_text = "\n".join(p.text for p in doc.paragraphs)
    assert "Henrik Dahl" in full_text
    assert "Confidential for Contoso Energy" in full_text
    assert CONSULTANT_EMAIL in full_text
    assert "[Write your comments on the candidate here.]" in full_text

    # Zero PII in application logs
    all_logs = "\n".join(r.getMessage() for r in caplog.records)
    assert "Henrik Dahl" not in all_logs
    assert "henrik.dahl@example.test" not in all_logs
    assert "Maya Soren" not in all_logs


async def test_skip_validation_override_and_batch_size_cap(
    api_client: httpx.AsyncClient,
    pipeline_env: dict[str, Any],
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    pos_id = pipeline_env["position"].id
    pipeline: CvPipeline = pipeline_env["pipeline"]

    # > 25 files rejected with 400
    too_many = [("files", (f"f{i}.pdf", b"%PDF-1.4\n", "application/pdf")) for i in range(26)]
    resp_26 = await api_client.post(
        f"/api/positions/{pos_id}/candidates/upload",
        files=too_many,
        data={"client_ids": [f"id-{i}" for i in range(26)]},
    )
    assert resp_26.status_code == 400

    # skip_validation=true processes cover_letter.pdf directly
    cover_pdf = _make_pdf(
        "Clara Lind\n"
        "Dear Hiring Manager, this file has cover_letter in its filename but is actually a CV.\n"
        "VP Product at Horizon Systems with 10 years of SaaS leadership."
    )
    resp = await api_client.post(
        f"/api/positions/{pos_id}/candidates/upload",
        files=[("files", ("cover_letter.pdf", cover_pdf, "application/pdf"))],
        data={"client_ids": ["override-1"], "skip_validation": "true"},
    )
    assert resp.status_code == 202
    await pipeline.wait_idle()

    detail = (await api_client.get(f"/api/positions/{pos_id}")).json()
    assert detail["candidate_count"] == 1


async def _upload_candidates(
    api_client: httpx.AsyncClient,
    pipeline_env: dict[str, Any],
    items: list[tuple[str, str, bytes]],
) -> dict[str, dict[str, Any]]:
    """Upload synthetic PDFs, wait for the pipeline, and return candidates by full_name."""
    pos_id = pipeline_env["position"].id
    pipeline: CvPipeline = pipeline_env["pipeline"]
    resp = await api_client.post(
        f"/api/positions/{pos_id}/candidates/upload",
        files=[("files", (fname, pdf, "application/pdf")) for _, fname, pdf in items],
        data={"client_ids": [cid for cid, _, _ in items]},
    )
    assert resp.status_code == 202
    await pipeline.wait_idle()
    detail = (await api_client.get(f"/api/positions/{pos_id}")).json()
    return {c["full_name"]: c for c in detail["candidates"]}


async def _activate_v2_template(
    db_session: AsyncSessionAdapter,
    pipeline_env: dict[str, Any],
) -> Template:
    v2_bytes, v2_schema = _make_template_docx_and_schema("v2")
    v2_id = uuid.uuid4()
    v2_path = f"templates/{v2_id}.docx"
    pipeline_env["blobs"][v2_path] = v2_bytes
    pipeline_env["template"].status = "archived"
    await db_session.flush()
    v2_tpl = Template(
        id=v2_id,
        uploaded_by=pipeline_env["users"][MANAGER_EMAIL].id,
        version_number=2,
        status="active",
        file_name="fabrikam_v2.docx",
        schema=v2_schema,
        docx_file_path=v2_path,
    )
    db_session.add(v2_tpl)
    await db_session.commit()
    return v2_tpl


async def test_duplicate_candidate_names_populate_duplicate_of_and_deduplicate_zip(
    api_client: httpx.AsyncClient,
    pipeline_env: dict[str, Any],
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    pos_id = pipeline_env["position"].id
    pipeline: CvPipeline = pipeline_env["pipeline"]

    cv_bytes = _make_pdf(
        "Henrik Dahl\n"
        "Chief Operating Officer at Nordic Energy\n"
        "Email: henrik@example.test\n"
        "Mobile: +46 70 222 3344\n"
        "Experience: Executive leadership across European industrial groups."
    )
    resp = await api_client.post(
        f"/api/positions/{pos_id}/candidates/upload",
        files=[
            ("files", ("henrik_1.pdf", cv_bytes, "application/pdf")),
            ("files", ("henrik_2.pdf", cv_bytes, "application/pdf")),
        ],
        data={"client_ids": ["h1", "h2"]},
    )
    assert resp.status_code == 202
    await pipeline.wait_idle()

    detail = (await api_client.get(f"/api/positions/{pos_id}")).json()
    assert len(detail["candidates"]) == 2
    assert detail["candidates"][0]["duplicate_of"] == [
        f"Henrik Dahl (Chief Operating Officer · Nordic Energy · prepared by {CONSULTANT_EMAIL})"
    ]

    zip_resp = await api_client.get(f"/api/positions/{pos_id}/reports.zip")
    assert zip_resp.status_code == 200
    with zipfile.ZipFile(BytesIO(zip_resp.content)) as zf:
        assert sorted(zf.namelist()) == ["Henrik_Dahl.docx", "Henrik_Dahl_2.docx"]


async def test_regeneration_enforces_409_busy_guard_and_upgrades_ready_reports_to_active_template(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    pipeline_env: dict[str, Any],
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    pos_id = pipeline_env["position"].id
    pipeline: CvPipeline = pipeline_env["pipeline"]

    cv_a = _make_pdf(
        "Henrik Dahl\n"
        "Chief Operating Officer at Nordic Energy\n"
        "Email: henrik@example.test\n"
        "Mobile: +46 70 222 3344\n"
        "Experience: Executive leadership across European industrial groups."
    )
    cv_b = _make_pdf(
        "Maya Soren\n"
        "VP Finance at Boreal Group\n"
        "Email: maya@example.test\n"
        "Mobile: +46 70 222 5566\n"
        "Experience: Led corporate finance across Nordic listed groups."
    )
    by_name = await _upload_candidates(
        api_client,
        pipeline_env,
        [("h1", "henrik.pdf", cv_a), ("m1", "maya.pdf", cv_b)],
    )
    cand_a_id = by_name["Henrik Dahl"]["id"]
    cand_b_id = by_name["Maya Soren"]["id"]

    await _activate_v2_template(db_session, pipeline_env)

    cand_a_obj = await db_session.get(Candidate, uuid.UUID(cand_a_id))
    assert cand_a_obj is not None and cand_a_obj.report is not None
    cand_a_obj.report.status = "extracting"
    await db_session.commit()

    conflict_resp = await api_client.post(
        f"/api/positions/{pos_id}/candidates/{cand_a_id}/regenerate"
    )
    assert conflict_resp.status_code == 409

    bulk_resp = await api_client.post(f"/api/positions/{pos_id}/regenerate", json={})
    assert bulk_resp.status_code == 202
    assert bulk_resp.json()["queued_ids"] == [cand_b_id]
    assert bulk_resp.json()["skipped_ids"] == [cand_a_id]
    await pipeline.wait_idle()

    detail_after_bulk = (await api_client.get(f"/api/positions/{pos_id}")).json()
    by_id = {c["id"]: c for c in detail_after_bulk["candidates"]}
    assert by_id[cand_b_id]["template_version"] == 2
    dl_b = await api_client.get(f"/api/positions/{pos_id}/candidates/{cand_b_id}/report")
    doc_b_text = "\n".join(p.text for p in Document(BytesIO(dl_b.content)).paragraphs)
    assert "Template Marker: v2" in doc_b_text


async def test_replace_cv_updates_candidate_name_and_regenerates_with_active_template(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    pipeline_env: dict[str, Any],
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    pos_id = pipeline_env["position"].id
    pipeline: CvPipeline = pipeline_env["pipeline"]

    orig_cv = _make_pdf(
        "Henrik Dahl\n"
        "Chief Operating Officer at Nordic Energy\n"
        "Email: henrik@example.test\n"
        "Mobile: +46 70 222 3344\n"
        "Experience: Executive leadership across European industrial groups."
    )
    by_name = await _upload_candidates(api_client, pipeline_env, [("h1", "henrik.pdf", orig_cv)])
    cand_id = by_name["Henrik Dahl"]["id"]

    await _activate_v2_template(db_session, pipeline_env)

    newer_pdf = _make_pdf(
        "Henrik Dahl-Svensson\n"
        "Chief Executive Officer at Aurora Grid\n"
        "Email: ceo@aurora.example\n"
        "Mobile: +46 70 999 8877\n"
        "Experience: Appointed CEO in 2026 leading 1,200 staff across Europe."
    )
    replace_resp = await api_client.post(
        f"/api/positions/{pos_id}/candidates/{cand_id}/cv",
        files={"file": ("henrik_2026.pdf", newer_pdf, "application/pdf")},
    )
    assert replace_resp.status_code == 202
    await pipeline.wait_idle()

    detail_after_replace = (await api_client.get(f"/api/positions/{pos_id}")).json()
    by_id = {c["id"]: c for c in detail_after_replace["candidates"]}
    assert by_id[cand_id]["full_name"] == "Henrik Dahl-Svensson"
    assert by_id[cand_id]["template_version"] == 2


async def test_delete_candidate_is_manager_only_and_removes_blobs(
    api_client: httpx.AsyncClient,
    pipeline_env: dict[str, Any],
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    pos_id = pipeline_env["position"].id

    cv_bytes = _make_pdf(
        "Henrik Dahl\n"
        "Chief Operating Officer at Nordic Energy\n"
        "Email: henrik@example.test\n"
        "Mobile: +46 70 222 3344\n"
        "Experience: Executive leadership across European industrial groups."
    )
    by_name = await _upload_candidates(api_client, pipeline_env, [("h1", "henrik.pdf", cv_bytes)])
    cand_id = by_name["Henrik Dahl"]["id"]

    assert (
        await api_client.delete(f"/api/positions/{pos_id}/candidates/{cand_id}")
    ).status_code == 403

    await _login(api_client, MANAGER_EMAIL)
    del_resp = await api_client.delete(f"/api/positions/{pos_id}/candidates/{cand_id}")
    assert del_resp.status_code == 204
    assert len(pipeline_env["deleted_blobs"]) >= 2

    final_detail = (await api_client.get(f"/api/positions/{pos_id}")).json()
    assert final_detail["candidates"] == []


async def test_sse_stream_emits_connected_comment_and_ping_heartbeats(
    api_client: httpx.AsyncClient,
    pipeline_env: dict[str, Any],
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    pos_id = pipeline_env["position"].id

    chunks: list[str] = []
    async with api_client.stream("GET", f"/api/positions/{pos_id}/events") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["x-accel-buffering"] == "no"
        async for line in response.aiter_lines():
            if line:
                chunks.append(line)
            if ": ping" in chunks:
                break

    assert ": connected" in chunks
    assert ": ping" in chunks


async def test_commit_failure_cleans_up_uploaded_blobs_and_failed_regen_keeps_previous_docx(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    pipeline_env: dict[str, Any],
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    pos_id = pipeline_env["position"].id
    blobs: dict[str, bytes] = pipeline_env["blobs"]
    pipeline: CvPipeline = pipeline_env["pipeline"]

    # 1. Create a valid candidate first
    cv_bytes = _make_pdf(
        "Lukas Berg\n"
        "VP Engineering at Nordic Cloud\n"
        "Email: lukas@example.test\n"
        "Mobile: +46 70 444 5566\n"
        "Experience: Built distributed platform teams across Stockholm and Berlin."
    )
    resp = await api_client.post(
        f"/api/positions/{pos_id}/candidates/upload",
        files=[("files", ("lukas_cv.pdf", cv_bytes, "application/pdf"))],
        data={"client_ids": ["lukas-1"]},
    )
    assert resp.status_code == 202
    await pipeline.wait_idle()

    detail = (await api_client.get(f"/api/positions/{pos_id}")).json()
    cand_id = detail["candidates"][0]["id"]
    orig_dl = await api_client.get(f"/api/positions/{pos_id}/candidates/{cand_id}/report")
    assert orig_dl.status_code == 200
    orig_bytes = orig_dl.content

    # 2. Simulate AI failure on regen -> status=failed, previous .docx stays downloadable
    async def _failing_ai(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("Simulated AI outage")

    original_method = pipeline_env["ai_client"].generate_structured_with_usage
    pipeline_env["ai_client"].generate_structured_with_usage = _failing_ai  # type: ignore[method-assign]
    try:
        regen = await api_client.post(f"/api/positions/{pos_id}/candidates/{cand_id}/regenerate")
        assert regen.status_code == 202
        await pipeline.wait_idle()
    finally:
        pipeline_env["ai_client"].generate_structured_with_usage = original_method  # type: ignore[method-assign]

    detail_failed = (await api_client.get(f"/api/positions/{pos_id}")).json()
    assert detail_failed["candidates"][0]["status"] == "failed"
    still_dl = await api_client.get(f"/api/positions/{pos_id}/candidates/{cand_id}/report")
    assert still_dl.status_code == 200
    assert still_dl.content == orig_bytes

    # 3. Simulate DB commit failure on new upload -> uploaded PDF & .docx blobs are cleaned up
    blobs_before = set(blobs.keys())
    orig_commit = db_session.commit

    async def _boom_commit() -> None:
        raise RuntimeError("Simulated DB commit failure")

    db_session.commit = _boom_commit  # type: ignore[method-assign]
    try:
        upload_fail = await api_client.post(
            f"/api/positions/{pos_id}/candidates/upload",
            files=[("files", ("commit_fail.pdf", cv_bytes, "application/pdf"))],
            data={"client_ids": ["fail-commit-1"]},
        )
        assert upload_fail.status_code == 202
        await pipeline.wait_idle()
    finally:
        db_session.commit = orig_commit  # type: ignore[method-assign]
        await db_session.rollback()

    assert set(blobs.keys()) == blobs_before


async def test_batch_snapshots_active_template_even_if_new_template_activates_mid_batch(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    pipeline_env: dict[str, Any],
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    pos_id = pipeline_env["position"].id
    blobs: dict[str, bytes] = pipeline_env["blobs"]
    pipeline: CvPipeline = pipeline_env["pipeline"]

    # Pause workers before enqueueing so we can activate v2 BEFORE the job runs
    await pipeline.stop()
    pipeline._started = True  # allow enqueueing while workers are paused

    cv_bytes = _make_pdf(
        "Astrid Holm\n"
        "Chief Strategy Officer at Baltic Ventures\n"
        "Email: astrid@example.test\n"
        "Mobile: +46 70 888 9900\n"
        "Experience: Led corporate strategy and M&A across Northern Europe for 14 years."
    )
    resp = await api_client.post(
        f"/api/positions/{pos_id}/candidates/upload",
        files=[("files", ("astrid_cv.pdf", cv_bytes, "application/pdf"))],
        data={"client_ids": ["snap-1"]},
    )
    assert resp.status_code == 202

    # Now activate v2 BEFORE the worker picks up snap-1
    v2_bytes, v2_schema = _make_template_docx_and_schema("v2")
    v2_id = uuid.uuid4()
    v2_path = f"templates/{v2_id}.docx"
    blobs[v2_path] = v2_bytes
    pipeline_env["template"].status = "archived"
    await db_session.flush()
    db_session.add(
        Template(
            id=v2_id,
            uploaded_by=pipeline_env["users"][MANAGER_EMAIL].id,
            version_number=2,
            status="active",
            file_name="fabrikam_v2.docx",
            schema=v2_schema,
            docx_file_path=v2_path,
        )
    )
    await db_session.commit()

    # Resume workers and let snap-1 finish
    pipeline._started = False
    await pipeline.start()
    await pipeline.wait_idle()

    detail = (await api_client.get(f"/api/positions/{pos_id}")).json()
    assert detail["active_template_version"] == 2
    assert len(detail["candidates"]) == 1
    assert detail["candidates"][0]["template_version"] == 1


async def test_downloads_handle_non_latin1_headers_ready_filtering_and_missing_blobs(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    pipeline_env: dict[str, Any],
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    pos = pipeline_env["position"]
    pos.job_title = "Country Manager"
    pos.hiring_company = "Łódź Energy"
    tpl = pipeline_env["template"]
    clara = pipeline_env["users"][CONSULTANT_EMAIL]
    blobs: dict[str, bytes] = pipeline_env["blobs"]

    # Empty position zip returns 404
    empty_zip = await api_client.get(f"/api/positions/{pos.id}/reports.zip")
    assert empty_zip.status_code == 404

    ready_cand = Candidate(
        position_id=pos.id,
        full_name="Łukasz Nowak",
        cv_file_path=f"positions/{pos.id}/cvs/lukasz.pdf",
    )
    busy_cand = Candidate(
        position_id=pos.id,
        full_name="Busy Candidate",
        cv_file_path=f"positions/{pos.id}/cvs/busy.pdf",
    )
    db_session.add_all([ready_cand, busy_cand])
    await db_session.flush()

    ready_docx_path = f"positions/{pos.id}/reports/{ready_cand.id}/Lukasz_Nowak.docx"
    busy_docx_path = f"positions/{pos.id}/reports/{busy_cand.id}/Busy_Candidate.docx"
    blobs[ready_docx_path] = b"PK-ready-docx"
    blobs[busy_docx_path] = b"PK-busy-docx"

    db_session.add_all(
        [
            Report(
                candidate_id=ready_cand.id,
                template_id=tpl.id,
                generated_by=clara.id,
                status="ready",
                extracted_data={},
                blank_fields=[],
                docx_file_path=ready_docx_path,
            ),
            Report(
                candidate_id=busy_cand.id,
                template_id=tpl.id,
                generated_by=clara.id,
                status="extracting",
                extracted_data={},
                blank_fields=[],
                docx_file_path=busy_docx_path,
            ),
        ]
    )
    await db_session.commit()

    # Individual .docx download succeeds with RFC 5987 header for non-Latin-1 name
    dl = await api_client.get(f"/api/positions/{pos.id}/candidates/{ready_cand.id}/report")
    assert dl.status_code == 200
    assert dl.content == b"PK-ready-docx"
    disposition = dl.headers["content-disposition"]
    assert 'filename="Lukasz_Nowak.docx"' in disposition
    assert "filename*=UTF-8''%C5%81ukasz_Nowak.docx" in disposition

    # Batch .zip includes only ready reports and encodes non-Latin-1 position name safely
    zip_resp = await api_client.get(f"/api/positions/{pos.id}/reports.zip")
    assert zip_resp.status_code == 200
    zip_disposition = zip_resp.headers["content-disposition"]
    assert 'filename="Country_Manager_Lodz_Energy_reports.zip"' in zip_disposition
    assert "filename*=UTF-8''" in zip_disposition
    with zipfile.ZipFile(BytesIO(zip_resp.content)) as zf:
        assert zf.namelist() == ["Łukasz_Nowak.docx"]
        assert zf.read("Łukasz_Nowak.docx") == b"PK-ready-docx"

    # Missing blob returns 404 cleanly for both single and batch downloads
    blobs.pop(ready_docx_path)
    assert (
        await api_client.get(f"/api/positions/{pos.id}/candidates/{ready_cand.id}/report")
    ).status_code == 404
    assert (await api_client.get(f"/api/positions/{pos.id}/reports.zip")).status_code == 404


async def test_candidate_endpoints_enforce_position_scoping_404(
    api_client: httpx.AsyncClient,
    pipeline_env: dict[str, Any],
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    cv_a = _make_pdf(
        "Nora Lind\n"
        "Chief Technology Officer at Fjord Grid\n"
        "Email: nora@example.test\n"
        "Mobile: +46 70 111 0001\n"
        "Experience: Led engineering across Nordic energy infrastructure for 11 years."
    )
    by_name = await _upload_candidates(api_client, pipeline_env, [("n1", "nora.pdf", cv_a)])
    nora_id = by_name["Nora Lind"]["id"]

    wrong_pos_id = uuid.uuid4()
    assert (
        await api_client.get(f"/api/positions/{wrong_pos_id}/candidates/{nora_id}/report")
    ).status_code == 404
    assert (
        await api_client.post(f"/api/positions/{wrong_pos_id}/candidates/{nora_id}/regenerate")
    ).status_code == 404
    assert (
        await api_client.post(
            f"/api/positions/{wrong_pos_id}/candidates/{nora_id}/cv",
            files={"file": ("nora.pdf", cv_a, "application/pdf")},
        )
    ).status_code == 404


async def test_subset_bulk_regen_refreshes_only_selected_candidates_and_prepared_by_email(
    api_client: httpx.AsyncClient,
    pipeline_env: dict[str, Any],
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    pos_id = pipeline_env["position"].id
    pipeline: CvPipeline = pipeline_env["pipeline"]

    cv_a = _make_pdf(
        "Nora Lind\n"
        "Chief Technology Officer at Fjord Grid\n"
        "Email: nora@example.test\n"
        "Mobile: +46 70 111 0001\n"
        "Experience: Led engineering across Nordic energy infrastructure for 11 years."
    )
    cv_b = _make_pdf(
        "Erik Holm\n"
        "VP Operations at North Sea Logistics\n"
        "Email: erik@example.test\n"
        "Mobile: +46 70 111 0002\n"
        "Experience: Directed port operations and supply chain transformation for 13 years."
    )
    by_name = await _upload_candidates(
        api_client,
        pipeline_env,
        [("n1", "nora.pdf", cv_a), ("e1", "erik.pdf", cv_b)],
    )
    nora_id = by_name["Nora Lind"]["id"]
    erik_id = by_name["Erik Holm"]["id"]

    await _login(api_client, SECOND_CONSULTANT_EMAIL)
    bulk = await api_client.post(
        f"/api/positions/{pos_id}/regenerate",
        json={"candidate_ids": [nora_id]},
    )
    assert bulk.status_code == 202
    assert bulk.json() == {"queued_ids": [nora_id], "skipped_ids": []}
    await pipeline.wait_idle()

    after_subset = (await api_client.get(f"/api/positions/{pos_id}")).json()
    by_id = {c["id"]: c for c in after_subset["candidates"]}
    assert by_id[nora_id]["prepared_by_email"] == SECOND_CONSULTANT_EMAIL
    assert by_id[erik_id]["prepared_by_email"] == CONSULTANT_EMAIL
    nora_doc = Document(
        BytesIO(
            (await api_client.get(f"/api/positions/{pos_id}/candidates/{nora_id}/report")).content
        )
    )
    assert SECOND_CONSULTANT_EMAIL in "\n".join(p.text for p in nora_doc.paragraphs)


async def test_replace_cv_rejects_invalid_pdf_400_and_busy_report_409(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    pipeline_env: dict[str, Any],
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    pos_id = pipeline_env["position"].id

    cv_a = _make_pdf(
        "Nora Lind\n"
        "Chief Technology Officer at Fjord Grid\n"
        "Email: nora@example.test\n"
        "Mobile: +46 70 111 0001\n"
        "Experience: Led engineering across Nordic energy infrastructure for 11 years."
    )
    by_name = await _upload_candidates(api_client, pipeline_env, [("n1", "nora.pdf", cv_a)])
    nora_id = by_name["Nora Lind"]["id"]

    bad_cv = await api_client.post(
        f"/api/positions/{pos_id}/candidates/{nora_id}/cv",
        files={"file": ("broken.pdf", b"not-a-pdf", "application/pdf")},
    )
    assert bad_cv.status_code == 400

    nora_obj = await db_session.get(Candidate, uuid.UUID(nora_id))
    assert nora_obj is not None and nora_obj.report is not None
    nora_obj.report.status = "extracting"
    await db_session.commit()

    busy_cv = await api_client.post(
        f"/api/positions/{pos_id}/candidates/{nora_id}/cv",
        files={"file": ("nora_new.pdf", cv_a, "application/pdf")},
    )
    assert busy_cv.status_code == 409


async def test_failed_replace_cv_preserves_original_cv_and_report_blobs(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    pipeline_env: dict[str, Any],
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    pos_id = pipeline_env["position"].id
    pipeline: CvPipeline = pipeline_env["pipeline"]
    blobs: dict[str, bytes] = pipeline_env["blobs"]

    cv_a = _make_pdf(
        "Nora Lind\n"
        "Chief Technology Officer at Fjord Grid\n"
        "Email: nora@example.test\n"
        "Mobile: +46 70 111 0001\n"
        "Experience: Led engineering across Nordic energy infrastructure for 11 years."
    )
    by_name = await _upload_candidates(api_client, pipeline_env, [("n1", "nora.pdf", cv_a)])
    nora_id = by_name["Nora Lind"]["id"]

    nora_obj = await db_session.get(Candidate, uuid.UUID(nora_id))
    assert nora_obj is not None and nora_obj.report is not None
    nora_orig_cv = nora_obj.cv_file_path
    nora_orig_docx = nora_obj.report.docx_file_path
    nora_orig_docx_bytes = blobs[nora_orig_docx]

    async def _failing_ai(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("AI outage during CV replace")

    orig_ai = pipeline_env["ai_client"].generate_structured_with_usage
    pipeline_env["ai_client"].generate_structured_with_usage = _failing_ai  # type: ignore[method-assign]
    try:
        failed_replace = await api_client.post(
            f"/api/positions/{pos_id}/candidates/{nora_id}/cv",
            files={"file": ("nora_2026.pdf", cv_a, "application/pdf")},
        )
        assert failed_replace.status_code == 202
        await pipeline.wait_idle()
    finally:
        pipeline_env["ai_client"].generate_structured_with_usage = orig_ai  # type: ignore[method-assign]

    await db_session.refresh(nora_obj)
    assert nora_obj.cv_file_path == nora_orig_cv
    assert nora_orig_cv in blobs
    assert blobs[nora_orig_docx] == nora_orig_docx_bytes


async def test_manager_delete_candidate_scopes_to_position_and_preserves_siblings(
    api_client: httpx.AsyncClient,
    pipeline_env: dict[str, Any],
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    pos_id = pipeline_env["position"].id

    cv_a = _make_pdf(
        "Nora Lind\n"
        "Chief Technology Officer at Fjord Grid\n"
        "Email: nora@example.test\n"
        "Mobile: +46 70 111 0001\n"
        "Experience: Led engineering across Nordic energy infrastructure for 11 years."
    )
    cv_b = _make_pdf(
        "Erik Holm\n"
        "VP Operations at North Sea Logistics\n"
        "Email: erik@example.test\n"
        "Mobile: +46 70 111 0002\n"
        "Experience: Directed port operations and supply chain transformation for 13 years."
    )
    by_name = await _upload_candidates(
        api_client,
        pipeline_env,
        [("n1", "nora.pdf", cv_a), ("e1", "erik.pdf", cv_b)],
    )
    nora_id = by_name["Nora Lind"]["id"]
    erik_id = by_name["Erik Holm"]["id"]

    await _login(api_client, MANAGER_EMAIL)
    assert (
        await api_client.delete(f"/api/positions/{uuid.uuid4()}/candidates/{nora_id}")
    ).status_code == 404
    assert (
        await api_client.delete(f"/api/positions/{pos_id}/candidates/{nora_id}")
    ).status_code == 204
    remaining = (await api_client.get(f"/api/positions/{pos_id}")).json()
    assert [c["id"] for c in remaining["candidates"]] == [erik_id]
    assert (
        await api_client.get(f"/api/positions/{pos_id}/candidates/{erik_id}/report")
    ).status_code == 200


async def test_pii_free_blob_paths_prefix_deletion_name_truncation_and_post_commit_safety(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    pipeline_env: dict[str, Any],
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    pos_id = pipeline_env["position"].id
    pipeline: CvPipeline = pipeline_env["pipeline"]
    blobs: dict[str, bytes] = pipeline_env["blobs"]

    # 1. Extracted full_name > 255 chars is truncated and never embedded in blob paths (PII)
    long_name = "Alexandrina " + ("von-Habsburg-" * 25)
    assert len(long_name) > 255
    cv_bytes = _make_pdf(
        f"{long_name}\n"
        "Chief Commercial Officer at EuroRail\n"
        "Email: alex@example.test\n"
        "Mobile: +46 70 333 4455\n"
        "Experience: Led commercial transformation across continental Europe for 15 years."
    )
    resp = await api_client.post(
        f"/api/positions/{pos_id}/candidates/upload",
        files=[("files", ("long_name.pdf", cv_bytes, "application/pdf"))],
        data={"client_ids": ["long-1"]},
    )
    assert resp.status_code == 202
    await pipeline.wait_idle()

    detail = (await api_client.get(f"/api/positions/{pos_id}")).json()
    cand_id = detail["candidates"][0]["id"]
    assert len(detail["candidates"][0]["full_name"]) <= 255

    cand_obj = await db_session.get(Candidate, uuid.UUID(cand_id))
    assert cand_obj is not None and cand_obj.report is not None
    assert cand_obj.report.docx_file_path.endswith("/report.docx")
    assert "Alexandrina" not in cand_obj.report.docx_file_path

    # 2. Post-commit refresh error during rebuild must NOT delete the newly committed .docx blob
    orig_refresh = db_session.refresh

    async def _boom_refresh(*args: Any, **kwargs: Any) -> None:
        if len(args) >= 2:
            raise RuntimeError("Simulated post-commit refresh failure")
        await orig_refresh(*args, **kwargs)

    db_session.refresh = _boom_refresh  # type: ignore[method-assign]
    try:
        regen = await api_client.post(f"/api/positions/{pos_id}/candidates/{cand_id}/regenerate")
        assert regen.status_code == 202
        await pipeline.wait_idle()
    finally:
        db_session.refresh = orig_refresh  # type: ignore[method-assign]

    await db_session.refresh(cand_obj.report)
    assert cand_obj.report.status == "ready"
    assert cand_obj.report.docx_file_path in blobs
    assert cand_obj.report.docx_file_path.endswith("/report.docx")

    # 3. Manager candidate delete wipes by candidate prefix (catching any concurrent/extra blobs)
    extra_blob = f"positions/{pos_id}/reports/{cand_id}/concurrent_run/report.docx"
    blobs[extra_blob] = b"concurrent-artifact"
    await _login(api_client, MANAGER_EMAIL)
    del_resp = await api_client.delete(f"/api/positions/{pos_id}/candidates/{cand_id}")
    assert del_resp.status_code == 204
    assert f"positions/{pos_id}/cvs/{cand_id}/" in pipeline_env["deleted_prefixes"]
    assert f"positions/{pos_id}/reports/{cand_id}/" in pipeline_env["deleted_prefixes"]
    assert extra_blob not in blobs


async def test_replace_cv_rejects_non_cv_and_non_english_without_destroying_original_files(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    pipeline_env: dict[str, Any],
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    pos_id = pipeline_env["position"].id
    pipeline: CvPipeline = pipeline_env["pipeline"]
    blobs: dict[str, bytes] = pipeline_env["blobs"]

    good_pdf = _make_pdf(
        "Soren Lind\n"
        "Chief Operating Officer at Baltic Wind\n"
        "Email: soren@example.test\n"
        "Mobile: +46 70 555 6677\n"
        "Experience: Led wind energy operations across Northern Europe for 14 years."
    )
    up = await api_client.post(
        f"/api/positions/{pos_id}/candidates/upload",
        files=[("files", ("soren_cv.pdf", good_pdf, "application/pdf"))],
        data={"client_ids": ["s-1"]},
    )
    assert up.status_code == 202
    await pipeline.wait_idle()

    detail = (await api_client.get(f"/api/positions/{pos_id}")).json()
    cand_id = detail["candidates"][0]["id"]
    cand_obj = await db_session.get(Candidate, uuid.UUID(cand_id))
    assert cand_obj is not None and cand_obj.report is not None
    orig_cv_path = cand_obj.cv_file_path
    orig_docx_path = cand_obj.report.docx_file_path
    orig_docx_bytes = blobs[orig_docx_path]

    # Attempting to replace CV with a cover letter must fail classification and preserve originals
    cover_pdf = _make_pdf(
        "Dear Hiring Committee,\n"
        "I am writing to express my strong interest in this position.\n"
        "Thank you for your time and consideration."
    )
    rep = await api_client.post(
        f"/api/positions/{pos_id}/candidates/{cand_id}/cv",
        files={"file": ("cover_letter.pdf", cover_pdf, "application/pdf")},
    )
    assert rep.status_code == 202
    await pipeline.wait_idle()

    after = (await api_client.get(f"/api/positions/{pos_id}")).json()
    assert after["candidates"][0]["full_name"] == "Soren Lind"
    assert after["candidates"][0]["status"] == "failed"
    assert orig_cv_path in blobs
    assert blobs[orig_docx_path] == orig_docx_bytes


async def test_batch_zip_downloads_blobs_concurrently_with_semaphore_bound(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    pipeline_env: dict[str, Any],
) -> None:
    await _login(api_client, CONSULTANT_EMAIL)
    pos = pipeline_env["position"]
    tpl = pipeline_env["template"]
    clara = pipeline_env["users"][CONSULTANT_EMAIL]
    blobs: dict[str, bytes] = pipeline_env["blobs"]

    total_candidates = 8
    for idx in range(total_candidates):
        cand = Candidate(
            position_id=pos.id,
            full_name=f"Candidate {idx:02d}",
            cv_file_path=f"positions/{pos.id}/cvs/c{idx}.pdf",
        )
        db_session.add(cand)
        await db_session.flush()
        docx_path = f"positions/{pos.id}/reports/{cand.id}/c{idx}.docx"
        blobs[docx_path] = f"PK-doc-{idx}".encode()
        db_session.add(
            Report(
                candidate_id=cand.id,
                template_id=tpl.id,
                generated_by=clara.id,
                status="ready",
                extracted_data={},
                blank_fields=[],
                docx_file_path=docx_path,
            )
        )
    await db_session.commit()

    in_flight = 0
    max_in_flight = 0
    original_download = pipeline_env["blob_ops"].download

    async def _tracked_download(path: str) -> bytes:
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            await asyncio.sleep(0.02)
            return await original_download(path)
        finally:
            in_flight -= 1

    tracked_ops = BlobOps(
        upload=pipeline_env["blob_ops"].upload,
        download=_tracked_download,
        delete=pipeline_env["blob_ops"].delete,
        delete_prefix=pipeline_env["blob_ops"].delete_prefix,
    )
    app.dependency_overrides[get_blob_ops_dependency] = lambda: tracked_ops

    zip_resp = await api_client.get(f"/api/positions/{pos.id}/reports.zip")
    assert zip_resp.status_code == 200
    assert max_in_flight == 5

    with zipfile.ZipFile(BytesIO(zip_resp.content)) as zf:
        assert zf.namelist() == [f"Candidate_{idx:02d}.docx" for idx in range(total_candidates)]
        for idx in range(total_candidates):
            assert zf.read(f"Candidate_{idx:02d}.docx") == f"PK-doc-{idx}".encode()


async def test_subset_zip_export_filters_candidates_scopes_position_and_requires_auth(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    pipeline_env: dict[str, Any],
) -> None:
    pos = pipeline_env["position"]
    tpl = pipeline_env["template"]
    clara = pipeline_env["users"][CONSULTANT_EMAIL]
    blobs: dict[str, bytes] = pipeline_env["blobs"]

    other_pos = Position(
        job_title="Other Role",
        hiring_company="Other Co",
        created_by=clara.id,
    )
    db_session.add(other_pos)
    await db_session.flush()

    c1 = Candidate(
        position_id=pos.id,
        full_name="Ana Pereira",
        cv_file_path=f"positions/{pos.id}/cvs/c1.pdf",
    )
    c2 = Candidate(
        position_id=pos.id,
        full_name="Ana Pereira",
        cv_file_path=f"positions/{pos.id}/cvs/c2.pdf",
    )
    c3 = Candidate(
        position_id=pos.id,
        full_name="Bruno Silva",
        cv_file_path=f"positions/{pos.id}/cvs/c3.pdf",
    )
    c_busy = Candidate(
        position_id=pos.id,
        full_name="Carlos Busy",
        cv_file_path=f"positions/{pos.id}/cvs/cbusy.pdf",
    )
    c_other = Candidate(
        position_id=other_pos.id,
        full_name="Dana Foreign",
        cv_file_path=f"positions/{other_pos.id}/cvs/cother.pdf",
    )
    db_session.add_all([c1, c2, c3, c_busy, c_other])
    await db_session.flush()

    for cand, payload, rep_status in [
        (c1, b"PK-ana-1", "ready"),
        (c2, b"PK-ana-2", "ready"),
        (c3, b"PK-bruno", "ready"),
        (c_busy, b"PK-busy", "extracting"),
        (c_other, b"PK-other", "ready"),
    ]:
        path = f"positions/{cand.position_id}/reports/{cand.id}/report.docx"
        blobs[path] = payload
        db_session.add(
            Report(
                candidate_id=cand.id,
                template_id=tpl.id,
                generated_by=clara.id,
                status=rep_status,
                extracted_data={},
                blank_fields=[],
                docx_file_path=path,
            )
        )
    await db_session.commit()

    # Unauthenticated subset ZIP request is rejected
    unauth = await api_client.get(
        f"/api/positions/{pos.id}/reports.zip",
        params=[("candidate_ids", str(c1.id))],
    )
    assert unauth.status_code == 401

    await _login(api_client, CONSULTANT_EMAIL)

    # Subset of 2 same-named candidates plus a foreign ID and a busy ID:
    # only the 2 ready candidates in this position are included, with deduplicated filenames.
    subset_resp = await api_client.get(
        f"/api/positions/{pos.id}/reports.zip",
        params=[
            ("candidate_ids", str(c1.id)),
            ("candidate_ids", str(c2.id)),
            ("candidate_ids", str(c_busy.id)),
            ("candidate_ids", str(c_other.id)),
        ],
    )
    assert subset_resp.status_code == 200
    with zipfile.ZipFile(BytesIO(subset_resp.content)) as zf:
        assert zf.namelist() == ["Ana_Pereira.docx", "Ana_Pereira_2.docx"]
        assert zf.read("Ana_Pereira.docx") == b"PK-ana-1"
        assert zf.read("Ana_Pereira_2.docx") == b"PK-ana-2"

    # Subset containing only non-matching / foreign / busy IDs returns 404
    empty_subset = await api_client.get(
        f"/api/positions/{pos.id}/reports.zip",
        params=[("candidate_ids", str(c_other.id)), ("candidate_ids", str(c_busy.id))],
    )
    assert empty_subset.status_code == 404


async def test_bulk_regenerate_uses_single_bulk_update_without_post_claim_refreshes(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    pipeline_env: dict[str, Any],
) -> None:
    from sqlalchemy import event as sa_event

    await _login(api_client, CONSULTANT_EMAIL)
    pos_id = pipeline_env["position"].id
    tpl_id = pipeline_env["template"].id
    user_id = pipeline_env["users"][CONSULTANT_EMAIL].id

    ready_ids: list[uuid.UUID] = []
    for idx in range(2):
        cid = uuid.uuid4()
        cv_path = f"positions/{pos_id}/cvs/{cid}/cv.pdf"
        docx_path = f"positions/{pos_id}/reports/{cid}/report.docx"
        pipeline_env["blobs"][cv_path] = _make_pdf(
            f"Candidate Ready {idx}\nEmail: ready{idx}@example.com\nExperience: CFO"
        )
        pipeline_env["blobs"][docx_path] = b"PK\x03\x04old"
        db_session.add(
            Candidate(
                id=cid,
                position_id=pos_id,
                full_name=f"Ready Candidate {idx}",
                cv_file_path=cv_path,
            )
        )
        db_session.add(
            Report(
                candidate_id=cid,
                template_id=tpl_id,
                generated_by=user_id,
                status="ready",
                extracted_data={"full_name": f"Ready Candidate {idx}"},
                blank_fields=[],
                docx_file_path=docx_path,
            )
        )
        ready_ids.append(cid)

    busy_id = uuid.uuid4()
    db_session.add(
        Candidate(
            id=busy_id,
            position_id=pos_id,
            full_name="Busy Candidate",
            cv_file_path=f"positions/{pos_id}/cvs/{busy_id}/cv.pdf",
        )
    )
    db_session.add(
        Report(
            candidate_id=busy_id,
            template_id=tpl_id,
            generated_by=user_id,
            status="extracting",
            extracted_data={"full_name": "Busy Candidate"},
            blank_fields=[],
            docx_file_path=f"positions/{pos_id}/reports/{busy_id}/report.docx",
        )
    )
    await db_session.commit()

    executed_sql: list[str] = []
    engine = db_session._session.bind
    assert engine is not None

    def _capture_sql(
        _conn: Any, _cursor: Any, statement: str, *_args: Any
    ) -> None:
        executed_sql.append(statement)

    enqueued: list[Any] = []
    orig_enqueue = pipeline_env["pipeline"].enqueue
    pipeline_env["pipeline"].enqueue = enqueued.append  # type: ignore[method-assign]
    sa_event.listen(engine, "before_cursor_execute", _capture_sql)
    try:
        res = await api_client.post(f"/api/positions/{pos_id}/regenerate")
    finally:
        sa_event.remove(engine, "before_cursor_execute", _capture_sql)
        pipeline_env["pipeline"].enqueue = orig_enqueue  # type: ignore[method-assign]

    assert res.status_code == 202
    body = res.json()
    assert set(body["queued_ids"]) == {str(cid) for cid in ready_ids}
    assert body["skipped_ids"] == [str(busy_id)]
    assert len(enqueued) == 2

    update_report_stmts = [
        sql for sql in executed_sql if sql.lstrip().upper().startswith("UPDATE REPORTS")
    ]
    assert len(update_report_stmts) == 1
    assert "RETURNING" in update_report_stmts[0].upper()

    refresh_stmts = [
        sql
        for sql in executed_sql
        if "FROM REPORTS" in sql.upper() and "REPORTS.ID =" in sql.upper()
    ]
    assert refresh_stmts == []







