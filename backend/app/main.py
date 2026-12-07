from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.adapters.db import dispose_engine
from app.api.auth import router as auth_router
from app.api.health import router as health_router
from app.api.positions import router as positions_router
from app.api.templates import router as templates_router


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    yield
    await dispose_engine()


app = FastAPI(
    title="Fabrikam Candidate Report Generator API",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(health_router)
app.include_router(auth_router)
app.include_router(positions_router)
app.include_router(templates_router)
