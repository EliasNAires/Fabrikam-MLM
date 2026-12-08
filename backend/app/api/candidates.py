import asyncio
import logging
import uuid
from collections.abc import Callable
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.adapters.ai import create_ai_client
from app.adapters.blob import (
    delete_blob,
    delete_blobs_by_prefix,
    download_blob,
    retry_blob_delete,
    upload_blob,
)
from app.adapters.db import get_db_session, get_session_factory
from app.api.deps import get_current_user, get_session_validator, require_manager
from app.api.upload_limits import read_upload_bounded
from app.config import Settings, get_settings
from app.models import Candidate, Position, Report, Template, User
from app.services.cv_pipeline import (
    BUSY_REPORT_STATUSES,
    DOCX_CONTENT_TYPE,
    BlobOps,
    CvPipeline,
    NewUploadJob,
    RegenerateJob,
    ReplaceCvJob,
)
from app.services.events import (
    DEFAULT_SSE_HEARTBEAT_SECONDS,
    PositionEventHub,
    stream_position_sse,
)
from app.services.pdf_ingestion import (
    MAX_BATCH_FILES,
    MAX_PDF_BYTES,
    PdfIngestionError,
    validate_pdf_bytes,
)
from app.services.token_bucket import SlidingWindowTokenBucket
from app.services.zip_export import (
    build_reports_zip,
    content_disposition_attachment,
    disambiguated_docx_filename,
    sanitize_filename_stem,
)

router = APIRouter(prefix="/api/positions/{position_id}", tags=["candidates"])
logger = logging.getLogger(__name__)

_event_hub = PositionEventHub()
_pipeline: CvPipeline | None = None


def _make_default_blob_ops(settings: Settings) -> BlobOps:
    async def _upload(path: str, data: bytes, content_type: str | None = None) -> None:
        await upload_blob(settings, path, data, content_type=content_type)

    async def _download(path: str) -> bytes:
        return await download_blob(settings, path)

    async def _delete(path: str) -> None:
        await delete_blob(settings, path)

    async def _delete_prefix(prefix: str) -> int:
        return await delete_blobs_by_prefix(settings, prefix)

    return BlobOps(
        upload=_upload,
        download=_download,
        delete=_delete,
        delete_prefix=_delete_prefix,
    )


def get_event_hub_dependency() -> PositionEventHub:
    return _event_hub


def get_blob_ops_dependency(
    settings: Annotated[Settings, Depends(get_settings)],
) -> BlobOps:
    return _make_default_blob_ops(settings)


def get_sse_heartbeat_seconds() -> float:
    return DEFAULT_SSE_HEARTBEAT_SECONDS


def get_sse_max_frames() -> int | None:
    return None


def get_or_create_pipeline() -> CvPipeline:
    global _pipeline
    if _pipeline is None:
        settings = get_settings()
        ai_cfg = settings.active_ai_config()
        _pipeline = CvPipeline(
            session_factory=get_session_factory(),
            ai_client=create_ai_client(settings),
            blob_ops=_make_default_blob_ops(settings),
            token_bucket=SlidingWindowTokenBucket(tpm_limit=ai_cfg.tpm_limit),
            event_hub=_event_hub,
            worker_count=3,
        )
    return _pipeline


async def start_default_pipeline() -> None:
    pipeline = get_or_create_pipeline()
    await pipeline.start()


async def stop_default_pipeline() -> None:
    global _pipeline
    if _pipeline is not None:
        await _pipeline.stop()
        _pipeline = None


def get_cv_pipeline_dependency() -> CvPipeline:
    return get_or_create_pipeline()


class RejectedUploadItem(BaseModel):
    client_id: str
    file_name: str
    code: str
    message: str


class UploadBatchResponse(BaseModel):
    batch_id: str
    accepted: list[str]
    rejected: list[RejectedUploadItem]


class BulkRegenerateRequest(BaseModel):
    candidate_ids: list[uuid.UUID] | None = None


class RegenerateResponse(BaseModel):
    queued_ids: list[uuid.UUID]
    skipped_ids: list[uuid.UUID]


async def _require_position(db: AsyncSession, position_id: uuid.UUID) -> Position:
    position = await db.get(Position, position_id)
    if position is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Position not found.")
    return position


async def _require_active_template(db: AsyncSession) -> Template:
    template = await db.scalar(select(Template).where(Template.status == "active"))
    if template is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "No active template is configured yet. "
                "Ask a Manager to confirm a template first."
            ),
        )
    return template


async def _require_candidate_with_report(
    db: AsyncSession,
    position_id: uuid.UUID,
    candidate_id: uuid.UUID,
) -> Candidate:
    stmt = (
        select(Candidate)
        .where(Candidate.id == candidate_id, Candidate.position_id == position_id)
        .options(selectinload(Candidate.report))
    )
    candidate = await db.scalar(stmt)
    if candidate is None or candidate.report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Candidate not found.")
    return candidate


@router.post(
    "/candidates/upload",
    response_model=UploadBatchResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_candidate_cvs(
    position_id: uuid.UUID,
    files: Annotated[list[UploadFile], File(...)],
    client_ids: Annotated[list[str], Form(...)],
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    pipeline: Annotated[CvPipeline, Depends(get_cv_pipeline_dependency)],
    event_hub: Annotated[PositionEventHub, Depends(get_event_hub_dependency)],
    skip_validation: Annotated[bool, Form()] = False,
) -> UploadBatchResponse:
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Select at least one PDF file to upload.",
        )
    if len(files) > MAX_BATCH_FILES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"You can upload at most {MAX_BATCH_FILES} PDF files per batch.",
        )
    if len(client_ids) != len(files):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="client_ids must match the number of uploaded files.",
        )

    await _require_position(db, position_id)
    active_template = await _require_active_template(db)
    # Snapshot Active template_id once for the entire batch so mid-batch switches stay consistent.
    snapshot_template_id = active_template.id

    accepted: list[str] = []
    rejected: list[RejectedUploadItem] = []

    for upload, client_id in zip(files, client_ids, strict=True):
        file_name = upload.filename or "candidate.pdf"
        pdf_bytes = await read_upload_bounded(upload, MAX_PDF_BYTES)
        try:
            await asyncio.to_thread(validate_pdf_bytes, pdf_bytes, file_name)
        except PdfIngestionError as exc:
            rejected.append(
                RejectedUploadItem(
                    client_id=client_id,
                    file_name=file_name,
                    code=exc.code,
                    message=exc.message,
                )
            )
            event_hub.publish_job_event(
                position_id=position_id,
                uploader_user_id=user.id,
                client_id=client_id,
                job={"kind": "failed", "message": exc.message},
            )
            continue

        job = NewUploadJob(
            job_id=str(uuid.uuid4()),
            position_id=position_id,
            template_id=snapshot_template_id,
            uploader_user_id=user.id,
            uploader_email=user.email,
            client_id=client_id,
            file_name=file_name,
            pdf_bytes=pdf_bytes,
            skip_validation=skip_validation,
        )
        try:
            pipeline.enqueue(job)
        except asyncio.QueueFull as exc:
            if not accepted:
                raise _queue_full_http_error() from exc
            rejected.append(
                RejectedUploadItem(
                    client_id=client_id,
                    file_name=file_name,
                    code="queue_full",
                    message=_QUEUE_FULL_DETAIL,
                )
            )
            event_hub.publish_job_event(
                position_id=position_id,
                uploader_user_id=user.id,
                client_id=client_id,
                job={"kind": "failed", "message": _QUEUE_FULL_DETAIL},
            )
            continue
        event_hub.publish_job_event(
            position_id=position_id,
            uploader_user_id=user.id,
            client_id=client_id,
            job={"kind": "queued"},
        )
        accepted.append(client_id)

    return UploadBatchResponse(
        batch_id=str(uuid.uuid4()),
        accepted=accepted,
        rejected=rejected,
    )


@router.get("/events")
async def stream_position_events(
    position_id: uuid.UUID,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    event_hub: Annotated[PositionEventHub, Depends(get_event_hub_dependency)],
    heartbeat_seconds: Annotated[float, Depends(get_sse_heartbeat_seconds)],
    max_frames: Annotated[int | None, Depends(get_sse_max_frames)],
    is_session_valid: Annotated[Callable[[], bool], Depends(get_session_validator)],
) -> StreamingResponse:
    await _require_position(db, position_id)
    return StreamingResponse(
        stream_position_sse(
            hub=event_hub,
            position_id=position_id,
            user_id=user.id,
            heartbeat_seconds=heartbeat_seconds,
            max_frames=max_frames,
            is_session_valid=is_session_valid,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


_QUEUE_FULL_DETAIL = "Processing queue is full. Please try again shortly."


def _queue_full_http_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=_QUEUE_FULL_DETAIL,
    )


async def _claim_report(db: AsyncSession, candidate_id: uuid.UUID) -> bool:
    """Atomically claim a candidate's report for queuing if it is not already busy."""
    claim_stmt = (
        update(Report)
        .where(
            Report.candidate_id == candidate_id,
            Report.status.notin_(BUSY_REPORT_STATUSES),
        )
        .values(status="queued")
    )
    claim_result = await db.execute(claim_stmt)
    return (claim_result.rowcount or 0) > 0


async def _restore_report_status(
    db: AsyncSession, candidate_id: uuid.UUID, status_value: str
) -> None:
    await db.execute(
        update(Report)
        .where(Report.candidate_id == candidate_id, Report.status == "queued")
        .values(status=status_value)
    )


async def _claim_and_enqueue_single_job(
    *,
    db: AsyncSession,
    pipeline: CvPipeline,
    event_hub: PositionEventHub,
    position_id: uuid.UUID,
    candidate: Candidate,
    job: RegenerateJob | ReplaceCvJob,
    conflict_detail: str,
) -> RegenerateResponse:
    assert candidate.report is not None
    previous_status = candidate.report.status
    # Atomic conditional status transition prevents concurrent worker races (TOCTOU).
    if not await _claim_report(db, candidate.id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=conflict_detail)
    await db.commit()

    try:
        pipeline.enqueue(job)
    except asyncio.QueueFull as exc:
        await _restore_report_status(db, candidate.id, previous_status)
        await db.commit()
        raise _queue_full_http_error() from exc

    event_hub.publish_report_event(
        position_id=position_id,
        candidate_id=candidate.id,
        status="queued",
    )
    return RegenerateResponse(queued_ids=[candidate.id], skipped_ids=[])


@router.post(
    "/candidates/{candidate_id}/regenerate",
    response_model=RegenerateResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def regenerate_candidate_report(
    position_id: uuid.UUID,
    candidate_id: uuid.UUID,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    pipeline: Annotated[CvPipeline, Depends(get_cv_pipeline_dependency)],
    event_hub: Annotated[PositionEventHub, Depends(get_event_hub_dependency)],
) -> RegenerateResponse:
    active_template = await _require_active_template(db)
    candidate = await _require_candidate_with_report(db, position_id, candidate_id)
    return await _claim_and_enqueue_single_job(
        db=db,
        pipeline=pipeline,
        event_hub=event_hub,
        position_id=position_id,
        candidate=candidate,
        job=RegenerateJob(
            job_id=str(uuid.uuid4()),
            position_id=position_id,
            candidate_id=candidate.id,
            template_id=active_template.id,
            requested_by_user_id=user.id,
            requested_by_email=user.email,
        ),
        conflict_detail="This report is already regenerating.",
    )


@router.post(
    "/regenerate",
    response_model=RegenerateResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def bulk_regenerate_reports(
    position_id: uuid.UUID,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    pipeline: Annotated[CvPipeline, Depends(get_cv_pipeline_dependency)],
    event_hub: Annotated[PositionEventHub, Depends(get_event_hub_dependency)],
    payload: BulkRegenerateRequest | None = None,
) -> RegenerateResponse:
    await _require_position(db, position_id)
    active_template = await _require_active_template(db)

    id_stmt = (
        select(Report.candidate_id, Report.status)
        .join(Candidate, Candidate.id == Report.candidate_id)
        .where(Candidate.position_id == position_id)
    )
    if payload is not None and payload.candidate_ids is not None:
        if not payload.candidate_ids:
            return RegenerateResponse(queued_ids=[], skipped_ids=[])
        id_stmt = id_stmt.where(Candidate.id.in_(payload.candidate_ids))

    target_rows = list((await db.execute(id_stmt)).all())
    if not target_rows:
        return RegenerateResponse(queued_ids=[], skipped_ids=[])

    target_ids = [row.candidate_id for row in target_rows]
    previous_statuses = {row.candidate_id: row.status for row in target_rows}

    claim_stmt = (
        update(Report)
        .where(
            Report.candidate_id.in_(target_ids),
            Report.status.notin_(BUSY_REPORT_STATUSES),
        )
        .values(status="queued")
        .returning(Report.candidate_id)
    )
    claimed_set = set((await db.scalars(claim_stmt)).all())
    queued_ids = [cid for cid in target_ids if cid in claimed_set]
    skipped_ids = [cid for cid in target_ids if cid not in claimed_set]

    if queued_ids:
        await db.commit()
        enqueued_ids: list[uuid.UUID] = []
        overflow_ids: list[uuid.UUID] = []
        for idx, cid in enumerate(queued_ids):
            try:
                pipeline.enqueue(
                    RegenerateJob(
                        job_id=str(uuid.uuid4()),
                        position_id=position_id,
                        candidate_id=cid,
                        template_id=active_template.id,
                        requested_by_user_id=user.id,
                        requested_by_email=user.email,
                    )
                )
            except asyncio.QueueFull:
                overflow_ids = queued_ids[idx:]
                break
            event_hub.publish_report_event(
                position_id=position_id,
                candidate_id=cid,
                status="queued",
            )
            enqueued_ids.append(cid)

        if overflow_ids:
            for cid in overflow_ids:
                await _restore_report_status(db, cid, previous_statuses[cid])
            await db.commit()
            if not enqueued_ids:
                raise _queue_full_http_error()
            queued_ids = enqueued_ids
            skipped_ids.extend(overflow_ids)

    return RegenerateResponse(queued_ids=queued_ids, skipped_ids=skipped_ids)


@router.post(
    "/candidates/{candidate_id}/cv",
    response_model=RegenerateResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def replace_candidate_cv(
    position_id: uuid.UUID,
    candidate_id: uuid.UUID,
    file: Annotated[UploadFile, File(...)],
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    pipeline: Annotated[CvPipeline, Depends(get_cv_pipeline_dependency)],
    event_hub: Annotated[PositionEventHub, Depends(get_event_hub_dependency)],
) -> RegenerateResponse:
    active_template = await _require_active_template(db)
    candidate = await _require_candidate_with_report(db, position_id, candidate_id)

    file_name = file.filename or "candidate.pdf"
    pdf_bytes = await read_upload_bounded(file, MAX_PDF_BYTES)
    try:
        await asyncio.to_thread(validate_pdf_bytes, pdf_bytes, file_name)
    except PdfIngestionError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=exc.message,
        ) from exc

    return await _claim_and_enqueue_single_job(
        db=db,
        pipeline=pipeline,
        event_hub=event_hub,
        position_id=position_id,
        candidate=candidate,
        job=ReplaceCvJob(
            job_id=str(uuid.uuid4()),
            position_id=position_id,
            candidate_id=candidate.id,
            template_id=active_template.id,
            requested_by_user_id=user.id,
            requested_by_email=user.email,
            file_name=file_name,
            pdf_bytes=pdf_bytes,
        ),
        conflict_detail="This candidate's report is already regenerating.",
    )


@router.delete("/candidates/{candidate_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_candidate(
    position_id: uuid.UUID,
    candidate_id: uuid.UUID,
    manager: Annotated[User, Depends(require_manager)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    blob_ops: Annotated[BlobOps, Depends(get_blob_ops_dependency)],
) -> Response:
    candidate = await _require_candidate_with_report(db, position_id, candidate_id)
    actor_role = manager.role
    cv_path = candidate.cv_file_path
    docx_path = candidate.report.docx_file_path if candidate.report else None
    deleted_reports = 1 if candidate.report is not None else 0

    await db.delete(candidate)
    await db.commit()
    db.expire_all()

    deleted_blobs = 0
    prefixes = (
        f"positions/{position_id}/cvs/{candidate_id}/",
        f"positions/{position_id}/reports/{candidate_id}/",
    )
    if blob_ops.delete_prefix is not None:
        delete_prefix = blob_ops.delete_prefix
        for prefix in prefixes:
            try:
                prefix_count = await retry_blob_delete(lambda p=prefix: delete_prefix(p))
                if isinstance(prefix_count, int):
                    deleted_blobs += prefix_count
            except Exception as exc:
                logger.error(
                    "candidate_blob_prefix_cleanup_failed position_id=%s candidate_id=%s "
                    "error_type=%s",
                    position_id,
                    candidate_id,
                    type(exc).__name__,
                )

    for path in (cv_path, docx_path):
        if path and (
            blob_ops.delete_prefix is None or not any(path.startswith(p) for p in prefixes)
        ):
            try:
                await retry_blob_delete(lambda p=path: blob_ops.delete(p))
                deleted_blobs += 1
            except Exception as exc:
                logger.error(
                    "candidate_blob_cleanup_failed position_id=%s candidate_id=%s error_type=%s",
                    position_id,
                    candidate_id,
                    type(exc).__name__,
                )

    logger.info(
        "candidate_deleted",
        extra={
            "fields": {
                "event": "candidate_deleted",
                "position_id": str(position_id),
                "candidate_id": str(candidate_id),
                "actor_role": actor_role,
                "deleted_candidates": 1,
                "deleted_reports": deleted_reports,
                "deleted_blobs": deleted_blobs,
            }
        },
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/candidates/{candidate_id}/report")
async def download_candidate_report(
    position_id: uuid.UUID,
    candidate_id: uuid.UUID,
    _user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    blob_ops: Annotated[BlobOps, Depends(get_blob_ops_dependency)],
) -> Response:
    candidate = await _require_candidate_with_report(db, position_id, candidate_id)
    assert candidate.report is not None
    try:
        docx_bytes = await blob_ops.download(candidate.report.docx_file_path)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Generated report file not found.",
        ) from exc

    sibling_rows = (
        await db.execute(
            select(Candidate.id, Candidate.full_name)
            .where(Candidate.position_id == position_id)
            .order_by(Candidate.cv_uploaded_at.asc(), Candidate.id.asc())
        )
    ).all()
    file_name = disambiguated_docx_filename(
        candidate.id,
        [(row[0], row[1]) for row in sibling_rows],
        candidate.full_name,
    )
    return Response(
        content=docx_bytes,
        media_type=DOCX_CONTENT_TYPE,
        headers={"Content-Disposition": content_disposition_attachment(file_name)},
    )


@router.get("/reports.zip")
async def download_position_reports_zip(
    position_id: uuid.UUID,
    _user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    blob_ops: Annotated[BlobOps, Depends(get_blob_ops_dependency)],
    candidate_ids: Annotated[list[uuid.UUID] | None, Query()] = None,
) -> Response:
    position = await _require_position(db, position_id)
    stmt = (
        select(Candidate)
        .where(Candidate.position_id == position_id)
        .options(selectinload(Candidate.report))
        .order_by(Candidate.cv_uploaded_at.asc(), Candidate.id.asc())
    )
    if candidate_ids is not None:
        stmt = stmt.where(Candidate.id.in_(candidate_ids))
    candidates = list((await db.scalars(stmt)).all())
    ready_candidates = [
        c for c in candidates if c.report is not None and c.report.status == "ready"
    ]
    if not ready_candidates:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No ready reports available to download for this position.",
        )

    semaphore = asyncio.Semaphore(5)

    async def _download_ready_report(candidate: Candidate) -> tuple[str, bytes]:
        assert candidate.report is not None
        async with semaphore:
            try:
                docx_bytes = await blob_ops.download(candidate.report.docx_file_path)
            except FileNotFoundError as exc:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="One or more generated report files were not found.",
                ) from exc
            return (candidate.full_name, docx_bytes)

    entries = list(await asyncio.gather(*(_download_ready_report(c) for c in ready_candidates)))

    zip_bytes = await asyncio.to_thread(build_reports_zip, entries)
    zip_stem = sanitize_filename_stem(f"{position.job_title}_{position.hiring_company}", "Position")
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": content_disposition_attachment(f"{zip_stem}_reports.zip")},
    )
