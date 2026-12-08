import json
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pymupdf
import pytest

import app.main as main_module
from app.api.candidates import (
    BlobOps,
    get_blob_ops_dependency,
    get_cv_pipeline_dependency,
    get_event_hub_dependency,
    get_sse_heartbeat_seconds,
    get_sse_max_frames,
)
from app.api.deps import get_session_max_age_seconds
from app.api.positions import delete_blob_prefix_dependency
from app.models import Candidate, Position, Report, Template, User
from app.services.cv_pipeline import BUSY_REPORT_STATUSES, recover_stuck_reports
from app.services.events import PositionEventHub, stream_position_sse
from app.services.seed import (
    DEFAULT_CONSULTANT_SEED_PASSWORD,
    DEFAULT_MANAGER_SEED_PASSWORD,
)
from tests.conftest import AsyncSessionAdapter

MANAGER_EMAIL = "daniel.okafor@fabrikam.example"
CONSULTANT_EMAIL = "clara.whitfield@fabrikam.example"
SECOND_CONSULTANT_EMAIL = "priya.shah@fabrikam.example"


def _session_factory_for(db_session: AsyncSessionAdapter) -> Any:
    @asynccontextmanager
    async def _ctx() -> AsyncIterator[AsyncSessionAdapter]:
        yield db_session

    return _ctx


async def test_recover_stuck_reports_resets_only_busy_rows_preserves_docx_and_logs_no_pii(
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
    caplog: pytest.LogCaptureFixture,
) -> None:
    manager = seeded_users[MANAGER_EMAIL]
    position = Position(
        created_by=manager.id,
        job_title="Chief Financial Officer",
        hiring_company="Contoso Energy",
    )
    template = Template(
        uploaded_by=manager.id,
        version_number=1,
        status="active",
        file_name="template_v1.docx",
        docx_file_path="templates/v1/template.docx",
        schema={"fields": [], "cover_metadata": [], "instructions": []},
    )
    db_session.add_all([position, template])
    await db_session.flush()

    statuses = ["queued", "validating", "extracting", "generating", "ready", "failed"]
    reports_by_status: dict[str, Report] = {}
    for idx, status_name in enumerate(statuses):
        candidate = Candidate(
            position_id=position.id,
            full_name=f"Secret Candidate {idx}",
            cv_file_path=f"positions/{position.id}/cvs/{uuid.uuid4()}/cv.pdf",
        )
        db_session.add(candidate)
        await db_session.flush()
        report = Report(
            candidate_id=candidate.id,
            template_id=template.id,
            generated_by=manager.id,
            status=status_name,
            extracted_data={},
            blank_fields=[],
            docx_file_path=f"positions/{position.id}/reports/{candidate.id}/report.docx",
        )
        db_session.add(report)
        reports_by_status[status_name] = report
    await db_session.commit()

    with caplog.at_level(logging.WARNING, logger="app.services.cv_pipeline"):
        recovered = await recover_stuck_reports(_session_factory_for(db_session))

    assert recovered == len(BUSY_REPORT_STATUSES)
    db_session.expire_all()

    for status_name in BUSY_REPORT_STATUSES:
        refreshed = await db_session.get(Report, reports_by_status[status_name].id)
        assert refreshed is not None
        assert refreshed.status == "failed"
        assert refreshed.docx_file_path == reports_by_status[status_name].docx_file_path

    ready_report = await db_session.get(Report, reports_by_status["ready"].id)
    failed_report = await db_session.get(Report, reports_by_status["failed"].id)
    assert ready_report is not None and ready_report.status == "ready"
    assert failed_report is not None and failed_report.status == "failed"

    log_text = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "recovered_stuck_reports count=4" in log_text
    assert "Secret Candidate" not in log_text


async def test_lifespan_recovers_stuck_reports_before_starting_pipeline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order: list[str] = []

    async def _fake_recover(_factory: Any) -> int:
        order.append("recover")
        return 0

    async def _fake_start() -> None:
        order.append("start")

    async def _fake_stop() -> None:
        order.append("stop")

    async def _fake_dispose() -> None:
        order.append("dispose")

    monkeypatch.setattr(main_module, "get_session_factory", lambda: object())
    monkeypatch.setattr(main_module, "recover_stuck_reports", _fake_recover)
    monkeypatch.setattr(main_module, "start_default_pipeline", _fake_start)
    monkeypatch.setattr(main_module, "stop_default_pipeline", _fake_stop)
    monkeypatch.setattr(main_module, "dispose_engine", _fake_dispose)

    async with main_module.lifespan(main_module.app):
        assert order == ["recover", "start"]

    assert order == ["recover", "start", "stop", "dispose"]


async def test_event_hub_replays_latest_job_state_scoped_with_ttl_and_capacity() -> None:
    now = 100.0
    hub = PositionEventHub(
        replay_ttl_seconds=30.0,
        max_replay_per_user=2,
        clock=lambda: now,
    )
    pos_a = uuid.uuid4()
    pos_b = uuid.uuid4()
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()

    # Intermediate state overwritten by terminal state for cid-1
    hub.publish_job_event(
        position_id=pos_a,
        uploader_user_id=user_a,
        client_id="cid-1",
        job={"kind": "extracting"},
    )
    hub.publish_job_event(
        position_id=pos_a,
        uploader_user_id=user_a,
        client_id="cid-1",
        job={"kind": "ready", "candidate_id": "cand-1"},
        candidate_name="Henrik Dahl",
    )
    hub.publish_job_event(
        position_id=pos_a,
        uploader_user_id=user_a,
        client_id="cid-2",
        job={"kind": "flagged", "reason": "not_cv"},
    )
    # Third distinct client_id evicts oldest (cid-1) because max_replay_per_user=2
    hub.publish_job_event(
        position_id=pos_a,
        uploader_user_id=user_a,
        client_id="cid-3",
        job={"kind": "failed", "message": "Unreadable scan"},
    )

    async with hub.subscribe(pos_a, user_a) as queue:
        replayed = [queue.get_nowait() for _ in range(queue.qsize())]
    assert [ev["client_id"] for ev in replayed] == ["cid-2", "cid-3"]
    assert replayed[0]["job"] == {"kind": "flagged", "reason": "not_cv"}
    assert replayed[1]["job"] == {"kind": "failed", "message": "Unreadable scan"}

    # Different user or different position gets no leaked replay events
    async with hub.subscribe(pos_a, user_b) as other_user_queue:
        assert other_user_queue.empty()
    async with hub.subscribe(pos_b, user_a) as other_pos_queue:
        assert other_pos_queue.empty()

    # Past TTL, terminal replay entries expire while in-progress entries remain buffered longer
    hub.publish_job_event(
        position_id=pos_a,
        uploader_user_id=user_a,
        client_id="cid-queued",
        job={"kind": "queued"},
    )
    now = 131.0
    async with hub.subscribe(pos_a, user_a) as active_queue:
        surviving = [active_queue.get_nowait() for _ in range(active_queue.qsize())]
    assert [(ev["client_id"], ev["job"]["kind"]) for ev in surviving] == [
        ("cid-queued", "queued")
    ]

    # Once past in_progress_ttl_seconds as well, queued entries expire too
    now = 1_100.0
    async with hub.subscribe(pos_a, user_a) as expired_queue:
        assert expired_queue.empty()


async def test_sse_endpoint_replays_completed_job_before_sync_and_scopes_to_uploader(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
) -> None:
    consultant = seeded_users[CONSULTANT_EMAIL]
    position = Position(
        created_by=consultant.id,
        job_title="VP Engineering",
        hiring_company="Fabrikam Labs",
    )
    db_session.add(position)
    await db_session.commit()

    hub = PositionEventHub()
    hub.publish_job_event(
        position_id=position.id,
        uploader_user_id=consultant.id,
        client_id="cid-fast",
        job={"kind": "ready", "candidate_id": "cand-99"},
        candidate_name="Maya Soren",
    )

    main_module.app.dependency_overrides[get_event_hub_dependency] = lambda: hub
    main_module.app.dependency_overrides[get_sse_heartbeat_seconds] = lambda: 0.01
    main_module.app.dependency_overrides[get_sse_max_frames] = lambda: 2

    login = await api_client.post(
        "/api/auth/login",
        json={"email": CONSULTANT_EMAIL, "password": DEFAULT_CONSULTANT_SEED_PASSWORD},
    )
    assert login.status_code == 200

    frames: list[dict[str, Any]] = []
    async with api_client.stream("GET", f"/api/positions/{position.id}/events") as response:
        assert response.status_code == 200
        async for line in response.aiter_lines():
            if line.startswith("data: "):
                frames.append(json.loads(line[len("data: ") :]))

    assert frames == [
        {
            "type": "job",
            "client_id": "cid-fast",
            "candidate_name": "Maya Soren",
            "job": {"kind": "ready", "candidate_id": "cand-99"},
        },
        {"type": "sync"},
    ]

    # Second consultant on the same position receives sync without the uploader's job replay
    login_other = await api_client.post(
        "/api/auth/login",
        json={"email": SECOND_CONSULTANT_EMAIL, "password": DEFAULT_CONSULTANT_SEED_PASSWORD},
    )
    assert login_other.status_code == 200

    other_frames: list[dict[str, Any]] = []
    async with api_client.stream("GET", f"/api/positions/{position.id}/events") as response:
        assert response.status_code == 200
        async for line in response.aiter_lines():
            if line.startswith("data: "):
                other_frames.append(json.loads(line[len("data: ") :]))

    assert other_frames == [{"type": "sync"}]


async def test_sse_stream_closes_cleanly_when_session_expires_during_heartbeats(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
) -> None:
    hub = PositionEventHub()
    pos_id = uuid.uuid4()
    user_id = uuid.uuid4()

    checks = iter([True, False])
    unit_chunks = [
        chunk
        async for chunk in stream_position_sse(
            hub=hub,
            position_id=pos_id,
            user_id=user_id,
            heartbeat_seconds=0.005,
            max_frames=10,
            is_session_valid=lambda: next(checks, False),
        )
    ]
    assert unit_chunks == [": connected\n\n", 'data: {"type": "sync"}\n\n', ": ping\n\n"]

    # Endpoint integration: max_age override makes session invalid on first heartbeat
    consultant = seeded_users[CONSULTANT_EMAIL]
    position = Position(
        created_by=consultant.id,
        job_title="Head of Product",
        hiring_company="Northwind",
    )
    db_session.add(position)
    await db_session.commit()

    main_module.app.dependency_overrides[get_event_hub_dependency] = lambda: hub
    main_module.app.dependency_overrides[get_sse_heartbeat_seconds] = lambda: 0.01
    main_module.app.dependency_overrides[get_sse_max_frames] = lambda: 5
    main_module.app.dependency_overrides[get_session_max_age_seconds] = lambda: -1

    login = await api_client.post(
        "/api/auth/login",
        json={"email": CONSULTANT_EMAIL, "password": DEFAULT_CONSULTANT_SEED_PASSWORD},
    )
    assert login.status_code == 200

    lines: list[str] = []
    async with api_client.stream("GET", f"/api/positions/{position.id}/events") as response:
        assert response.status_code == 200
        async for line in response.aiter_lines():
            if line:
                lines.append(line)

    assert ": connected" in lines
    assert ": ping" not in lines


async def test_manager_delete_position_retries_transient_blob_cleanup_failure(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
) -> None:
    manager = seeded_users[MANAGER_EMAIL]
    position = Position(
        created_by=manager.id,
        job_title="Chief Legal Officer",
        hiring_company="Contoso",
    )
    db_session.add(position)
    await db_session.commit()

    calls: list[str] = []

    async def _flaky_delete_prefix(prefix: str) -> None:
        calls.append(prefix)
        if len(calls) < 3:
            raise RuntimeError("Transient Azure Blob 503")

    main_module.app.dependency_overrides[delete_blob_prefix_dependency] = (
        lambda: _flaky_delete_prefix
    )

    login = await api_client.post(
        "/api/auth/login",
        json={"email": MANAGER_EMAIL, "password": DEFAULT_MANAGER_SEED_PASSWORD},
    )
    assert login.status_code == 200

    response = await api_client.delete(f"/api/positions/{position.id}")
    assert response.status_code == 204
    assert calls == [f"positions/{position.id}/"] * 3


async def test_manager_delete_candidate_retries_transient_blob_failure_and_survives_outage(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
    caplog: pytest.LogCaptureFixture,
) -> None:
    manager = seeded_users[MANAGER_EMAIL]
    position = Position(
        created_by=manager.id,
        job_title="Chief Revenue Officer",
        hiring_company="Tailspin",
    )
    template = Template(
        uploaded_by=manager.id,
        version_number=1,
        status="active",
        file_name="template_v1.docx",
        docx_file_path="templates/v1/template.docx",
        schema={"fields": [], "cover_metadata": [], "instructions": []},
    )
    db_session.add_all([position, template])
    await db_session.flush()

    candidate = Candidate(
        position_id=position.id,
        full_name="Private Candidate Name",
        cv_file_path=f"positions/{position.id}/cvs/placeholder/cv.pdf",
    )
    db_session.add(candidate)
    await db_session.flush()
    candidate.cv_file_path = f"positions/{position.id}/cvs/{candidate.id}/cv.pdf"
    report = Report(
        candidate_id=candidate.id,
        template_id=template.id,
        generated_by=manager.id,
        status="ready",
        extracted_data={},
        blank_fields=[],
        docx_file_path=f"positions/{position.id}/reports/{candidate.id}/report.docx",
    )
    db_session.add(report)
    await db_session.commit()

    prefix_attempts: dict[str, int] = {}

    async def _noop_upload(_path: str, _data: bytes, _ct: str | None = None) -> None:
        return None

    async def _noop_download(_path: str) -> bytes:
        return b""

    async def _noop_delete(_path: str) -> None:
        return None

    async def _flaky_delete_prefix(prefix: str) -> None:
        prefix_attempts[prefix] = prefix_attempts.get(prefix, 0) + 1
        # CV prefix recovers on attempt 2; report prefix stays down for all 3 attempts
        if "/cvs/" in prefix and prefix_attempts[prefix] == 1:
            raise RuntimeError("Transient CV storage blip")
        if "/reports/" in prefix:
            raise RuntimeError("Persistent report storage outage")

    main_module.app.dependency_overrides[get_blob_ops_dependency] = lambda: BlobOps(
        upload=_noop_upload,
        download=_noop_download,
        delete=_noop_delete,
        delete_prefix=_flaky_delete_prefix,
    )

    login = await api_client.post(
        "/api/auth/login",
        json={"email": MANAGER_EMAIL, "password": DEFAULT_MANAGER_SEED_PASSWORD},
    )
    assert login.status_code == 200

    with caplog.at_level(logging.ERROR, logger="app.api.candidates"):
        response = await api_client.delete(
            f"/api/positions/{position.id}/candidates/{candidate.id}"
        )

    assert response.status_code == 204
    assert prefix_attempts[f"positions/{position.id}/cvs/{candidate.id}/"] == 2
    assert prefix_attempts[f"positions/{position.id}/reports/{candidate.id}/"] == 3
    log_text = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "candidate_blob_prefix_cleanup_failed" in log_text
    assert "Private Candidate Name" not in log_text


async def test_upload_buffers_queued_state_immediately_and_overwrites_stale_retry_replay(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
) -> None:
    consultant = seeded_users[CONSULTANT_EMAIL]
    position = Position(
        created_by=consultant.id,
        job_title="Director of Engineering",
        hiring_company="Fabrikam",
    )
    template = Template(
        uploaded_by=consultant.id,
        version_number=1,
        status="active",
        file_name="template_v1.docx",
        docx_file_path="templates/v1/template.docx",
        schema={"fields": [], "cover_metadata": [], "instructions": []},
    )
    db_session.add_all([position, template])
    await db_session.commit()

    hub = PositionEventHub()
    # Seed a stale flagged outcome for cid-retry from an earlier attempt
    hub.publish_job_event(
        position_id=position.id,
        uploader_user_id=consultant.id,
        client_id="cid-retry",
        job={"kind": "flagged", "reason": "not_cv"},
    )

    enqueued: list[Any] = []

    class _StubPipeline:
        def enqueue(self, job: Any) -> None:
            enqueued.append(job)

    main_module.app.dependency_overrides[get_event_hub_dependency] = lambda: hub
    main_module.app.dependency_overrides[get_cv_pipeline_dependency] = _StubPipeline
    main_module.app.dependency_overrides[get_sse_heartbeat_seconds] = lambda: 0.01
    main_module.app.dependency_overrides[get_sse_max_frames] = lambda: 2

    login = await api_client.post(
        "/api/auth/login",
        json={"email": CONSULTANT_EMAIL, "password": DEFAULT_CONSULTANT_SEED_PASSWORD},
    )
    assert login.status_code == 200

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Henrik Dahl CV")
    pdf_bytes = doc.tobytes()
    doc.close()

    resp = await api_client.post(
        f"/api/positions/{position.id}/candidates/upload",
        data={"client_ids": ["cid-retry", "cid-new"], "skip_validation": "true"},
        files=[
            ("files", ("retry.pdf", pdf_bytes, "application/pdf")),
            ("files", ("new.pdf", pdf_bytes, "application/pdf")),
        ],
    )
    assert resp.status_code == 202
    assert len(enqueued) == 2

    # Even before any worker dequeues the jobs, SSE reconnect replays queued for both IDs
    frames: list[dict[str, Any]] = []
    async with api_client.stream("GET", f"/api/positions/{position.id}/events") as response:
        assert response.status_code == 200
        async for line in response.aiter_lines():
            if line.startswith("data: "):
                frames.append(json.loads(line[len("data: ") :]))

    assert frames == [
        {"type": "job", "client_id": "cid-retry", "job": {"kind": "queued"}},
        {"type": "job", "client_id": "cid-new", "job": {"kind": "queued"}},
        {"type": "sync"},
    ]


async def test_rebuild_aborts_before_extraction_when_candidate_deleted_mid_flight(
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
) -> None:
    from app.adapters.ai import MockAIClient
    from app.services.cv_pipeline import CvPipeline, RegenerateJob
    from app.services.token_bucket import SlidingWindowTokenBucket

    consultant = seeded_users[CONSULTANT_EMAIL]
    position = Position(
        created_by=consultant.id,
        job_title="Chief Operating Officer",
        hiring_company="Fabrikam",
    )
    template = Template(
        uploaded_by=consultant.id,
        version_number=1,
        status="active",
        file_name="template_v1.docx",
        docx_file_path="templates/v1/template.docx",
        schema={"fields": [], "cover_metadata": [], "instructions": []},
    )
    db_session.add_all([position, template])
    await db_session.flush()

    candidate = Candidate(
        position_id=position.id,
        full_name="Deleted Midflight",
        cv_file_path=f"positions/{position.id}/cvs/c1.pdf",
    )
    db_session.add(candidate)
    await db_session.flush()
    report = Report(
        candidate_id=candidate.id,
        template_id=template.id,
        generated_by=consultant.id,
        status="queued",
        extracted_data={},
        blank_fields=[],
        docx_file_path=f"positions/{position.id}/reports/c1.docx",
    )
    db_session.add(report)
    await db_session.commit()

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Deleted Midflight CV\nEmail: test@example.com")
    pdf_bytes = doc.tobytes()
    doc.close()

    ai_calls = 0

    class _CountingAI(MockAIClient):
        async def generate_structured(self, *args: Any, **kwargs: Any) -> Any:
            nonlocal ai_calls
            ai_calls += 1
            return await super().generate_structured(*args, **kwargs)

    class _SessionCtx:
        async def __aenter__(self) -> AsyncSessionAdapter:
            return db_session

        async def __aexit__(self, *_args: Any) -> None:
            return None

    async def _download(path: str) -> bytes:
        if path == candidate.cv_file_path:
            # Simulate Manager deleting the candidate right after the worker starts downloading.
            row = await db_session.get(Candidate, candidate.id)
            if row is not None:
                await db_session.delete(row)
                await db_session.commit()
            return pdf_bytes
        return b"PK\x03\x04template"

    async def _noop(*_args: Any, **_kwargs: Any) -> None:
        return None

    hub = PositionEventHub()
    pipeline = CvPipeline(
        session_factory=lambda: _SessionCtx(),
        ai_client=_CountingAI(),
        blob_ops=BlobOps(
            upload=_noop,
            download=_download,
            delete=_noop,
            delete_prefix=_noop,
        ),
        token_bucket=SlidingWindowTokenBucket(tpm_limit=10_000),
        event_hub=hub,
        worker_count=1,
    )
    await pipeline.start()
    try:
        async with hub.subscribe(position.id, consultant.id) as queue:
            pipeline.enqueue(
                RegenerateJob(
                    job_id="job-abort-1",
                    position_id=position.id,
                    candidate_id=candidate.id,
                    template_id=template.id,
                    requested_by_user_id=consultant.id,
                    requested_by_email=consultant.email,
                )
            )
            await pipeline.wait_idle()
            events = [queue.get_nowait() for _ in range(queue.qsize())]
    finally:
        await pipeline.stop()

    assert ai_calls == 0
    assert events == []


async def test_pipeline_queue_enforces_maxsize_and_returns_503_when_full(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
) -> None:
    from app.adapters.ai import MockAIClient
    from app.services.cv_pipeline import DEFAULT_MAX_QUEUE_SIZE, CvPipeline, RegenerateJob
    from app.services.token_bucket import SlidingWindowTokenBucket

    consultant = seeded_users[CONSULTANT_EMAIL]
    position = Position(
        created_by=consultant.id,
        job_title="VP Product",
        hiring_company="Fabrikam",
    )
    template = Template(
        uploaded_by=consultant.id,
        version_number=1,
        status="active",
        file_name="template_v1.docx",
        docx_file_path="templates/v1/template.docx",
        schema={"fields": [], "cover_metadata": [], "instructions": []},
    )
    db_session.add_all([position, template])
    await db_session.flush()
    candidate = Candidate(
        position_id=position.id,
        full_name="Queue Full Candidate",
        cv_file_path=f"positions/{position.id}/cvs/c1.pdf",
    )
    db_session.add(candidate)
    await db_session.flush()
    report = Report(
        candidate_id=candidate.id,
        template_id=template.id,
        generated_by=consultant.id,
        status="ready",
        extracted_data={},
        blank_fields=[],
        docx_file_path=f"positions/{position.id}/reports/c1.docx",
    )
    db_session.add(report)
    await db_session.commit()

    async def _noop(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def _noop_dl(_path: str) -> bytes:
        return b""

    hub = PositionEventHub()
    default_pipeline = CvPipeline(
        session_factory=lambda: None,
        ai_client=MockAIClient(),
        blob_ops=BlobOps(upload=_noop, download=_noop_dl, delete=_noop, delete_prefix=_noop),
        token_bucket=SlidingWindowTokenBucket(tpm_limit=10_000),
        event_hub=hub,
    )
    assert default_pipeline.max_queue_size == DEFAULT_MAX_QUEUE_SIZE
    assert default_pipeline.max_queue_size > 0

    bounded_pipeline = CvPipeline(
        session_factory=lambda: None,
        ai_client=MockAIClient(),
        blob_ops=BlobOps(upload=_noop, download=_noop_dl, delete=_noop, delete_prefix=_noop),
        token_bucket=SlidingWindowTokenBucket(tpm_limit=10_000),
        event_hub=hub,
        max_queue_size=1,
    )
    # Mark started without spawning workers so the 1-slot queue stays full deterministically.
    bounded_pipeline._started = True
    bounded_pipeline.enqueue(
        RegenerateJob(
            job_id="blocker",
            position_id=position.id,
            candidate_id=uuid.uuid4(),
            template_id=template.id,
            requested_by_user_id=consultant.id,
            requested_by_email=consultant.email,
        )
    )

    main_module.app.dependency_overrides[get_cv_pipeline_dependency] = lambda: bounded_pipeline
    main_module.app.dependency_overrides[get_event_hub_dependency] = lambda: hub

    login = await api_client.post(
        "/api/auth/login",
        json={"email": CONSULTANT_EMAIL, "password": DEFAULT_CONSULTANT_SEED_PASSWORD},
    )
    assert login.status_code == 200

    res = await api_client.post(
        f"/api/positions/{position.id}/candidates/{candidate.id}/regenerate"
    )
    assert res.status_code == 503
    # Candidate report status must be reverted so it is not stranded in 'queued'.
    await db_session.refresh(report)
    assert report.status == "ready"

    # Batch upload with 1 free slot accepts the first file and rejects the overflow file cleanly
    # (instead of returning 503 after already enqueuing file 1).
    partial_pipeline = CvPipeline(
        session_factory=lambda: None,
        ai_client=MockAIClient(),
        blob_ops=BlobOps(upload=_noop, download=_noop_dl, delete=_noop, delete_prefix=_noop),
        token_bucket=SlidingWindowTokenBucket(tpm_limit=10_000),
        event_hub=hub,
        max_queue_size=1,
    )
    partial_pipeline._started = True
    main_module.app.dependency_overrides[get_cv_pipeline_dependency] = lambda: partial_pipeline

    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Batch Overflow Candidate CV")
    pdf_bytes = doc.tobytes()
    doc.close()

    batch_res = await api_client.post(
        f"/api/positions/{position.id}/candidates/upload",
        data={"client_ids": ["cid-ok", "cid-overflow"]},
        files=[
            ("files", ("ok.pdf", pdf_bytes, "application/pdf")),
            ("files", ("overflow.pdf", pdf_bytes, "application/pdf")),
        ],
    )
    assert batch_res.status_code == 202
    batch_body = batch_res.json()
    assert batch_body["accepted"] == ["cid-ok"]
    assert len(batch_body["rejected"]) == 1
    assert batch_body["rejected"][0]["client_id"] == "cid-overflow"
    assert batch_body["rejected"][0]["code"] == "queue_full"

    # When the queue has 0 free slots from the start, batch upload returns 503.
    full_batch_res = await api_client.post(
        f"/api/positions/{position.id}/candidates/upload",
        data={"client_ids": ["cid-none"]},
        files=[("files", ("none.pdf", pdf_bytes, "application/pdf"))],
    )
    assert full_batch_res.status_code == 503


async def test_event_hub_subscriber_queue_is_bounded_and_evicts_oldest_on_overflow(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from app.services.events import DEFAULT_MAX_SUBSCRIBER_QUEUE_SIZE

    default_hub = PositionEventHub()
    pos_id = uuid.uuid4()
    user_id = uuid.uuid4()
    async with default_hub.subscribe(pos_id, user_id) as default_queue:
        assert default_queue.maxsize == DEFAULT_MAX_SUBSCRIBER_QUEUE_SIZE
        assert default_queue.maxsize > 0

    hub = PositionEventHub(max_subscriber_queue_size=2)
    c1, c2, c3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with caplog.at_level(logging.WARNING, logger="app.services.events"):
        async with hub.subscribe(pos_id, user_id) as queue:
            hub.publish_report_event(position_id=pos_id, candidate_id=c1, status="queued")
            hub.publish_report_event(position_id=pos_id, candidate_id=c2, status="extracting")
            hub.publish_report_event(position_id=pos_id, candidate_id=c3, status="ready")
            drained = [queue.get_nowait() for _ in range(queue.qsize())]

    assert [ev["candidate_id"] for ev in drained] == [str(c2), str(c3)]
    assert any("sse_subscriber_queue_overflow" in rec.getMessage() for rec in caplog.records)


async def test_oversized_upload_content_length_rejected_before_buffering_body(
    api_client: httpx.AsyncClient,
    seeded_users: dict[str, User],
) -> None:
    # Single-file upload endpoints reject >11 MB Content-Length before parsing multipart body.
    oversized_single = str(12 * 1024 * 1024)
    tpl_res = await api_client.post(
        "/api/templates/upload",
        headers={"content-length": oversized_single, "content-type": "multipart/form-data"},
        content=b"",
    )
    assert tpl_res.status_code == 413

    replace_res = await api_client.post(
        f"/api/positions/{uuid.uuid4()}/candidates/{uuid.uuid4()}/cv",
        headers={"content-length": oversized_single, "content-type": "multipart/form-data"},
        content=b"",
    )
    assert replace_res.status_code == 413

    # Batch CV upload rejects >251 MB Content-Length before buffering.
    oversized_batch = str(260 * 1024 * 1024)
    batch_res = await api_client.post(
        f"/api/positions/{uuid.uuid4()}/candidates/upload",
        headers={"content-length": oversized_batch, "content-type": "multipart/form-data"},
        content=b"",
    )
    assert batch_res.status_code == 413

    # A valid-sized multi-file batch header (e.g. 20 MB for 3 PDFs) is NOT blocked by single cap.
    login = await api_client.post(
        "/api/auth/login",
        json={"email": MANAGER_EMAIL, "password": DEFAULT_MANAGER_SEED_PASSWORD},
    )
    assert login.status_code == 200
    over_template_bytes = b"PK\x03\x04" + b"\x00" * (10 * 1024 * 1024)
    chunked_res = await api_client.post(
        "/api/templates/upload",
        files={"file": ("huge.docx", over_template_bytes, "application/octet-stream")},
    )
    assert chunked_res.status_code == 413



