from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.adapters.blob import ensure_container_exists
from app.adapters.db import check_db_connection
from app.config import get_settings

router = APIRouter(prefix="/api", tags=["health"])

HealthCheckFn = Callable[[], Awaitable[None]]


class HealthResponse(BaseModel):
    status: Literal["ok", "error"]
    db: Literal["ok", "error"]
    blob: Literal["ok", "error"]


def check_db_dependency() -> HealthCheckFn:
    return check_db_connection


def check_blob_dependency() -> HealthCheckFn:
    async def _check_blob() -> None:
        await ensure_container_exists(get_settings())

    return _check_blob


@router.get(
    "/health",
    response_model=HealthResponse,
    responses={503: {"model": HealthResponse}},
)
async def health_check(
    db_check: HealthCheckFn = Depends(check_db_dependency),
    blob_check: HealthCheckFn = Depends(check_blob_dependency),
) -> HealthResponse | JSONResponse:
    db_status: Literal["ok", "error"] = "ok"
    blob_status: Literal["ok", "error"] = "ok"

    try:
        await db_check()
    except Exception:
        db_status = "error"

    try:
        await blob_check()
    except Exception:
        blob_status = "error"

    overall: Literal["ok", "error"] = (
        "ok" if db_status == "ok" and blob_status == "ok" else "error"
    )
    payload = HealthResponse(status=overall, db=db_status, blob=blob_status)
    if overall != "ok":
        return JSONResponse(status_code=503, content=payload.model_dump())
    return payload
