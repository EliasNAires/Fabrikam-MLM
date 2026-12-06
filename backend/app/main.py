from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.adapters.db import dispose_engine
from app.api.health import router as health_router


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
