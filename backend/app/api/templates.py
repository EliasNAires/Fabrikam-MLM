import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.adapters.ai import AIClient, create_ai_client
from app.adapters.blob import delete_blob, upload_blob
from app.adapters.db import get_db_session
from app.api.deps import get_current_user, require_manager
from app.config import Settings, get_settings
from app.models import Report, Template, User
from app.services.docx_outline import TemplateParseError
from app.services.templates import (
    ConfirmFieldInput,
    ConfirmTemplateInput,
    DraftExpiredError,
    DraftForbiddenError,
    DraftNotFoundError,
    DraftStore,
    FieldKind,
    FieldLock,
    MatchKind,
    MissingRule,
    TemplateValidationError,
    finalize_template_schema,
    parse_and_match_template,
)

router = APIRouter(prefix="/api/templates", tags=["templates"])

DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

BlobUploader = Callable[[str, bytes, str | None], Awaitable[None]]
BlobDeleter = Callable[[str], Awaitable[None]]

_draft_store = DraftStore()


def get_draft_store() -> DraftStore:
    return _draft_store


def get_ai_client_dependency(
    settings: Annotated[Settings, Depends(get_settings)],
) -> AIClient:
    return create_ai_client(settings)


def upload_blob_dependency(
    settings: Annotated[Settings, Depends(get_settings)],
) -> BlobUploader:
    async def _upload(path: str, data: bytes, content_type: str | None = None) -> None:
        await upload_blob(settings, path, data, content_type=content_type)

    return _upload


def delete_blob_dependency(
    settings: Annotated[Settings, Depends(get_settings)],
) -> BlobDeleter:
    async def _delete(path: str) -> None:
        await delete_blob(settings, path)

    return _delete


class TemplateVersionResponse(BaseModel):
    id: uuid.UUID
    version_number: int
    status: Literal["active", "archived"]
    file_name: str
    field_count: int
    report_count: int
    uploaded_by_name: str
    created_at: datetime


class DraftFieldResponse(BaseModel):
    key: str
    label: str
    kind: FieldKind
    kind_label: str
    section: str | None
    lock: FieldLock
    matched_key: str | None
    match_kind: MatchKind
    rule: MissingRule
    placeholder: str | None = None
    target_count: int = Field(ge=1)


class DraftInstructionResponse(BaseModel):
    id: str
    text: str
    anchors: list[str]


class ActiveFieldOptionResponse(BaseModel):
    key: str
    label: str
    rule: MissingRule


class TemplateDraftResponse(BaseModel):
    draft_id: str
    version_number: int
    file_name: str
    active_version_number: int
    date_format: str | None
    instructions: list[DraftInstructionResponse]
    fields: list[DraftFieldResponse]
    active_fields: list[ActiveFieldOptionResponse]
    dropped_labels: list[str]


class ConfirmFieldPayload(BaseModel):
    key: str
    matched_key: str | None = None
    rule: MissingRule


class ConfirmTemplateRequest(BaseModel):
    fields: list[ConfirmFieldPayload]
    instruction_ids: list[str] = Field(default_factory=list)


def _to_version_response(
    template: Template,
    *,
    report_count: int,
    uploaded_by_name: str | None = None,
) -> TemplateVersionResponse:
    fields = template.schema.get("fields", []) if isinstance(template.schema, dict) else []
    return TemplateVersionResponse(
        id=template.id,
        version_number=template.version_number,
        status=template.status,  # type: ignore[arg-type]
        file_name=template.file_name,
        field_count=len(fields),
        report_count=report_count,
        uploaded_by_name=uploaded_by_name or template.uploader.name,
        created_at=template.created_at,
    )


def _raise_for_draft_error(exc: Exception) -> None:
    if isinstance(exc, DraftForbiddenError):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if isinstance(exc, DraftExpiredError):
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc)) from exc
    if isinstance(exc, DraftNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    raise exc


@router.get("", response_model=list[TemplateVersionResponse])
async def list_templates(
    _user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[TemplateVersionResponse]:
    templates_stmt = (
        select(Template)
        .options(selectinload(Template.uploader))
        .order_by(Template.version_number.desc())
    )
    templates = list((await db.scalars(templates_stmt)).all())

    counts_stmt = select(Report.template_id, func.count(Report.id)).group_by(Report.template_id)
    counts_result = await db.execute(counts_stmt)
    report_counts: dict[uuid.UUID, int] = {
        template_id: int(count) for template_id, count in counts_result.all()
    }

    return [
        _to_version_response(t, report_count=report_counts.get(t.id, 0))
        for t in templates
    ]


@router.post("/upload", response_model=TemplateDraftResponse)
async def upload_template(
    manager: Annotated[User, Depends(require_manager)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    draft_store: Annotated[DraftStore, Depends(get_draft_store)],
    ai_client: Annotated[AIClient, Depends(get_ai_client_dependency)],
    file: UploadFile = File(...),
) -> TemplateDraftResponse:
    docx_bytes = await file.read()
    file_name = (file.filename or "template.docx").strip() or "template.docx"

    active_template = await db.scalar(select(Template).where(Template.status == "active"))
    max_version = await db.scalar(select(func.max(Template.version_number)))
    next_version = (max_version or 0) + 1
    active_version_number = active_template.version_number if active_template is not None else 0

    try:
        parsed = await parse_and_match_template(
            docx_bytes=docx_bytes,
            file_name=file_name,
            active_schema=active_template.schema if active_template is not None else None,
            ai_client=ai_client,
        )
    except TemplateParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": exc.code, "message": exc.message},
        ) from exc

    draft_id = draft_store.put(
        docx_bytes=docx_bytes,
        file_name=file_name,
        version_number=next_version,
        active_version_number=active_version_number,
        uploaded_by=manager.id,
        parsed=parsed,
    )

    return TemplateDraftResponse(
        draft_id=draft_id,
        version_number=next_version,
        file_name=file_name,
        active_version_number=active_version_number,
        date_format=parsed.date_format,
        instructions=[
            DraftInstructionResponse(
                id=inst.id,
                text=inst.text,
                anchors=list(inst.anchors),
            )
            for inst in parsed.instructions
        ],
        fields=[
            DraftFieldResponse(
                key=f.key,
                label=f.label,
                kind=f.kind,
                kind_label=f.kind_label,
                section=f.section,
                lock=f.lock,
                matched_key=f.matched_key,
                match_kind=f.match_kind,
                rule=f.rule,
                placeholder=f.placeholder,
                target_count=f.target_count,
            )
            for f in parsed.fields
        ],
        active_fields=[
            ActiveFieldOptionResponse(key=opt.key, label=opt.label, rule=opt.rule)
            for opt in parsed.active_fields
        ],
        dropped_labels=list(parsed.dropped_labels),
    )


@router.delete("/drafts/{draft_id}", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_template_draft(
    draft_id: str,
    manager: Annotated[User, Depends(require_manager)],
    draft_store: Annotated[DraftStore, Depends(get_draft_store)],
) -> Response:
    try:
        draft_store.delete(draft_id, owner_id=manager.id)
    except (DraftForbiddenError, DraftExpiredError, DraftNotFoundError) as exc:
        _raise_for_draft_error(exc)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/drafts/{draft_id}/confirm",
    response_model=TemplateVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def confirm_template_draft(
    draft_id: str,
    payload: ConfirmTemplateRequest,
    manager: Annotated[User, Depends(require_manager)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    draft_store: Annotated[DraftStore, Depends(get_draft_store)],
    upload_blob_fn: Annotated[BlobUploader, Depends(upload_blob_dependency)],
    delete_blob_fn: Annotated[BlobDeleter, Depends(delete_blob_dependency)],
) -> TemplateVersionResponse:
    try:
        stored = draft_store.get(draft_id, owner_id=manager.id)
    except (DraftForbiddenError, DraftExpiredError, DraftNotFoundError) as exc:
        _raise_for_draft_error(exc)
        raise AssertionError("unreachable")

    try:
        final_schema = finalize_template_schema(
            draft=stored.parsed,
            confirmation=ConfirmTemplateInput(
                fields=[
                    ConfirmFieldInput(
                        key=item.key,
                        matched_key=item.matched_key,
                        rule=item.rule,
                    )
                    for item in payload.fields
                ],
                instruction_ids=payload.instruction_ids,
            ),
        )
    except TemplateValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    template_id = uuid.uuid4()
    blob_path = f"templates/{template_id}.docx"

    # Upload to Blob Storage BEFORE committing PostgreSQL (clean up blob if DB fails)
    await upload_blob_fn(blob_path, stored.docx_bytes, DOCX_CONTENT_TYPE)

    try:
        await db.execute(
            update(Template).where(Template.status == "active").values(status="archived")
        )
        await db.flush()

        max_version = await db.scalar(select(func.max(Template.version_number)))
        next_version = (max_version or 0) + 1

        new_template = Template(
            id=template_id,
            uploaded_by=manager.id,
            version_number=next_version,
            status="active",
            file_name=stored.file_name,
            schema=final_schema,
            docx_file_path=blob_path,
        )
        db.add(new_template)
        await db.commit()
        await db.refresh(new_template)
    except Exception:
        await db.rollback()
        try:
            await delete_blob_fn(blob_path)
        except Exception:
            pass
        raise

    draft_store.evict(draft_id)
    return _to_version_response(
        new_template,
        report_count=0,
        uploaded_by_name=manager.name,
    )


@router.post("/{template_id}/reactivate", response_model=TemplateVersionResponse)
async def reactivate_template(
    template_id: uuid.UUID,
    _manager: Annotated[User, Depends(require_manager)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TemplateVersionResponse:
    stmt = (
        select(Template)
        .where(Template.id == template_id)
        .options(selectinload(Template.uploader))
    )
    target = await db.scalar(stmt)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found.")

    if target.status != "active":
        await db.execute(
            update(Template)
            .where(Template.status == "active", Template.id != target.id)
            .values(status="archived")
        )
        await db.flush()
        target.status = "active"
        await db.commit()
        await db.refresh(target)

    report_count = await db.scalar(
        select(func.count(Report.id)).where(Report.template_id == target.id)
    )
    return _to_version_response(target, report_count=int(report_count or 0))
