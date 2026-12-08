from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.adapters.blob import close_blob_client
from app.adapters.db import dispose_engine, get_session_factory
from app.api.auth import router as auth_router
from app.api.candidates import (
    router as candidates_router,
)
from app.api.candidates import (
    start_default_pipeline,
    stop_default_pipeline,
)
from app.api.health import router as health_router
from app.api.positions import router as positions_router
from app.api.templates import router as templates_router
from app.api.upload_limits import ContentLengthLimitMiddleware
from app.config import get_settings
from app.observability import (
    RequestLoggingMiddleware,
    configure_logging,
    configure_telemetry,
)
from app.services.cv_pipeline import recover_stuck_reports

configure_logging()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    configure_telemetry(_app, get_settings())
    await recover_stuck_reports(get_session_factory())
    await start_default_pipeline()
    try:
        yield
    finally:
        await stop_default_pipeline()
        await close_blob_client()
        await dispose_engine()


app = FastAPI(
    title="Fabrikam Candidate Report Generator API",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(ContentLengthLimitMiddleware)
app.add_middleware(RequestLoggingMiddleware)

app.include_router(health_router)
app.include_router(auth_router)
app.include_router(positions_router)
app.include_router(candidates_router)
app.include_router(templates_router)
