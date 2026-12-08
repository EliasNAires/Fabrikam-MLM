import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, field_validator
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.adapters.blob import delete_blobs_by_prefix, retry_blob_delete
from app.adapters.db import get_db_session
from app.api.deps import get_current_user, require_manager
from app.config import Settings, get_settings
from app.models import Candidate, Position, Report, Template, User
from app.services.zip_export import safe_docx_filename

router = APIRouter(prefix="/api/positions", tags=["positions"])
logger = logging.getLogger(__name__)

BlobPrefixDeleter = Callable[[str], Awaitable[int | None]]

ReportStatusLiteral = Literal[
    "queued", "validating", "extracting", "generating", "ready", "failed"
]


def _strip_non_empty(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Value must not be empty.")
    return cleaned


class CreatePositionRequest(BaseModel):
    job_title: str
    hiring_company: str

    @field_validator("job_title", "hiring_company")
    @classmethod
    def _validate_non_empty(cls, value: str) -> str:
        return _strip_non_empty(value)


class UpdatePositionRequest(BaseModel):
    job_title: str | None = None
    hiring_company: str | None = None

    @field_validator("job_title", "hiring_company")
    @classmethod
    def _validate_optional_non_empty(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _strip_non_empty(value)


class PositionSummaryResponse(BaseModel):
    id: uuid.UUID
    job_title: str
    hiring_company: str
    created_at: datetime
    created_by_name: str
    candidate_count: int
    ready_count: int


class CandidateRowResponse(BaseModel):
    id: uuid.UUID
    full_name: str
    headline: str | None
    status: ReportStatusLiteral
    template_version: int
    prepared_by_email: str
    generated_at: datetime
    report_file_name: str
    blank_fields: list[str]
    duplicate_of: list[str]


class PositionDetailResponse(PositionSummaryResponse):
    active_template_version: int
    candidates: list[CandidateRowResponse]


def delete_blob_prefix_dependency(
    settings: Annotated[Settings, Depends(get_settings)],
) -> BlobPrefixDeleter:
    async def _delete(prefix: str) -> int:
        return await delete_blobs_by_prefix(settings, prefix)

    return _delete


def _project_headline(extracted_data: dict[str, Any]) -> str | None:
    explicit = extracted_data.get("headline")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()

    role = extracted_data.get("current_role") or extracted_data.get("current_position")
    company = extracted_data.get("current_company")
    parts = [p.strip() for p in (role, company) if isinstance(p, str) and p.strip()]
    return " · ".join(parts) if parts else None


def _to_summary(position: Position) -> PositionSummaryResponse:
    candidates = position.candidates
    ready_count = sum(
        1 for c in candidates if c.report is not None and c.report.status == "ready"
    )
    return PositionSummaryResponse(
        id=position.id,
        job_title=position.job_title,
        hiring_company=position.hiring_company,
        created_at=position.created_at,
        created_by_name=position.creator.name,
        candidate_count=len(candidates),
        ready_count=ready_count,
    )


def _format_duplicate_match(candidate: Candidate, headline: str | None) -> str:
    assert candidate.report is not None
    preparer = candidate.report.generator.email
    if headline:
        return f"{candidate.full_name} ({headline} · prepared by {preparer})"
    return f"{candidate.full_name} (prepared by {preparer})"


def _to_candidate_rows(candidates: list[Candidate]) -> list[CandidateRowResponse]:
    with_reports = [c for c in candidates if c.report is not None]
    normalized_names = {c.id: " ".join(c.full_name.split()).lower() for c in with_reports}
    headlines = {
        c.id: _project_headline(c.report.extracted_data)
        for c in with_reports
        if c.report is not None
    }

    rows: list[CandidateRowResponse] = []
    for candidate in with_reports:
        report = candidate.report
        assert report is not None
        my_name = normalized_names[candidate.id]
        duplicate_of = [
            _format_duplicate_match(other, headlines.get(other.id))
            for other in with_reports
            if other.id != candidate.id
            and other.report is not None
            and normalized_names[other.id] == my_name
        ]
        rows.append(
            CandidateRowResponse(
                id=candidate.id,
                full_name=candidate.full_name,
                headline=headlines.get(candidate.id),
                status=report.status,  # type: ignore[arg-type]
                template_version=report.template.version_number,
                prepared_by_email=report.generator.email,
                generated_at=report.generated_at,
                report_file_name=safe_docx_filename(candidate.full_name),
                blank_fields=list(report.blank_fields),
                duplicate_of=duplicate_of,
            )
        )
    return rows


async def _fetch_position_summaries(
    db: AsyncSession,
    *,
    position_id: uuid.UUID | None = None,
) -> list[PositionSummaryResponse]:
    stmt = (
        select(
            Position.id,
            Position.job_title,
            Position.hiring_company,
            Position.created_at,
            User.name.label("created_by_name"),
            func.count(Candidate.id).label("candidate_count"),
            func.coalesce(
                func.sum(case((Report.status == "ready", 1), else_=0)),
                0,
            ).label("ready_count"),
        )
        .join(User, User.id == Position.created_by)
        .outerjoin(Candidate, Candidate.position_id == Position.id)
        .outerjoin(Report, Report.candidate_id == Candidate.id)
        .group_by(
            Position.id,
            Position.job_title,
            Position.hiring_company,
            Position.created_at,
            User.name,
        )
        .order_by(Position.created_at.desc())
    )
    if position_id is not None:
        stmt = stmt.where(Position.id == position_id)

    rows = (await db.execute(stmt)).all()
    return [
        PositionSummaryResponse(
            id=row.id,
            job_title=row.job_title,
            hiring_company=row.hiring_company,
            created_at=row.created_at,
            created_by_name=row.created_by_name,
            candidate_count=int(row.candidate_count or 0),
            ready_count=int(row.ready_count or 0),
        )
        for row in rows
    ]


@router.get("", response_model=list[PositionSummaryResponse])
async def list_positions(
    _user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[PositionSummaryResponse]:
    return await _fetch_position_summaries(db)


@router.post("", response_model=PositionSummaryResponse, status_code=status.HTTP_201_CREATED)
async def create_position(
    payload: CreatePositionRequest,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> PositionSummaryResponse:
    position = Position(
        created_by=user.id,
        job_title=payload.job_title,
        hiring_company=payload.hiring_company,
    )
    db.add(position)
    await db.commit()
    await db.refresh(position)
    return PositionSummaryResponse(
        id=position.id,
        job_title=position.job_title,
        hiring_company=position.hiring_company,
        created_at=position.created_at,
        created_by_name=user.name,
        candidate_count=0,
        ready_count=0,
    )


@router.get("/{position_id}", response_model=PositionDetailResponse)
async def get_position(
    position_id: uuid.UUID,
    _user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> PositionDetailResponse:
    stmt = (
        select(Position)
        .where(Position.id == position_id)
        .options(
            selectinload(Position.creator),
            selectinload(Position.candidates)
            .selectinload(Candidate.report)
            .selectinload(Report.template),
            selectinload(Position.candidates)
            .selectinload(Candidate.report)
            .selectinload(Report.generator),
        )
    )
    position = await db.scalar(stmt)
    if position is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Position not found.")

    active_version = await db.scalar(
        select(Template.version_number).where(Template.status == "active")
    )
    summary = _to_summary(position)
    return PositionDetailResponse(
        **summary.model_dump(),
        active_template_version=active_version or 0,
        candidates=_to_candidate_rows(position.candidates),
    )


@router.patch("/{position_id}", response_model=PositionSummaryResponse)
async def update_position(
    position_id: uuid.UUID,
    payload: UpdatePositionRequest,
    _user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> PositionSummaryResponse:
    position = await db.get(Position, position_id)
    if position is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Position not found.")

    if payload.job_title is not None:
        position.job_title = payload.job_title
    if payload.hiring_company is not None:
        position.hiring_company = payload.hiring_company

    await db.commit()
    summaries = await _fetch_position_summaries(db, position_id=position_id)
    if not summaries:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Position not found.")
    return summaries[0]


@router.delete("/{position_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_position(
    position_id: uuid.UUID,
    manager: Annotated[User, Depends(require_manager)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    delete_prefix: Annotated[BlobPrefixDeleter, Depends(delete_blob_prefix_dependency)],
) -> Response:
    position = await db.get(Position, position_id)
    if position is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Position not found.")
    actor_role = manager.role

    deleted_candidates = int(
        (
            await db.scalar(
                select(func.count(Candidate.id)).where(Candidate.position_id == position_id)
            )
        )
        or 0
    )
    deleted_reports = int(
        (
            await db.scalar(
                select(func.count(Report.id))
                .join(Candidate, Report.candidate_id == Candidate.id)
                .where(Candidate.position_id == position_id)
            )
        )
        or 0
    )

    await db.delete(position)
    await db.commit()
    deleted_blobs = 0
    try:
        prefix_count = await retry_blob_delete(lambda: delete_prefix(f"positions/{position_id}/"))
        if isinstance(prefix_count, int):
            deleted_blobs = prefix_count
    except Exception as exc:
        logger.error(
            "position_blob_prefix_cleanup_failed position_id=%s error_type=%s",
            position_id,
            type(exc).__name__,
        )

    logger.info(
        "position_deleted",
        extra={
            "fields": {
                "event": "position_deleted",
                "position_id": str(position_id),
                "actor_role": actor_role,
                "deleted_candidates": deleted_candidates,
                "deleted_reports": deleted_reports,
                "deleted_blobs": deleted_blobs,
            }
        },
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
