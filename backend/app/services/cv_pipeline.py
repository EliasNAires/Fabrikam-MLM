import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models import Candidate, Position, Report, Template
from app.services.cv_extraction import classify_cv, extract_cv_fields
from app.services.docx_renderer import render_candidate_report
from app.services.events import PositionEventHub
from app.services.pdf_ingestion import PdfIngestionError, extract_pdf_payload
from app.services.token_bucket import SlidingWindowTokenBucket
from app.services.zip_export import safe_docx_filename

logger = logging.getLogger(__name__)

DOCX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)
PDF_CONTENT_TYPE = "application/pdf"
BUSY_REPORT_STATUSES = frozenset({"queued", "validating", "extracting", "generating"})


@dataclass(frozen=True)
class BlobOps:
    upload: Callable[[str, bytes, str | None], Awaitable[None]]
    download: Callable[[str], Awaitable[bytes]]
    delete: Callable[[str], Awaitable[None]]


@dataclass(frozen=True)
class NewUploadJob:
    job_id: str
    position_id: uuid.UUID
    template_id: uuid.UUID
    uploader_user_id: uuid.UUID
    uploader_email: str
    client_id: str
    file_name: str
    pdf_bytes: bytes
    skip_validation: bool = False


@dataclass(frozen=True)
class RegenerateJob:
    job_id: str
    position_id: uuid.UUID
    candidate_id: uuid.UUID
    template_id: uuid.UUID
    requested_by_user_id: uuid.UUID
    requested_by_email: str


@dataclass(frozen=True)
class ReplaceCvJob:
    job_id: str
    position_id: uuid.UUID
    candidate_id: uuid.UUID
    template_id: uuid.UUID
    requested_by_user_id: uuid.UUID
    requested_by_email: str
    file_name: str
    pdf_bytes: bytes


PipelineJob = NewUploadJob | RegenerateJob | ReplaceCvJob


class CvPipeline:
    """Single-instance asyncio.Queue worker pool for CV extraction and .docx rendering."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], Any],
        ai_client: Any,
        blob_ops: BlobOps,
        token_bucket: SlidingWindowTokenBucket,
        event_hub: PositionEventHub,
        worker_count: int = 3,
    ) -> None:
        self._session_factory = session_factory
        self._ai_client = ai_client
        self._blob_ops = blob_ops
        self._token_bucket = token_bucket
        self._event_hub = event_hub
        self._worker_count = max(1, worker_count)
        self._queue: asyncio.Queue[PipelineJob] = asyncio.Queue()
        self._workers: list[asyncio.Task[None]] = []
        self._started = False

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._workers = [
            asyncio.create_task(self._worker_loop(idx), name=f"cv-worker-{idx}")
            for idx in range(self._worker_count)
        ]

    async def stop(self) -> None:
        if not self._started:
            return
        self._started = False
        for task in self._workers:
            task.cancel()
        if self._workers:
            await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()

    async def wait_idle(self) -> None:
        await self._queue.join()

    def enqueue(self, job: PipelineJob) -> None:
        if not self._started:
            raise RuntimeError("CvPipeline workers have not been started.")
        self._queue.put_nowait(job)

    async def _worker_loop(self, worker_index: int) -> None:
        del worker_index
        while True:
            job = await self._queue.get()
            try:
                if isinstance(job, NewUploadJob):
                    await self._process_new_upload(job)
                elif isinstance(job, RegenerateJob):
                    await self._process_regenerate(job)
                elif isinstance(job, ReplaceCvJob):
                    await self._process_replace_cv(job)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "cv_pipeline_unhandled_error position_id=%s job_id=%s",
                    job.position_id,
                    job.job_id,
                )
            finally:
                self._queue.task_done()

    async def _load_position_and_template(
        self,
        *,
        position_id: uuid.UUID,
        template_id: uuid.UUID,
    ) -> tuple[Position, Template, bytes]:
        async with self._session_factory() as db:
            position = await db.get(Position, position_id)
            template = await db.get(Template, template_id)
        if position is None:
            raise RuntimeError("Position no longer exists.")
        if template is None:
            raise RuntimeError("Snapshotted template no longer exists.")
        template_bytes = await self._blob_ops.download(template.docx_file_path)
        return position, template, template_bytes

    async def _process_new_upload(self, job: NewUploadJob) -> None:
        started_at = time.monotonic()

        def emit(stage_job: dict[str, Any], candidate_name: str | None = None) -> None:
            self._event_hub.publish_job_event(
                position_id=job.position_id,
                uploader_user_id=job.uploader_user_id,
                client_id=job.client_id,
                job=stage_job,
                candidate_name=candidate_name,
            )

        async def emit_waiting() -> None:
            emit({"kind": "queued"})

        uploaded_paths: list[str] = []
        try:
            payload = await asyncio.to_thread(
                extract_pdf_payload,
                job.pdf_bytes,
                job.file_name,
                job_id=job.job_id,
            )

            if not job.skip_validation:
                emit({"kind": "validating"})
                t_val = time.monotonic()
                classification = await classify_cv(
                    payload,
                    ai_client=self._ai_client,
                    token_bucket=self._token_bucket,
                    on_wait=emit_waiting,
                )
                logger.info(
                    "cv_stage_done position_id=%s job_id=%s stage=validating "
                    "duration_ms=%d token_usage=%s",
                    job.position_id,
                    job.job_id,
                    int((time.monotonic() - t_val) * 1000),
                    classification.total_tokens,
                )
                if not classification.is_cv:
                    emit({"kind": "flagged", "reason": "not_cv"})
                    return
                if not classification.is_english:
                    emit({"kind": "flagged", "reason": "not_english"})
                    return

            emit({"kind": "extracting"})
            t_ext = time.monotonic()
            position, template, template_bytes = await self._load_position_and_template(
                position_id=job.position_id,
                template_id=job.template_id,
            )
            extracted = await extract_cv_fields(
                payload,
                template_schema=template.schema,
                ai_client=self._ai_client,
                token_bucket=self._token_bucket,
                on_wait=emit_waiting,
            )
            logger.info(
                "cv_stage_done position_id=%s job_id=%s stage=extracting duration_ms=%d",
                job.position_id,
                job.job_id,
                int((time.monotonic() - t_ext) * 1000),
            )

            emit({"kind": "generating"})
            t_gen = time.monotonic()
            now = datetime.now(UTC)
            rendered = await asyncio.to_thread(
                render_candidate_report,
                template_docx_bytes=template_bytes,
                template_schema=template.schema,
                extracted_data=extracted,
                job_title=position.job_title,
                hiring_company=position.hiring_company,
                prepared_by_email=job.uploader_email,
                generated_at=now,
            )
            full_name = str(extracted.get("full_name") or "").strip() or "Unknown Candidate"
            candidate_id = uuid.uuid4()
            docx_file_name = safe_docx_filename(full_name)
            cv_blob_path = f"positions/{job.position_id}/cvs/{candidate_id}/{uuid.uuid4().hex}.pdf"
            docx_blob_path = (
                f"positions/{job.position_id}/reports/{candidate_id}/"
                f"{uuid.uuid4().hex}/{docx_file_name}"
            )

            # Commit-on-success write ordering: upload blobs BEFORE DB commit, cleanup on failure.
            await self._blob_ops.upload(cv_blob_path, job.pdf_bytes, PDF_CONTENT_TYPE)
            uploaded_paths.append(cv_blob_path)
            await self._blob_ops.upload(docx_blob_path, rendered.docx_bytes, DOCX_CONTENT_TYPE)
            uploaded_paths.append(docx_blob_path)

            async with self._session_factory() as db:
                candidate = Candidate(
                    id=candidate_id,
                    position_id=job.position_id,
                    full_name=full_name,
                    cv_file_path=cv_blob_path,
                    cv_uploaded_at=now,
                )
                report = Report(
                    candidate_id=candidate_id,
                    template_id=template.id,
                    generated_by=job.uploader_user_id,
                    status="ready",
                    extracted_data=extracted,
                    blank_fields=list(rendered.blank_fields),
                    docx_file_path=docx_blob_path,
                    generated_at=now,
                )
                db.add(candidate)
                db.add(report)
                await db.commit()

            logger.info(
                "cv_stage_done position_id=%s job_id=%s stage=generating "
                "duration_ms=%d total_ms=%d",
                job.position_id,
                job.job_id,
                int((time.monotonic() - t_gen) * 1000),
                int((time.monotonic() - started_at) * 1000),
            )
            emit({"kind": "ready", "candidate_id": str(candidate_id)}, candidate_name=full_name)
            self._event_hub.publish_report_event(
                position_id=job.position_id,
                candidate_id=candidate_id,
                status="ready",
            )
        except PdfIngestionError as exc:
            logger.warning(
                "cv_upload_rejected position_id=%s job_id=%s error_code=%s",
                job.position_id,
                job.job_id,
                exc.code,
            )
            emit({"kind": "failed", "message": exc.message})
        except Exception:
            for path in uploaded_paths:
                try:
                    await self._blob_ops.delete(path)
                except Exception:
                    logger.warning("cv_blob_cleanup_failed job_id=%s", job.job_id)
            logger.exception(
                "cv_upload_failed position_id=%s job_id=%s duration_ms=%d",
                job.position_id,
                job.job_id,
                int((time.monotonic() - started_at) * 1000),
            )
            emit({"kind": "failed", "message": "Unable to generate report from this CV."})

    async def _set_report_status(
        self,
        *,
        position_id: uuid.UUID,
        candidate_id: uuid.UUID,
        new_status: str,
    ) -> None:
        async with self._session_factory() as db:
            stmt = select(Report).where(Report.candidate_id == candidate_id)
            report = await db.scalar(stmt)
            if report is not None:
                report.status = new_status
                await db.commit()
        self._event_hub.publish_report_event(
            position_id=position_id,
            candidate_id=candidate_id,
            status=new_status,
        )

    async def _process_regenerate(self, job: RegenerateJob) -> None:
        started_at = time.monotonic()
        new_docx_path: str | None = None

        async def emit_waiting() -> None:
            await self._set_report_status(
                position_id=job.position_id,
                candidate_id=job.candidate_id,
                new_status="queued",
            )

        try:
            async with self._session_factory() as db:
                stmt = (
                    select(Candidate)
                    .where(
                        Candidate.id == job.candidate_id,
                        Candidate.position_id == job.position_id,
                    )
                    .options(selectinload(Candidate.report))
                )
                candidate = await db.scalar(stmt)
                if candidate is None or candidate.report is None:
                    return
                cv_blob_path = candidate.cv_file_path
                old_docx_path = candidate.report.docx_file_path

            pdf_bytes = await self._blob_ops.download(cv_blob_path)
            payload = await asyncio.to_thread(
                extract_pdf_payload,
                pdf_bytes,
                "stored_cv.pdf",
                job_id=job.job_id,
            )

            await self._set_report_status(
                position_id=job.position_id,
                candidate_id=job.candidate_id,
                new_status="extracting",
            )
            position, template, template_bytes = await self._load_position_and_template(
                position_id=job.position_id,
                template_id=job.template_id,
            )
            extracted = await extract_cv_fields(
                payload,
                template_schema=template.schema,
                ai_client=self._ai_client,
                token_bucket=self._token_bucket,
                on_wait=emit_waiting,
            )

            await self._set_report_status(
                position_id=job.position_id,
                candidate_id=job.candidate_id,
                new_status="generating",
            )
            now = datetime.now(UTC)
            rendered = await asyncio.to_thread(
                render_candidate_report,
                template_docx_bytes=template_bytes,
                template_schema=template.schema,
                extracted_data=extracted,
                job_title=position.job_title,
                hiring_company=position.hiring_company,
                prepared_by_email=job.requested_by_email,
                generated_at=now,
            )
            full_name = str(extracted.get("full_name") or "").strip() or "Unknown Candidate"
            docx_file_name = safe_docx_filename(full_name)
            new_docx_path = (
                f"positions/{job.position_id}/reports/{job.candidate_id}/"
                f"{uuid.uuid4().hex}/{docx_file_name}"
            )
            await self._blob_ops.upload(new_docx_path, rendered.docx_bytes, DOCX_CONTENT_TYPE)

            async with self._session_factory() as db:
                stmt = (
                    select(Candidate)
                    .where(Candidate.id == job.candidate_id)
                    .options(selectinload(Candidate.report))
                )
                candidate = await db.scalar(stmt)
                if candidate is None or candidate.report is None:
                    raise RuntimeError("Candidate deleted during regeneration.")
                candidate.full_name = full_name
                candidate.report.template_id = template.id
                candidate.report.generated_by = job.requested_by_user_id
                candidate.report.extracted_data = extracted
                candidate.report.blank_fields = list(rendered.blank_fields)
                candidate.report.docx_file_path = new_docx_path
                candidate.report.generated_at = now
                candidate.report.status = "ready"
                await db.commit()
                await db.refresh(candidate.report, ["template", "generator"])

            if old_docx_path and old_docx_path != new_docx_path:
                try:
                    await self._blob_ops.delete(old_docx_path)
                except Exception:
                    logger.warning("old_report_cleanup_failed job_id=%s", job.job_id)

            logger.info(
                "cv_regen_done position_id=%s job_id=%s duration_ms=%d",
                job.position_id,
                job.job_id,
                int((time.monotonic() - started_at) * 1000),
            )
            self._event_hub.publish_report_event(
                position_id=job.position_id,
                candidate_id=job.candidate_id,
                status="ready",
            )
        except Exception:
            if new_docx_path:
                try:
                    await self._blob_ops.delete(new_docx_path)
                except Exception:
                    logger.warning("failed_regen_blob_cleanup_failed job_id=%s", job.job_id)
            logger.exception(
                "cv_regen_failed position_id=%s job_id=%s duration_ms=%d",
                job.position_id,
                job.job_id,
                int((time.monotonic() - started_at) * 1000),
            )
            await self._set_report_status(
                position_id=job.position_id,
                candidate_id=job.candidate_id,
                new_status="failed",
            )

    async def _process_replace_cv(self, job: ReplaceCvJob) -> None:
        started_at = time.monotonic()
        uploaded_paths: list[str] = []

        async def emit_waiting() -> None:
            await self._set_report_status(
                position_id=job.position_id,
                candidate_id=job.candidate_id,
                new_status="queued",
            )

        try:
            async with self._session_factory() as db:
                stmt = (
                    select(Candidate)
                    .where(
                        Candidate.id == job.candidate_id,
                        Candidate.position_id == job.position_id,
                    )
                    .options(selectinload(Candidate.report))
                )
                candidate = await db.scalar(stmt)
                if candidate is None or candidate.report is None:
                    return
                old_cv_path = candidate.cv_file_path
                old_docx_path = candidate.report.docx_file_path

            payload = await asyncio.to_thread(
                extract_pdf_payload,
                job.pdf_bytes,
                job.file_name,
                job_id=job.job_id,
            )

            await self._set_report_status(
                position_id=job.position_id,
                candidate_id=job.candidate_id,
                new_status="extracting",
            )
            position, template, template_bytes = await self._load_position_and_template(
                position_id=job.position_id,
                template_id=job.template_id,
            )
            extracted = await extract_cv_fields(
                payload,
                template_schema=template.schema,
                ai_client=self._ai_client,
                token_bucket=self._token_bucket,
                on_wait=emit_waiting,
            )

            await self._set_report_status(
                position_id=job.position_id,
                candidate_id=job.candidate_id,
                new_status="generating",
            )
            now = datetime.now(UTC)
            rendered = await asyncio.to_thread(
                render_candidate_report,
                template_docx_bytes=template_bytes,
                template_schema=template.schema,
                extracted_data=extracted,
                job_title=position.job_title,
                hiring_company=position.hiring_company,
                prepared_by_email=job.requested_by_email,
                generated_at=now,
            )
            full_name = str(extracted.get("full_name") or "").strip() or "Unknown Candidate"
            docx_file_name = safe_docx_filename(full_name)
            new_cv_path = (
                f"positions/{job.position_id}/cvs/{job.candidate_id}/{uuid.uuid4().hex}.pdf"
            )
            new_docx_path = (
                f"positions/{job.position_id}/reports/{job.candidate_id}/"
                f"{uuid.uuid4().hex}/{docx_file_name}"
            )

            await self._blob_ops.upload(new_cv_path, job.pdf_bytes, PDF_CONTENT_TYPE)
            uploaded_paths.append(new_cv_path)
            await self._blob_ops.upload(new_docx_path, rendered.docx_bytes, DOCX_CONTENT_TYPE)
            uploaded_paths.append(new_docx_path)

            async with self._session_factory() as db:
                stmt = (
                    select(Candidate)
                    .where(Candidate.id == job.candidate_id)
                    .options(selectinload(Candidate.report))
                )
                candidate = await db.scalar(stmt)
                if candidate is None or candidate.report is None:
                    raise RuntimeError("Candidate deleted during CV replacement.")
                candidate.full_name = full_name
                candidate.cv_file_path = new_cv_path
                candidate.cv_uploaded_at = now
                candidate.report.template_id = template.id
                candidate.report.generated_by = job.requested_by_user_id
                candidate.report.extracted_data = extracted
                candidate.report.blank_fields = list(rendered.blank_fields)
                candidate.report.docx_file_path = new_docx_path
                candidate.report.generated_at = now
                candidate.report.status = "ready"
                await db.commit()
                await db.refresh(candidate.report, ["template", "generator"])

            for old_path in (old_cv_path, old_docx_path):
                if old_path:
                    try:
                        await self._blob_ops.delete(old_path)
                    except Exception:
                        logger.warning("old_cv_cleanup_failed job_id=%s", job.job_id)

            logger.info(
                "cv_replace_done position_id=%s job_id=%s duration_ms=%d",
                job.position_id,
                job.job_id,
                int((time.monotonic() - started_at) * 1000),
            )
            self._event_hub.publish_report_event(
                position_id=job.position_id,
                candidate_id=job.candidate_id,
                status="ready",
            )
        except Exception:
            for path in uploaded_paths:
                try:
                    await self._blob_ops.delete(path)
                except Exception:
                    logger.warning("failed_replace_blob_cleanup_failed job_id=%s", job.job_id)
            logger.exception(
                "cv_replace_failed position_id=%s job_id=%s duration_ms=%d",
                job.position_id,
                job.job_id,
                int((time.monotonic() - started_at) * 1000),
            )
            await self._set_report_status(
                position_id=job.position_id,
                candidate_id=job.candidate_id,
                new_status="failed",
            )
