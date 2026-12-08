import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from app.models import Candidate, Position, Report, Template
from app.services.cv_extraction import classify_cv, extract_cv_fields
from app.services.docx_renderer import render_candidate_report
from app.services.events import PositionEventHub
from app.services.pdf_ingestion import PdfIngestionError, extract_pdf_payload
from app.services.token_bucket import SlidingWindowTokenBucket

logger = logging.getLogger(__name__)

DOCX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)
PDF_CONTENT_TYPE = "application/pdf"
BUSY_REPORT_STATUSES = frozenset({"queued", "validating", "extracting", "generating"})
DEFAULT_MAX_QUEUE_SIZE = 256
MAX_FULL_NAME_LENGTH = 255


def _normalize_full_name(raw: Any) -> str:
    name = str(raw or "").strip()[:MAX_FULL_NAME_LENGTH].strip()
    return name or "Unknown Candidate"


async def recover_stuck_reports(session_factory: Callable[[], Any]) -> int:
    """Reset persisted reports left busy across a backend restart so they never trap 409s."""
    async with session_factory() as db:
        result = await db.execute(
            update(Report)
            .where(Report.status.in_(BUSY_REPORT_STATUSES))
            .values(status="failed")
        )
        recovered = int(result.rowcount or 0)
        await db.commit()
    if recovered > 0:
        logger.warning("recovered_stuck_reports count=%d", recovered)
    return recovered


@dataclass(frozen=True)
class BlobOps:
    upload: Callable[[str, bytes, str | None], Awaitable[None]]
    download: Callable[[str], Awaitable[bytes]]
    delete: Callable[[str], Awaitable[None]]
    delete_prefix: Callable[[str], Awaitable[int | None]] | None = None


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


def _log_classification_gate(
    *,
    position_id: uuid.UUID,
    job_id: str,
    is_cv: bool,
    is_english: bool,
) -> None:
    logger.info(
        "classification_gate",
        extra={
            "fields": {
                "event": "classification_gate",
                "position_id": str(position_id),
                "job_id": job_id,
                "is_cv": is_cv,
                "is_english": is_english,
            }
        },
    )


def _log_docx_rendered(
    *,
    position_id: uuid.UUID,
    job_id: str,
    template_version_id: uuid.UUID,
    blank_field_count: int,
    render_ms: int,
) -> None:
    logger.info(
        "docx_rendered",
        extra={
            "fields": {
                "event": "docx_rendered",
                "position_id": str(position_id),
                "job_id": job_id,
                "template_version_id": str(template_version_id),
                "blank_field_count": blank_field_count,
                "render_ms": render_ms,
            }
        },
    )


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
        max_queue_size: int = DEFAULT_MAX_QUEUE_SIZE,
    ) -> None:
        self._session_factory = session_factory
        self._ai_client = ai_client
        self._blob_ops = blob_ops
        self._token_bucket = token_bucket
        self._event_hub = event_hub
        self._worker_count = max(1, worker_count)
        self._queue: asyncio.Queue[PipelineJob] = asyncio.Queue(maxsize=max(1, max_queue_size))
        self._workers: list[asyncio.Task[None]] = []
        self._started = False

    @property
    def max_queue_size(self) -> int:
        return self._queue.maxsize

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
                    await self._run_candidate_rebuild(
                        job_id=job.job_id,
                        position_id=job.position_id,
                        candidate_id=job.candidate_id,
                        template_id=job.template_id,
                        requested_by_user_id=job.requested_by_user_id,
                        requested_by_email=job.requested_by_email,
                        replacement_pdf=None,
                        replacement_file_name=None,
                    )
                elif isinstance(job, ReplaceCvJob):
                    await self._run_candidate_rebuild(
                        job_id=job.job_id,
                        position_id=job.position_id,
                        candidate_id=job.candidate_id,
                        template_id=job.template_id,
                        requested_by_user_id=job.requested_by_user_id,
                        requested_by_email=job.requested_by_email,
                        replacement_pdf=job.pdf_bytes,
                        replacement_file_name=job.file_name,
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error(
                    "cv_pipeline_unhandled_error position_id=%s job_id=%s error_type=%s",
                    job.position_id,
                    job.job_id,
                    type(exc).__name__,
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

    async def _cleanup_blobs(self, paths: list[str], *, job_id: str, event_name: str) -> None:
        for path in paths:
            if not path:
                continue
            try:
                await self._blob_ops.delete(path)
            except Exception as exc:
                logger.warning(
                    "%s job_id=%s error_type=%s",
                    event_name,
                    job_id,
                    type(exc).__name__,
                )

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

        async def emit_stage(stage: str) -> None:
            emit({"kind": stage})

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
                    on_resume=lambda: emit_stage("validating"),
                )
                _log_classification_gate(
                    position_id=job.position_id,
                    job_id=job.job_id,
                    is_cv=classification.is_cv,
                    is_english=classification.is_english,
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
                on_resume=lambda: emit_stage("extracting"),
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
            t_render = time.monotonic()
            rendered = await asyncio.to_thread(
                render_candidate_report,
                template_docx_bytes=template_bytes,
                template_schema=template.schema,
                extracted_data=extracted,
                job_title=position.job_title,
                hiring_company=position.hiring_company,
                prepared_by_email=job.uploader_email,
                generated_at=now,
                template_id=template.id,
            )
            _log_docx_rendered(
                position_id=job.position_id,
                job_id=job.job_id,
                template_version_id=template.id,
                blank_field_count=len(rendered.blank_fields),
                render_ms=int((time.monotonic() - t_render) * 1000),
            )
            full_name = _normalize_full_name(extracted.get("full_name"))
            candidate_id = uuid.uuid4()
            cv_blob_path = f"positions/{job.position_id}/cvs/{candidate_id}/{uuid.uuid4().hex}.pdf"
            # Omit candidate names from storage paths so PII never enters Blob logs/exceptions.
            docx_blob_path = (
                f"positions/{job.position_id}/reports/{candidate_id}/{uuid.uuid4().hex}/report.docx"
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
            uploaded_paths.clear()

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
        except Exception as exc:
            await self._cleanup_blobs(
                uploaded_paths, job_id=job.job_id, event_name="cv_blob_cleanup_failed"
            )
            logger.error(
                "cv_upload_failed position_id=%s job_id=%s duration_ms=%d error_type=%s",
                job.position_id,
                job.job_id,
                int((time.monotonic() - started_at) * 1000),
                type(exc).__name__,
            )
            emit({"kind": "failed", "message": "Unable to generate report from this CV."})

    async def _set_report_status(
        self,
        *,
        position_id: uuid.UUID,
        candidate_id: uuid.UUID,
        new_status: str,
    ) -> bool:
        async with self._session_factory() as db:
            stmt = select(Report).where(Report.candidate_id == candidate_id)
            report = await db.scalar(stmt)
            if report is None:
                return False
            report.status = new_status
            await db.commit()
        self._event_hub.publish_report_event(
            position_id=position_id,
            candidate_id=candidate_id,
            status=new_status,
        )
        return True

    async def _run_candidate_rebuild(
        self,
        *,
        job_id: str,
        position_id: uuid.UUID,
        candidate_id: uuid.UUID,
        template_id: uuid.UUID,
        requested_by_user_id: uuid.UUID,
        requested_by_email: str,
        replacement_pdf: bytes | None,
        replacement_file_name: str | None,
    ) -> None:
        """Shared rebuild pipeline for both report regeneration and full CV replacement (D6)."""
        started_at = time.monotonic()
        is_replace = replacement_pdf is not None
        uploaded_paths: list[str] = []
        committed = False

        async def emit_waiting() -> None:
            await self._set_report_status(
                position_id=position_id,
                candidate_id=candidate_id,
                new_status="queued",
            )

        async def emit_validating() -> bool:
            return await self._set_report_status(
                position_id=position_id,
                candidate_id=candidate_id,
                new_status="validating",
            )

        async def emit_extracting() -> bool:
            return await self._set_report_status(
                position_id=position_id,
                candidate_id=candidate_id,
                new_status="extracting",
            )

        async def on_resume_validating() -> None:
            await emit_validating()

        async def on_resume_extracting() -> None:
            await emit_extracting()

        try:
            async with self._session_factory() as db:
                stmt = (
                    select(Candidate)
                    .where(Candidate.id == candidate_id, Candidate.position_id == position_id)
                    .options(selectinload(Candidate.report))
                )
                candidate = await db.scalar(stmt)
                if candidate is None or candidate.report is None:
                    return
                old_cv_path = candidate.cv_file_path
                old_docx_path = candidate.report.docx_file_path

            pdf_bytes = (
                replacement_pdf
                if replacement_pdf is not None
                else await self._blob_ops.download(old_cv_path)
            )
            payload = await asyncio.to_thread(
                extract_pdf_payload,
                pdf_bytes,
                replacement_file_name or "stored_cv.pdf",
                job_id=job_id,
            )

            if is_replace:
                if not await emit_validating():
                    logger.info(
                        "cv_rebuild_aborted_deleted position_id=%s job_id=%s stage=validating",
                        position_id,
                        job_id,
                    )
                    return
                classification = await classify_cv(
                    payload,
                    ai_client=self._ai_client,
                    token_bucket=self._token_bucket,
                    on_wait=emit_waiting,
                    on_resume=on_resume_validating,
                )
                _log_classification_gate(
                    position_id=position_id,
                    job_id=job_id,
                    is_cv=classification.is_cv,
                    is_english=classification.is_english,
                )
                if not classification.is_cv or not classification.is_english:
                    reason = "not_cv" if not classification.is_cv else "not_english"
                    logger.warning(
                        "cv_replace_flagged position_id=%s job_id=%s reason=%s",
                        position_id,
                        job_id,
                        reason,
                    )
                    await self._set_report_status(
                        position_id=position_id,
                        candidate_id=candidate_id,
                        new_status="failed",
                    )
                    return

            position, template, template_bytes = await self._load_position_and_template(
                position_id=position_id,
                template_id=template_id,
            )
            # Re-verify candidate existence right before AI extraction so deleted
            # candidates never burn 10k TPM quota or emit a trailing failed SSE event.
            if not await emit_extracting():
                logger.info(
                    "cv_rebuild_aborted_deleted position_id=%s job_id=%s stage=extracting",
                    position_id,
                    job_id,
                )
                return
            extracted = await extract_cv_fields(
                payload,
                template_schema=template.schema,
                ai_client=self._ai_client,
                token_bucket=self._token_bucket,
                on_wait=emit_waiting,
                on_resume=on_resume_extracting,
            )

            if not await self._set_report_status(
                position_id=position_id,
                candidate_id=candidate_id,
                new_status="generating",
            ):
                logger.info(
                    "cv_rebuild_aborted_deleted position_id=%s job_id=%s stage=generating",
                    position_id,
                    job_id,
                )
                return
            now = datetime.now(UTC)
            t_render = time.monotonic()
            rendered = await asyncio.to_thread(
                render_candidate_report,
                template_docx_bytes=template_bytes,
                template_schema=template.schema,
                extracted_data=extracted,
                job_title=position.job_title,
                hiring_company=position.hiring_company,
                prepared_by_email=requested_by_email,
                generated_at=now,
                template_id=template.id,
            )
            _log_docx_rendered(
                position_id=position_id,
                job_id=job_id,
                template_version_id=template.id,
                blank_field_count=len(rendered.blank_fields),
                render_ms=int((time.monotonic() - t_render) * 1000),
            )
            full_name = _normalize_full_name(extracted.get("full_name"))

            new_cv_path: str | None = None
            if is_replace:
                new_cv_path = (
                    f"positions/{position_id}/cvs/{candidate_id}/{uuid.uuid4().hex}.pdf"
                )
                await self._blob_ops.upload(new_cv_path, pdf_bytes, PDF_CONTENT_TYPE)
                uploaded_paths.append(new_cv_path)

            new_docx_path = (
                f"positions/{position_id}/reports/{candidate_id}/{uuid.uuid4().hex}/report.docx"
            )
            await self._blob_ops.upload(new_docx_path, rendered.docx_bytes, DOCX_CONTENT_TYPE)
            uploaded_paths.append(new_docx_path)

            async with self._session_factory() as db:
                stmt = (
                    select(Candidate)
                    .where(Candidate.id == candidate_id)
                    .options(selectinload(Candidate.report))
                )
                candidate = await db.scalar(stmt)
                if candidate is None or candidate.report is None:
                    await self._cleanup_blobs(
                        uploaded_paths,
                        job_id=job_id,
                        event_name="aborted_rebuild_blob_cleanup_failed",
                    )
                    uploaded_paths.clear()
                    logger.info(
                        "cv_rebuild_aborted_deleted position_id=%s job_id=%s stage=commit",
                        position_id,
                        job_id,
                    )
                    return
                candidate.full_name = full_name
                if new_cv_path is not None:
                    candidate.cv_file_path = new_cv_path
                    candidate.cv_uploaded_at = now
                candidate.report.template_id = template.id
                candidate.report.generated_by = requested_by_user_id
                candidate.report.extracted_data = extracted
                candidate.report.blank_fields = list(rendered.blank_fields)
                candidate.report.docx_file_path = new_docx_path
                candidate.report.generated_at = now
                candidate.report.status = "ready"
                await db.commit()
                committed = True
                uploaded_paths.clear()
                # Keep identity-map relationships fresh when sessions are shared in tests;
                # failures here must never roll back or delete already-committed blobs.
                try:
                    await db.refresh(candidate.report, ["template", "generator"])
                except Exception as exc:
                    logger.warning(
                        "post_commit_refresh_failed position_id=%s job_id=%s error_type=%s",
                        position_id,
                        job_id,
                        type(exc).__name__,
                    )

            stale_paths = [old_docx_path] if old_docx_path != new_docx_path else []
            if is_replace and old_cv_path != new_cv_path:
                stale_paths.append(old_cv_path)
            await self._cleanup_blobs(
                stale_paths, job_id=job_id, event_name="stale_blob_cleanup_failed"
            )

            logger.info(
                "cv_rebuild_done position_id=%s job_id=%s replace_cv=%s duration_ms=%d",
                position_id,
                job_id,
                is_replace,
                int((time.monotonic() - started_at) * 1000),
            )
            self._event_hub.publish_report_event(
                position_id=position_id,
                candidate_id=candidate_id,
                status="ready",
            )
        except Exception as exc:
            if not committed:
                await self._cleanup_blobs(
                    uploaded_paths,
                    job_id=job_id,
                    event_name="failed_rebuild_blob_cleanup_failed",
                )
            logger.error(
                "cv_rebuild_failed position_id=%s job_id=%s replace_cv=%s "
                "duration_ms=%d error_type=%s",
                position_id,
                job_id,
                is_replace,
                int((time.monotonic() - started_at) * 1000),
                type(exc).__name__,
            )
            if not committed:
                await self._set_report_status(
                    position_id=position_id,
                    candidate_id=candidate_id,
                    new_status="failed",
                )
