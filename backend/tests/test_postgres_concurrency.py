import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pymupdf
import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.adapters.ai import MockAIClient
from app.adapters.db import get_db_session
from app.api.candidates import (
    BlobOps,
    get_blob_ops_dependency,
    get_cv_pipeline_dependency,
    get_event_hub_dependency,
)
from app.api.templates import get_ai_client_dependency
from app.config import get_settings
from app.main import app
from app.models import Base, Candidate, Position, Report, Template, User
from app.services.auth import hash_password
from app.services.cv_pipeline import (
    BUSY_REPORT_STATUSES,
    _normalize_full_name,
)
from app.services.events import PositionEventHub
from app.services.seed import DEFAULT_SEED_PASSWORD

MANAGER_EMAIL = "daniel.okafor@fabrikam.example"


def _make_pdf(text_content: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text_content)
    data = doc.tobytes()
    doc.close()
    return data


@pytest.fixture
async def pg_session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Create an isolated temporary PostgreSQL schema per test and drop it on teardown."""
    database_url = get_settings().database_url
    if not database_url.startswith("postgresql"):
        pytest.skip("PostgreSQL DATABASE_URL not configured")

    admin_engine: AsyncEngine = create_async_engine(database_url, pool_pre_ping=True)
    schema_name = f"test_conc_{uuid.uuid4().hex[:12]}"
    try:
        async with admin_engine.begin() as conn:
            await conn.execute(text("SELECT 1"))
            await conn.execute(text(f'CREATE SCHEMA "{schema_name}"'))
    except Exception as exc:
        await admin_engine.dispose()
        pytest.skip(f"PostgreSQL not reachable for concurrency tests: {type(exc).__name__}")

    scoped_engine = create_async_engine(
        database_url,
        connect_args={"server_settings": {"search_path": schema_name}},
        pool_size=6,
        max_overflow=4,
    )
    try:
        async with scoped_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield async_sessionmaker(bind=scoped_engine, expire_on_commit=False)
    finally:
        await scoped_engine.dispose()
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        await admin_engine.dispose()


async def _seed_candidate_graph(
    factory: async_sessionmaker[AsyncSession],
) -> tuple[User, Position, Template, Candidate, Report]:
    async with factory() as db:
        manager = User(
            email=MANAGER_EMAIL,
            name="Daniel Okafor",
            role="manager",
            password_hash=hash_password(DEFAULT_SEED_PASSWORD),
        )
        db.add(manager)
        await db.flush()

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
        db.add_all([position, template])
        await db.flush()

        candidate = Candidate(
            position_id=position.id,
            full_name="Henrik Dahl",
            cv_file_path=f"positions/{position.id}/cvs/placeholder/cv.pdf",
        )
        db.add(candidate)
        await db.flush()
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
        db.add(report)
        await db.commit()
        return manager, position, template, candidate, report


async def test_postgres_enforces_varchar_255_constraints(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    _manager, position, _template, _candidate, _report = await _seed_candidate_graph(
        pg_session_factory
    )

    # PostgreSQL rejects >255 chars on VARCHAR(255) (unlike SQLite which ignores column lengths).
    async with pg_session_factory() as db:
        too_long = Candidate(
            position_id=position.id,
            full_name="A" * 256,
            cv_file_path=f"positions/{position.id}/cvs/{uuid.uuid4()}/cv.pdf",
        )
        db.add(too_long)
        with pytest.raises(DBAPIError):
            await db.commit()
        await db.rollback()

    # Normalized names fit cleanly within VARCHAR(255).
    async with pg_session_factory() as db:
        clamped = Candidate(
            position_id=position.id,
            full_name=_normalize_full_name("B" * 300),
            cv_file_path=f"positions/{position.id}/cvs/{uuid.uuid4()}/cv.pdf",
        )
        db.add(clamped)
        await db.commit()
        assert len(clamped.full_name) == 255


async def test_postgres_partial_unique_active_template_index_blocks_concurrent_activation(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with pg_session_factory() as db:
        manager = User(
            email=MANAGER_EMAIL,
            name="Daniel Okafor",
            role="manager",
            password_hash=hash_password(DEFAULT_SEED_PASSWORD),
        )
        db.add(manager)
        await db.commit()
        manager_id = manager.id

    barrier = asyncio.Barrier(2)

    async def _insert_active(version_number: int) -> str:
        async with pg_session_factory() as db:
            db.add(
                Template(
                    uploaded_by=manager_id,
                    version_number=version_number,
                    status="active",
                    file_name=f"v{version_number}.docx",
                    docx_file_path=f"templates/v{version_number}/template.docx",
                    schema={"fields": [], "cover_metadata": [], "instructions": []},
                )
            )
            await barrier.wait()
            try:
                await db.commit()
                return "committed"
            except IntegrityError:
                await db.rollback()
                return "integrity_error"

    outcomes = await asyncio.gather(_insert_active(1), _insert_active(2))
    assert sorted(outcomes) == ["committed", "integrity_error"]

    # Multiple archived templates coexist cleanly under the partial unique index.
    async with pg_session_factory() as db:
        db.add_all(
            [
                Template(
                    uploaded_by=manager_id,
                    version_number=10,
                    status="archived",
                    file_name="v10.docx",
                    docx_file_path="templates/v10/template.docx",
                    schema={"fields": [], "cover_metadata": [], "instructions": []},
                ),
                Template(
                    uploaded_by=manager_id,
                    version_number=11,
                    status="archived",
                    file_name="v11.docx",
                    docx_file_path="templates/v11/template.docx",
                    schema={"fields": [], "cover_metadata": [], "instructions": []},
                ),
            ]
        )
        await db.commit()
        active_rows = (
            await db.scalars(select(Template).where(Template.status == "active"))
        ).all()
        assert len(active_rows) == 1


async def test_postgres_read_committed_atomic_claim_blocks_concurrent_regen_and_cv_replace(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    _manager, position, _template, candidate, _report = await _seed_candidate_graph(
        pg_session_factory
    )

    # 1. Deterministic lock-and-recheck contention across two independent READ COMMITTED sessions.
    locked = asyncio.Event()
    release = asyncio.Event()

    async def _holder_claims() -> int:
        async with pg_session_factory() as db:
            res = await db.execute(
                update(Report)
                .where(
                    Report.candidate_id == candidate.id,
                    Report.status.notin_(BUSY_REPORT_STATUSES),
                )
                .values(status="queued")
            )
            locked.set()
            await release.wait()
            await db.commit()
            return int(res.rowcount or 0)

    async def _contender_claims() -> int:
        await locked.wait()
        async with pg_session_factory() as db:
            claim_task = asyncio.create_task(
                db.execute(
                    update(Report)
                    .where(
                        Report.candidate_id == candidate.id,
                        Report.status.notin_(BUSY_REPORT_STATUSES),
                    )
                    .values(status="queued")
                )
            )
            # Let the contender hit the Postgres row lock held by _holder_claims.
            await asyncio.sleep(0.05)
            release.set()
            res = await claim_task
            await db.commit()
            return int(res.rowcount or 0)

    holder_rows, contender_rows = await asyncio.gather(_holder_claims(), _contender_claims())
    assert holder_rows == 1
    assert contender_rows == 0

    # Reset back to ready and verify concurrent API calls (/regenerate vs /cv) return 202 + 409.
    async with pg_session_factory() as db:
        await db.execute(
            update(Report).where(Report.candidate_id == candidate.id).values(status="ready")
        )
        await db.commit()

    blobs: dict[str, bytes] = {}

    async def _upload(path: str, data: bytes, _ct: str | None = None) -> None:
        blobs[path] = data

    async def _download(path: str) -> bytes:
        return blobs[path]

    async def _delete(path: str) -> None:
        blobs.pop(path, None)

    blob_ops = BlobOps(upload=_upload, download=_download, delete=_delete)
    hub = PositionEventHub()
    enqueued_jobs: list[Any] = []

    class _RecordingPipeline:
        def enqueue(self, job: Any) -> None:
            enqueued_jobs.append(job)

    async def _fresh_db() -> AsyncIterator[AsyncSession]:
        async with pg_session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _fresh_db
    app.dependency_overrides[get_ai_client_dependency] = MockAIClient
    app.dependency_overrides[get_blob_ops_dependency] = lambda: blob_ops
    app.dependency_overrides[get_cv_pipeline_dependency] = _RecordingPipeline
    app.dependency_overrides[get_event_hub_dependency] = lambda: hub
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/auth/login",
                json={"email": MANAGER_EMAIL, "password": DEFAULT_SEED_PASSWORD},
            )
            assert login.status_code == 200

            pdf_bytes = _make_pdf(
                "Henrik Dahl\n"
                "Chief Operating Officer at Nordic Energy\n"
                "Email: henrik@example.test\n"
                "Mobile: +46 70 111 2233\n"
                "Experience: Led international operations for 12 years."
            )
            regen_resp, replace_resp = await asyncio.gather(
                client.post(f"/api/positions/{position.id}/candidates/{candidate.id}/regenerate"),
                client.post(
                    f"/api/positions/{position.id}/candidates/{candidate.id}/cv",
                    files={"file": ("henrik_2026.pdf", pdf_bytes, "application/pdf")},
                ),
            )
            assert sorted([regen_resp.status_code, replace_resp.status_code]) == [202, 409]
            assert len(enqueued_jobs) == 1
    finally:
        app.dependency_overrides.clear()


async def test_postgres_read_committed_concurrent_regen_vs_candidate_deletion(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    # Case 1: Manager deletes Candidate while another session tries to claim Report for regen.
    _manager, _position, _template, candidate_a, _report_a = await _seed_candidate_graph(
        pg_session_factory
    )
    delete_locked = asyncio.Event()
    release_delete = asyncio.Event()

    async def _delete_candidate_holder() -> None:
        async with pg_session_factory() as db:
            cand = await db.get(Candidate, candidate_a.id)
            assert cand is not None
            await db.delete(cand)
            await db.flush()
            delete_locked.set()
            await release_delete.wait()
            await db.commit()

    async def _regen_after_delete() -> int:
        await delete_locked.wait()
        async with pg_session_factory() as db:
            claim_task = asyncio.create_task(
                db.execute(
                    update(Report)
                    .where(
                        Report.candidate_id == candidate_a.id,
                        Report.status.notin_(BUSY_REPORT_STATUSES),
                    )
                    .values(status="queued")
                )
            )
            await asyncio.sleep(0.05)
            release_delete.set()
            res = await claim_task
            await db.commit()
            return int(res.rowcount or 0)

    _, regen_rows = await asyncio.gather(_delete_candidate_holder(), _regen_after_delete())
    assert regen_rows == 0

    async with pg_session_factory() as db:
        assert await db.get(Candidate, candidate_a.id) is None
        remaining_reports = (
            await db.scalars(select(Report).where(Report.candidate_id == candidate_a.id))
        ).all()
        assert remaining_reports == []

    # Case 2: Regeneration claims Report first, then Manager deletes Candidate concurrently ->
    # deletion waits on row lock and cleanly cascades both Candidate and Report.
    async with pg_session_factory() as db:
        manager = await db.scalar(select(User).where(User.email == MANAGER_EMAIL))
        position = await db.scalar(select(Position))
        template = await db.scalar(select(Template))
        assert manager is not None and position is not None and template is not None
        candidate_b = Candidate(
            position_id=position.id,
            full_name="Maya Soren",
            cv_file_path=f"positions/{position.id}/cvs/{uuid.uuid4()}/cv.pdf",
        )
        db.add(candidate_b)
        await db.flush()
        db.add(
            Report(
                candidate_id=candidate_b.id,
                template_id=template.id,
                generated_by=manager.id,
                status="ready",
                extracted_data={},
                blank_fields=[],
                docx_file_path=f"positions/{position.id}/reports/{candidate_b.id}/report.docx",
            )
        )
        await db.commit()
        cand_b_id = candidate_b.id

    regen_locked = asyncio.Event()
    release_regen = asyncio.Event()

    async def _regen_holder() -> int:
        async with pg_session_factory() as db:
            res = await db.execute(
                update(Report)
                .where(
                    Report.candidate_id == cand_b_id,
                    Report.status.notin_(BUSY_REPORT_STATUSES),
                )
                .values(status="queued")
            )
            regen_locked.set()
            await release_regen.wait()
            await db.commit()
            return int(res.rowcount or 0)

    async def _delete_while_regen_locked() -> None:
        await regen_locked.wait()
        async with pg_session_factory() as db:
            cand = await db.get(Candidate, cand_b_id)
            assert cand is not None
            await db.delete(cand)
            flush_task: asyncio.Task[Any] = asyncio.create_task(db.flush())
            await asyncio.sleep(0.05)
            release_regen.set()
            await flush_task
            await db.commit()

    claimed_rows, _ = await asyncio.gather(_regen_holder(), _delete_while_regen_locked())
    assert claimed_rows == 1

    async with pg_session_factory() as db:
        assert await db.get(Candidate, cand_b_id) is None
        assert (
            await db.scalar(select(Report).where(Report.candidate_id == cand_b_id))
        ) is None
