import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.adapters.ai import AIClient, create_ai_client
from app.adapters.blob import delete_blob, download_blob, upload_blob
from app.adapters.db import get_db_session
from app.api.deps import get_current_user, require_manager
from app.api.upload_limits import MAX_SINGLE_UPLOAD_BYTES, read_upload_bounded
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
    InstructionType,
    MatchKind,
    MissingRule,
    ParsedTemplateDraft,
    RevisionFieldInput,
    RevisionInstructionInput,
    TemplateRevisionInput,
    TemplateValidationError,
    build_template_revision_schema,
    finalize_template_schema,
    normalize_stored_instruction,
    parse_and_match_template,
    rebase_draft_against_active,
)
from app.services.zip_export import content_disposition_attachment

router = APIRouter(prefix="/api/templates", tags=["templates"])

DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

BlobUploader = Callable[[str, bytes, str | None], Awaitable[None]]
BlobDownloader = Callable[[str], Awaitable[bytes]]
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


def download_blob_dependency(
    settings: Annotated[Settings, Depends(get_settings)],
) -> BlobDownloader:
    async def _download(path: str) -> bytes:
        return await download_blob(settings, path)

    return _download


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
    created_by_email: str
    derived_from_version: int | None = None
    created_at: datetime


class InstructionScopeResponse(BaseModel):
    section_key: str | None = None
    field_key: str | None = None
    label: str | None = None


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
    type: InstructionType
    scope: InstructionScopeResponse
    text: str
    anchors: list[str]
    dismissed: bool = False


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


class EditFieldResponse(BaseModel):
    key: str
    label: str
    kind: FieldKind
    kind_label: str
    section: str | None
    lock: FieldLock
    rule: MissingRule
    placeholder: str | None = None
    target_count: int = Field(ge=1)
    dismissed: bool = False


class TemplateEditSchemaResponse(BaseModel):
    template_id: uuid.UUID
    version_number: int
    next_version_number: int
    file_name: str
    date_format_detected: str | None
    date_format: str | None
    fields: list[EditFieldResponse]
    instructions: list[DraftInstructionResponse]


class ConfirmFieldPayload(BaseModel):
    key: str
    matched_key: str | None = None
    rule: MissingRule


class ConfirmTemplateRequest(BaseModel):
    fields: list[ConfirmFieldPayload]
    instruction_ids: list[str] = Field(default_factory=list)
    date_format: str | None = None


class RevisionFieldPayload(BaseModel):
    key: str
    rule: MissingRule
    dismissed: bool = False


class RevisionInstructionPayload(BaseModel):
    id: str
    dismissed: bool = False


class CreateTemplateRevisionRequest(BaseModel):
    fields: list[RevisionFieldPayload]
    instructions: list[RevisionInstructionPayload] = Field(default_factory=list)
    date_format: str | None = None


def _to_version_response(
    template: Template,
    *,
    report_count: int,
    uploaded_by_name: str | None = None,
    created_by_email: str | None = None,
    derived_from_version: int | None = None,
) -> TemplateVersionResponse:
    fields = template.schema.get("fields", []) if isinstance(template.schema, dict) else []
    active_field_count = sum(
        1 for f in fields if isinstance(f, dict) and not f.get("dismissed")
    )
    return TemplateVersionResponse(
        id=template.id,
        version_number=template.version_number,
        status=template.status,  # type: ignore[arg-type]
        file_name=template.file_name,
        field_count=active_field_count,
        report_count=report_count,
        uploaded_by_name=uploaded_by_name or template.uploader.name,
        created_by_email=created_by_email or template.uploader.email,
        derived_from_version=derived_from_version,
        created_at=template.created_at,
    )


def _to_draft_response(
    *,
    draft_id: str,
    version_number: int,
    file_name: str,
    active_version_number: int,
    parsed: ParsedTemplateDraft,
) -> TemplateDraftResponse:
    return TemplateDraftResponse(
        draft_id=draft_id,
        version_number=version_number,
        file_name=file_name,
        active_version_number=active_version_number,
        date_format=parsed.date_format,
        instructions=[
            DraftInstructionResponse(
                id=inst.id,
                type=inst.type,
                scope=InstructionScopeResponse(
                    section_key=inst.scope.section_key,
                    field_key=inst.scope.field_key,
                    label=inst.scope.label,
                ),
                text=inst.text,
                anchors=list(inst.anchors),
                dismissed=inst.dismissed,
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


def _versioned_docx_filename(file_name: str, version_number: int) -> str:
    cleaned = file_name.strip() or "template.docx"
    stem = cleaned[:-5] if cleaned.lower().endswith(".docx") else cleaned
    return f"{stem} (v{version_number}).docx"


def _raise_for_draft_error(exc: Exception) -> None:
    if isinstance(exc, DraftForbiddenError):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if isinstance(exc, DraftExpiredError):
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc)) from exc
    if isinstance(exc, DraftNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    raise exc


async def _raise_active_version_conflict(
    db: AsyncSession,
    *,
    code: str = "active_version_changed",
    message: str | None = None,
) -> None:
    current_active = await db.scalar(select(Template).where(Template.status == "active"))
    active_ver = current_active.version_number if current_active is not None else 0
    detail_message = message or (
        f"v{active_ver} became active while you were reviewing. Nothing was saved."
    )
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": code,
            "active_version_number": active_ver,
            "message": detail_message,
        },
    )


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
    versions_by_id: dict[uuid.UUID, int] = {t.id: t.version_number for t in templates}

    return [
        _to_version_response(
            t,
            report_count=report_counts.get(t.id, 0),
            derived_from_version=(
                versions_by_id.get(t.derived_from_id) if t.derived_from_id is not None else None
            ),
        )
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
    docx_bytes = await read_upload_bounded(file, MAX_SINGLE_UPLOAD_BYTES)
    if len(docx_bytes) > MAX_SINGLE_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Template file exceeds the 10 MB size limit.",
        )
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
        base_active_id=active_template.id if active_template is not None else None,
    )

    return _to_draft_response(
        draft_id=draft_id,
        version_number=next_version,
        file_name=file_name,
        active_version_number=active_version_number,
        parsed=parsed,
    )


@router.post("/drafts/{draft_id}/rebase", response_model=TemplateDraftResponse)
async def rebase_template_draft(
    draft_id: str,
    manager: Annotated[User, Depends(require_manager)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    draft_store: Annotated[DraftStore, Depends(get_draft_store)],
    ai_client: Annotated[AIClient, Depends(get_ai_client_dependency)],
) -> TemplateDraftResponse:
    try:
        stored = draft_store.get(draft_id, owner_id=manager.id)
    except (DraftForbiddenError, DraftExpiredError, DraftNotFoundError) as exc:
        _raise_for_draft_error(exc)
        raise AssertionError("unreachable")

    active_template = await db.scalar(select(Template).where(Template.status == "active"))
    max_version = await db.scalar(select(func.max(Template.version_number)))
    next_version = (max_version or 0) + 1
    active_version_number = active_template.version_number if active_template is not None else 0

    rebased_parsed = await rebase_draft_against_active(
        parsed=stored.parsed,
        active_schema=active_template.schema if active_template is not None else None,
        ai_client=ai_client,
    )

    new_draft_id = draft_store.put(
        docx_bytes=stored.docx_bytes,
        file_name=stored.file_name,
        version_number=next_version,
        active_version_number=active_version_number,
        uploaded_by=manager.id,
        parsed=rebased_parsed,
        base_active_id=active_template.id if active_template is not None else None,
    )
    draft_store.evict(draft_id)

    return _to_draft_response(
        draft_id=new_draft_id,
        version_number=next_version,
        file_name=stored.file_name,
        active_version_number=active_version_number,
        parsed=rebased_parsed,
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

    current_active = await db.scalar(select(Template).where(Template.status == "active"))
    current_active_id = current_active.id if current_active is not None else None
    if current_active_id != stored.base_active_id:
        await _raise_active_version_conflict(db)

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
                date_format=payload.date_format,
                date_format_set="date_format" in payload.model_fields_set,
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
        if stored.base_active_id is not None:
            demote = await db.execute(
                update(Template)
                .where(Template.id == stored.base_active_id, Template.status == "active")
                .values(status="archived")
            )
            if (demote.rowcount or 0) != 1:
                await db.rollback()
                try:
                    await delete_blob_fn(blob_path)
                except Exception:
                    pass
                await _raise_active_version_conflict(db)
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
    except HTTPException:
        raise
    except IntegrityError as exc:
        await db.rollback()
        try:
            await delete_blob_fn(blob_path)
        except Exception:
            pass
        await _raise_active_version_conflict(db)
        raise AssertionError("unreachable") from exc
    except Exception:
        await db.rollback()
        try:
            await delete_blob_fn(blob_path)
        except Exception:
            pass
        raise

    await db.refresh(new_template)
    draft_store.evict(draft_id)
    return _to_version_response(
        new_template,
        report_count=0,
        uploaded_by_name=manager.name,
        created_by_email=manager.email,
        derived_from_version=None,
    )


@router.get("/{template_id}/file")
async def download_template_file(
    template_id: uuid.UUID,
    _manager: Annotated[User, Depends(require_manager)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    download_blob_fn: Annotated[BlobDownloader, Depends(download_blob_dependency)],
) -> Response:
    template = await db.get(Template, template_id)
    if template is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found.")

    try:
        docx_bytes = await download_blob_fn(template.docx_file_path)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Template file not found in storage.",
        ) from exc

    download_name = _versioned_docx_filename(template.file_name, template.version_number)
    return Response(
        content=docx_bytes,
        media_type=DOCX_CONTENT_TYPE,
        headers={"Content-Disposition": content_disposition_attachment(download_name)},
    )


@router.get("/{template_id}/schema", response_model=TemplateEditSchemaResponse)
async def get_template_edit_schema(
    template_id: uuid.UUID,
    _manager: Annotated[User, Depends(require_manager)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TemplateEditSchemaResponse:
    template = await db.get(Template, template_id)
    if template is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found.")

    if template.status != "active":
        await _raise_active_version_conflict(
            db,
            code="not_active",
            message="Only the active template can be edited.",
        )

    max_version = await db.scalar(select(func.max(Template.version_number)))
    next_version = (max_version or template.version_number) + 1
    schema = template.schema if isinstance(template.schema, dict) else {}

    edit_fields: list[EditFieldResponse] = []
    for raw in schema.get("fields") or []:
        if not isinstance(raw, dict):
            continue
        raw_lock = raw.get("lock")
        lock: FieldLock = raw_lock if raw_lock in ("contact", "manual") else None
        raw_kind = raw.get("kind")
        kind: FieldKind = (
            raw_kind
            if raw_kind in ("single", "list", "section_list", "section_nested")
            else "single"
        )
        policy = str(raw.get("missing_policy") or "leave_blank")
        rule: MissingRule = (
            "remove_line" if lock is None and policy == "remove_line" else "leave_blank"
        )
        targets = [t for t in (raw.get("targets") or []) if isinstance(t, dict)]
        placeholder = next(
            (t.get("placeholder") for t in targets if isinstance(t.get("placeholder"), str)),
            None,
        )
        edit_fields.append(
            EditFieldResponse(
                key=str(raw.get("key") or ""),
                label=str(raw.get("label") or ""),
                kind=kind,
                kind_label=str(raw.get("kind_label") or "Single value"),
                section=raw.get("section") if isinstance(raw.get("section"), str) else None,
                lock=lock,
                rule=rule,
                placeholder=placeholder,
                target_count=max(1, len(targets)),
                dismissed=bool(raw.get("dismissed", False)),
            )
        )

    edit_instructions = [
        DraftInstructionResponse(
            id=norm["id"],
            type=norm["type"],
            scope=InstructionScopeResponse(**norm["scope"]),
            text=norm["text"],
            anchors=norm["anchors"],
            dismissed=norm["dismissed"],
        )
        for idx, raw in enumerate(schema.get("instructions") or [], start=1)
        if isinstance(raw, dict)
        for norm in (normalize_stored_instruction(raw, idx),)
    ]

    date_format_detected = (
        schema["date_format_detected"]
        if "date_format_detected" in schema
        else schema.get("date_format")
    )

    return TemplateEditSchemaResponse(
        template_id=template.id,
        version_number=template.version_number,
        next_version_number=next_version,
        file_name=template.file_name,
        date_format_detected=date_format_detected,
        date_format=schema.get("date_format"),
        fields=edit_fields,
        instructions=edit_instructions,
    )


@router.post(
    "/{template_id}/revisions",
    response_model=TemplateVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_template_revision(
    template_id: uuid.UUID,
    payload: CreateTemplateRevisionRequest,
    manager: Annotated[User, Depends(require_manager)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TemplateVersionResponse:
    source = await db.get(Template, template_id)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found.")

    if source.status != "active":
        await _raise_active_version_conflict(db)

    try:
        revised_schema = build_template_revision_schema(
            source_schema=source.schema if isinstance(source.schema, dict) else {},
            revision=TemplateRevisionInput(
                fields=[
                    RevisionFieldInput(key=item.key, rule=item.rule, dismissed=item.dismissed)
                    for item in payload.fields
                ],
                instructions=[
                    RevisionInstructionInput(id=item.id, dismissed=item.dismissed)
                    for item in payload.instructions
                ],
                date_format=payload.date_format,
                date_format_set="date_format" in payload.model_fields_set,
            ),
        )
    except TemplateValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    demote = await db.execute(
        update(Template)
        .where(Template.id == source.id, Template.status == "active")
        .values(status="archived")
    )
    if (demote.rowcount or 0) != 1:
        await db.rollback()
        await _raise_active_version_conflict(db)
    await db.flush()

    max_version = await db.scalar(select(func.max(Template.version_number)))
    next_version = (max_version or 0) + 1

    new_template = Template(
        id=uuid.uuid4(),
        uploaded_by=manager.id,
        version_number=next_version,
        status="active",
        file_name=source.file_name,
        schema=revised_schema,
        docx_file_path=source.docx_file_path,
        derived_from_id=source.id,
    )
    db.add(new_template)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        await _raise_active_version_conflict(db)
        raise AssertionError("unreachable") from exc
    await db.refresh(new_template)

    return _to_version_response(
        new_template,
        report_count=0,
        uploaded_by_name=manager.name,
        created_by_email=manager.email,
        derived_from_version=source.version_number,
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
        .options(selectinload(Template.uploader), selectinload(Template.derived_from))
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
        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            await _raise_active_version_conflict(db)
            raise AssertionError("unreachable") from exc
        await db.refresh(target)

    report_count = await db.scalar(
        select(func.count(Report.id)).where(Report.template_id == target.id)
    )
    derived_from_version = (
        target.derived_from.version_number if target.derived_from is not None else None
    )
    return _to_version_response(
        target,
        report_count=int(report_count or 0),
        derived_from_version=derived_from_version,
    )
