import io
import json
import logging
import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pymupdf
import pytest
from docx import Document
from openai import RateLimitError

from app import observability
from app.adapters.ai import AzureOpenAIClient, MockAIClient
from app.api.candidates import BlobOps, get_blob_ops_dependency
from app.api.health import check_blob_dependency, check_db_dependency
from app.api.positions import delete_blob_prefix_dependency
from app.config import Settings
from app.main import app
from app.models import Candidate, Position, Report, Template
from app.services.cv_extraction import classify_cv, extract_cv_fields
from app.services.cv_pipeline import CvPipeline, NewUploadJob
from app.services.events import PositionEventHub
from app.services.pdf_ingestion import extract_pdf_payload
from app.services.seed import (
    DEFAULT_CONSULTANT_SEED_PASSWORD,
    DEFAULT_MANAGER_SEED_PASSWORD,
)
from app.services.token_bucket import SlidingWindowTokenBucket
from tests.conftest import AsyncSessionAdapter

CONSULTANT_EMAIL = "clara.whitfield@fabrikam.example"
MANAGER_EMAIL = "daniel.okafor@fabrikam.example"


def _base_env(**overrides: str) -> dict[str, str]:
    env = {
        "DATABASE_URL": "postgresql+asyncpg://fabrikam:fabrikam_dev@localhost:5432/fabrikam",
        "AZURE_STORAGE_CONNECTION_STRING": "UseDevelopmentStorage=true",
        "AZURE_STORAGE_ACCOUNT_URL": "",
        "AZURE_STORAGE_CONTAINER": "fabrikam-files",
        "MOCK_AI": "true",
        "SESSION_SECRET": "super-secret-signing-key",
        "COOKIE_SECURE": "false",
    }
    env.update(overrides)
    return env


def test_json_log_formatter_outputs_single_line_json_with_structured_fields() -> None:
    stream = io.StringIO()
    handler = observability.configure_logging(stream=stream, level=logging.INFO)
    try:
        test_logger = logging.getLogger("app.test.json")
        test_logger.info(
            "pdf_ingested",
            extra={
                "fields": {
                    "event": "pdf_ingested",
                    "page_count": 3,
                    "char_count": 1450,
                    "vision_fallback": False,
                }
            },
        )
    finally:
        logging.getLogger().removeHandler(handler)

    lines = [line for line in stream.getvalue().splitlines() if line.strip()]
    assert len(lines) == 1
    payload = json.loads(lines[0])
    assert payload["level"] == "INFO"
    assert payload["logger"] == "app.test.json"
    assert payload["message"] == "pdf_ingested"
    assert payload["event"] == "pdf_ingested"
    assert payload["page_count"] == 3
    assert payload["char_count"] == 1450
    assert payload["vision_fallback"] is False
    assert "timestamp" in payload


def test_configure_telemetry_gates_on_applicationinsights_connection_string(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    instrumented_apps: list[object] = []

    def _fake_configure_azure_monitor(*, connection_string: str, **_kwargs: Any) -> None:
        calls.append(connection_string)

    def _fake_instrument_app(target_app: object) -> None:
        instrumented_apps.append(target_app)

    monkeypatch.setattr(observability, "_telemetry_configured", False)
    monkeypatch.setattr(
        observability,
        "_load_configure_azure_monitor",
        lambda: _fake_configure_azure_monitor,
    )
    monkeypatch.setattr(observability, "_instrument_fastapi_app", _fake_instrument_app)

    settings_unset = Settings(
        _env_file=None,
        **_base_env(APPLICATIONINSIGHTS_CONNECTION_STRING=""),
    )  # type: ignore[arg-type]
    assert observability.configure_telemetry(app, settings_unset) is False
    assert calls == []
    assert instrumented_apps == []

    conn = (
        "InstrumentationKey=00000000-0000-0000-0000-000000000000;"
        "IngestionEndpoint=https://eastus.in.applicationinsights.azure.com/"
    )
    settings_set = Settings(
        _env_file=None,
        **_base_env(APPLICATIONINSIGHTS_CONNECTION_STRING=conn),
    )  # type: ignore[arg-type]
    assert observability.configure_telemetry(app, settings_set) is True
    # Subsequent call is an idempotent no-op
    assert observability.configure_telemetry(app, settings_set) is True
    assert calls == [conn]
    assert instrumented_apps == [app]


async def test_http_request_middleware_logs_json_skips_health_and_omits_secrets(
    api_client: httpx.AsyncClient,
    seeded_users: dict[str, Any],
) -> None:
    async def _ok() -> None:
        return None

    app.dependency_overrides[check_db_dependency] = lambda: _ok
    app.dependency_overrides[check_blob_dependency] = lambda: _ok

    stream = io.StringIO()
    handler = observability.configure_logging(stream=stream, level=logging.INFO)
    try:
        # 1. /api/health must be skipped by HTTP request middleware
        health_resp = await api_client.get("/api/health")
        assert health_resp.status_code == 200

        # 2. Unauthenticated request with bogus cookie -> 401 logged without cookie value
        unauth_resp = await api_client.get(
            "/api/positions",
            headers={"cookie": "fabrikam_session=RAW_SECRET_COOKIE_VALUE_DO_NOT_LOG"},
        )
        assert unauth_resp.status_code == 401

        # 3. Authenticated consultant request -> 200 logged with user_role=consultant
        login_resp = await api_client.post(
            "/api/auth/login",
            json={"email": CONSULTANT_EMAIL, "password": DEFAULT_CONSULTANT_SEED_PASSWORD},
        )
        assert login_resp.status_code == 200

        pos_resp = await api_client.get("/api/positions")
        assert pos_resp.status_code == 200
    finally:
        logging.getLogger().removeHandler(handler)

    raw_output = stream.getvalue()
    assert "RAW_SECRET_COOKIE_VALUE_DO_NOT_LOG" not in raw_output
    assert DEFAULT_CONSULTANT_SEED_PASSWORD not in raw_output
    assert CONSULTANT_EMAIL not in raw_output

    records = [json.loads(line) for line in raw_output.splitlines() if line.strip()]
    http_events = [r for r in records if r.get("event") == "http_request"]
    assert all(r["path"] != "/api/health" for r in http_events)

    unauth_event = next(
        r for r in http_events if r["path"] == "/api/positions" and r["status_code"] == 401
    )
    assert unauth_event["method"] == "GET"
    assert unauth_event["user_role"] == "anonymous"
    assert isinstance(unauth_event["duration_ms"], int) and unauth_event["duration_ms"] >= 0
    assert unauth_event["request_id"]

    authed_event = next(
        r for r in http_events if r["path"] == "/api/positions" and r["status_code"] == 200
    )
    assert authed_event["method"] == "GET"
    assert authed_event["user_role"] == "consultant"
    assert isinstance(authed_event["duration_ms"], int) and authed_event["duration_ms"] >= 0
    assert authed_event["request_id"]


def _make_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    raw = doc.tobytes()
    doc.close()
    return raw


def _make_minimal_template_docx() -> tuple[bytes, dict[str, Any]]:
    doc = Document()
    doc.add_paragraph("Candidate Name: [Name]")
    doc.add_paragraph("Summary: [Summary]")
    buf = io.BytesIO()
    doc.save(buf)
    schema = {
        "fields": [
            {
                "key": "candidate_name",
                "label": "Candidate Name",
                "field_type": "text",
                "anchor": {
                    "kind": "paragraph",
                    "paragraph_index": 0,
                    "placeholder": "[Name]",
                },
            },
            {
                "key": "summary",
                "label": "Summary",
                "field_type": "text",
                "anchor": {
                    "kind": "paragraph",
                    "paragraph_index": 1,
                    "placeholder": "[Summary]",
                },
            },
        ]
    }
    return buf.getvalue(), schema


async def test_domain_checkpoints_pdf_ai_pacer_classification_and_docx_render_omit_pii(
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, Any],
) -> None:
    clara = seeded_users[CONSULTANT_EMAIL]
    daniel = seeded_users[MANAGER_EMAIL]
    tpl_bytes, tpl_schema = _make_minimal_template_docx()
    tpl = Template(
        version_number=1,
        file_name="exec-v1.docx",
        status="active",
        docx_file_path="templates/exec-v1.docx",
        schema=tpl_schema,
        uploaded_by=daniel.id,
    )
    pos = Position(
        job_title="VP Engineering",
        hiring_company="Nordic Labs",
        created_by=clara.id,
    )
    db_session.add_all([tpl, pos])
    await db_session.commit()

    pii_name = "SECRET_CANDIDATE_NAME_XYZ"
    pii_email = "secret.pii@example.com"
    pii_phone = "+44-7700-900123"
    pii_body = "UNIQUE_CV_BODY_TOKEN_999"
    cv_pdf = _make_pdf_bytes(
        f"{pii_name}\n"
        f"Email: {pii_email} | Phone: {pii_phone}\n"
        f"Curriculum Vitae — Work Experience & Education\n"
        f"2020-2026 VP Engineering at Acme Corp. {pii_body}.\n"
        f"Led distributed systems architecture and engineering hiring across Europe."
    )

    blobs: dict[str, bytes] = {tpl.docx_file_path: tpl_bytes}

    async def _upload(path: str, data: bytes, _ct: str) -> None:
        blobs[path] = data

    async def _download(path: str) -> bytes:
        return blobs[path]

    async def _delete(path: str) -> None:
        blobs.pop(path, None)

    class _SessionFactory:
        def __call__(self) -> "_SessionFactory":
            return self

        async def __aenter__(self) -> AsyncSessionAdapter:
            return db_session

        async def __aexit__(self, *_args: object) -> None:
            return None

    stream = io.StringIO()
    handler = observability.configure_logging(stream=stream, level=logging.INFO)
    try:
        # 1. Pipeline run covering Checkpoints 1, 2, 3, and 4
        pipeline = CvPipeline(
            session_factory=_SessionFactory(),  # type: ignore[arg-type]
            ai_client=MockAIClient(),
            blob_ops=BlobOps(upload=_upload, download=_download, delete=_delete),
            event_hub=PositionEventHub(),
            token_bucket=SlidingWindowTokenBucket(tpm_limit=10000),
        )
        await pipeline.start()
        try:
            pipeline.enqueue(
                NewUploadJob(
                    job_id="job-obs-1",
                    position_id=pos.id,
                    template_id=tpl.id,
                    uploader_user_id=clara.id,
                    uploader_email=clara.email,
                    client_id="cid-obs-1",
                    file_name=f"{pii_name}_CV.pdf",
                    pdf_bytes=cv_pdf,
                    skip_validation=False,
                )
            )
            await pipeline.wait_idle()
        finally:
            await pipeline.stop()

        # 2. Verify Checkpoint 2 429 retry metadata directly on AzureOpenAIClient
        settings = Settings(
            _env_file=None,
            **_base_env(
                MOCK_AI="false",
                AZURE_OPENAI_ENDPOINT="https://example.openai.azure.com/openai/v1/",
                AZURE_OPENAI_API_KEY="SUPER_SECRET_AZURE_KEY_999",
            ),
        )  # type: ignore[arg-type]
        slept: list[float] = []

        async def _fake_sleep(seconds: float) -> None:
            slept.append(seconds)

        azure_client = AzureOpenAIClient(settings, max_attempts=3, sleep=_fake_sleep)
        req = httpx.Request("POST", "https://example.openai.azure.com/openai/v1/responses")
        rl_resp = httpx.Response(429, headers={"retry-after": "1.0"}, request=req)
        rl_err = RateLimitError("rate limited", response=rl_resp, body=None)
        azure_client._client.responses.create = AsyncMock(  # type: ignore[method-assign]
            side_effect=[
                rl_err,
                SimpleNamespace(
                    output_text='{"is_cv": true, "is_english": true, "reason": "ok"}',
                    usage=SimpleNamespace(total_tokens=321),
                ),
            ]
        )
        payload = extract_pdf_payload(cv_pdf, f"{pii_name}_CV.pdf", job_id="job-obs-2")
        await classify_cv(payload, ai_client=azure_client, token_bucket=None)
        await extract_cv_fields(
            payload, template_schema=tpl_schema, ai_client=MockAIClient(), token_bucket=None
        )
    finally:
        logging.getLogger().removeHandler(handler)

    raw_output = stream.getvalue()
    for secret_or_pii in (
        pii_name,
        pii_email,
        pii_phone,
        pii_body,
        "SUPER_SECRET_AZURE_KEY_999",
    ):
        assert secret_or_pii not in raw_output

    records = [json.loads(line) for line in raw_output.splitlines() if line.strip()]

    pdf_event = next(r for r in records if r.get("event") == "pdf_ingested")
    assert pdf_event["page_count"] == 1
    assert pdf_event["char_count"] >= 100
    assert pdf_event["vision_fallback"] is False

    ai_events = [r for r in records if r.get("event") == "ai_call_completed"]
    assert any(
        r["call_type"] == "classify_cv"
        and r["tokens_used"] == 321
        and r["pacer_wait_ms"] >= 0
        and r["retry_429_attempt"] == 1
        for r in ai_events
    )
    assert any(r["call_type"] == "extract_cv" and r["pacer_wait_ms"] >= 0 for r in ai_events)

    retry_event = next(r for r in records if r.get("event") == "ai_rate_limit_retry")
    assert retry_event["retry_429_attempt"] == 1

    cls_event = next(r for r in records if r.get("event") == "classification_gate")
    assert cls_event["is_cv"] is True
    assert cls_event["is_english"] is True

    render_event = next(r for r in records if r.get("event") == "docx_rendered")
    assert render_event["template_version_id"] == str(tpl.id)
    assert isinstance(render_event["blank_field_count"], int)
    assert isinstance(render_event["render_ms"], int) and render_event["render_ms"] >= 0


async def test_domain_checkpoint_auth_and_delete_audits_emit_metadata_and_omit_pii(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, Any],
) -> None:
    clara = seeded_users[CONSULTANT_EMAIL]
    daniel = seeded_users[MANAGER_EMAIL]
    tpl = Template(
        version_number=1,
        file_name="exec-v1.docx",
        status="active",
        docx_file_path="templates/exec-v1.docx",
        schema={"fields": []},
        uploaded_by=daniel.id,
    )
    pos = Position(job_title="CTO", hiring_company="Acme", created_by=clara.id)
    db_session.add_all([tpl, pos])
    await db_session.flush()

    cand_one_id = uuid.uuid4()
    cand_two_id = uuid.uuid4()
    cand_one = Candidate(
        id=cand_one_id,
        position_id=pos.id,
        full_name="PRIVATE_CANDIDATE_ALPHA",
        cv_file_path=f"positions/{pos.id}/cvs/{cand_one_id}/cv.pdf",
    )
    cand_two = Candidate(
        id=cand_two_id,
        position_id=pos.id,
        full_name="PRIVATE_CANDIDATE_BETA",
        cv_file_path=f"positions/{pos.id}/cvs/{cand_two_id}/cv.pdf",
    )
    db_session.add_all([cand_one, cand_two])
    await db_session.flush()

    db_session.add_all(
        [
            Report(
                candidate_id=cand_one.id,
                template_id=tpl.id,
                generated_by=clara.id,
                status="ready",
                extracted_data={},
                blank_fields=[],
                docx_file_path=f"positions/{pos.id}/reports/{cand_one.id}/r1.docx",
            ),
            Report(
                candidate_id=cand_two.id,
                template_id=tpl.id,
                generated_by=clara.id,
                status="ready",
                extracted_data={},
                blank_fields=[],
                docx_file_path=f"positions/{pos.id}/reports/{cand_two.id}/r2.docx",
            ),
        ]
    )
    await db_session.commit()

    blobs: dict[str, bytes] = {
        f"positions/{pos.id}/cvs/{cand_one.id}/cv.pdf": b"pdf1",
        f"positions/{pos.id}/reports/{cand_one.id}/r1.docx": b"doc1",
        f"positions/{pos.id}/cvs/{cand_two.id}/cv.pdf": b"pdf2",
        f"positions/{pos.id}/reports/{cand_two.id}/r2.docx": b"doc2",
    }

    async def _delete_prefix(prefix: str) -> int:
        keys = [k for k in list(blobs) if k.startswith(prefix)]
        for k in keys:
            blobs.pop(k, None)
        return len(keys)

    async def _delete(path: str) -> None:
        blobs.pop(path, None)

    app.dependency_overrides[delete_blob_prefix_dependency] = lambda: _delete_prefix
    app.dependency_overrides[get_blob_ops_dependency] = lambda: BlobOps(
        upload=AsyncMock(),
        download=AsyncMock(),
        delete=_delete,
        delete_prefix=_delete_prefix,
    )

    stream = io.StringIO()
    handler = observability.configure_logging(stream=stream, level=logging.INFO)
    try:
        # 1. Invalid login -> 401 audit
        bad_login = await api_client.post(
            "/api/auth/login",
            json={"email": "attacker@evil.example", "password": "wrong-secret-password"},
        )
        assert bad_login.status_code == 401

        # 2. Consultant attempting Manager-only delete -> 403 audit
        await api_client.post(
            "/api/auth/login",
            json={"email": CONSULTANT_EMAIL, "password": DEFAULT_CONSULTANT_SEED_PASSWORD},
        )
        forbidden = await api_client.delete(f"/api/positions/{pos.id}")
        assert forbidden.status_code == 403

        # 3. Manager cascading candidate delete + position delete audits
        await api_client.post(
            "/api/auth/login",
            json={"email": MANAGER_EMAIL, "password": DEFAULT_MANAGER_SEED_PASSWORD},
        )
        del_cand = await api_client.delete(f"/api/positions/{pos.id}/candidates/{cand_one.id}")
        assert del_cand.status_code == 204
        del_pos = await api_client.delete(f"/api/positions/{pos.id}")
        assert del_pos.status_code == 204
    finally:
        logging.getLogger().removeHandler(handler)

    raw_output = stream.getvalue()
    for pii in (
        "PRIVATE_CANDIDATE_ALPHA",
        "PRIVATE_CANDIDATE_BETA",
        "attacker@evil.example",
        "wrong-secret-password",
    ):
        assert pii not in raw_output

    records = [json.loads(line) for line in raw_output.splitlines() if line.strip()]

    auth_events = [r for r in records if r.get("event") == "auth_denied"]
    assert any(r["status_code"] == 401 and r["path"] == "/api/auth/login" for r in auth_events)
    assert any(
        r["status_code"] == 403
        and r["user_role"] == "consultant"
        and r["path"] == f"/api/positions/{pos.id}"
        for r in auth_events
    )

    cand_del = next(r for r in records if r.get("event") == "candidate_deleted")
    assert cand_del["deleted_candidates"] == 1
    assert cand_del["deleted_reports"] == 1
    assert cand_del["deleted_blobs"] == 2

    pos_del = next(r for r in records if r.get("event") == "position_deleted")
    assert pos_del["deleted_candidates"] == 1
    assert pos_del["deleted_reports"] == 1
    assert pos_del["deleted_blobs"] == 2


async def test_default_delete_prefix_dependencies_return_deleted_blob_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api import candidates as candidates_api
    from app.api import positions as positions_api

    async def _fake_delete_prefix(_settings: Settings, _prefix: str) -> int:
        return 4

    monkeypatch.setattr(candidates_api, "delete_blobs_by_prefix", _fake_delete_prefix)
    monkeypatch.setattr(positions_api, "delete_blobs_by_prefix", _fake_delete_prefix)

    settings = Settings(_env_file=None, **_base_env())  # type: ignore[arg-type]
    pos_deleter = positions_api.delete_blob_prefix_dependency(settings)
    cand_ops = candidates_api._make_default_blob_ops(settings)
    assert cand_ops.delete_prefix is not None

    assert await pos_deleter("positions/1/") == 4
    assert await cand_ops.delete_prefix("positions/1/cvs/2/") == 4
