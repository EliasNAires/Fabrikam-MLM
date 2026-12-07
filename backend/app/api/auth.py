import logging
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db import get_db_session
from app.api.deps import get_current_user
from app.config import Settings, get_settings
from app.models import User
from app.services.auth import (
    SESSION_COOKIE_NAME,
    SESSION_MAX_AGE_SECONDS,
    create_session_token,
    normalize_email,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])
logger = logging.getLogger(__name__)


class LoginRequest(BaseModel):
    email: str
    password: str


class UserResponse(BaseModel):
    id: uuid.UUID
    email: str
    name: str
    role: Literal["consultant", "manager"]

    @classmethod
    def from_model(cls, user: User) -> "UserResponse":
        return cls(
            id=user.id,
            email=user.email,
            name=user.name,
            role=user.role,  # type: ignore[arg-type]
        )


def _cookie_options(settings: Settings) -> dict[str, object]:
    return {
        "key": SESSION_COOKIE_NAME,
        "path": "/",
        "httponly": True,
        "samesite": "lax",
        "secure": settings.cookie_secure,
    }


@router.post("/login", response_model=UserResponse)
async def login(
    request: Request,
    payload: LoginRequest,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> UserResponse:
    email = normalize_email(payload.email)
    user = await db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(payload.password, user.password_hash):
        logger.warning(
            "auth_denied",
            extra={
                "fields": {
                    "event": "auth_denied",
                    "status_code": 401,
                    "method": request.method,
                    "path": request.url.path,
                    "reason": "invalid_credentials",
                }
            },
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    request.state.user_role = user.role
    token = create_session_token(user.id, secret=settings.session_secret)
    response.set_cookie(
        value=token,
        max_age=SESSION_MAX_AGE_SECONDS,
        **_cookie_options(settings),  # type: ignore[arg-type]
    )
    return UserResponse.from_model(user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
) -> Response:
    response.status_code = status.HTTP_204_NO_CONTENT
    response.delete_cookie(**_cookie_options(settings))  # type: ignore[arg-type]
    return response


@router.get("/me", response_model=UserResponse)
async def me(
    user: Annotated[User, Depends(get_current_user)],
) -> UserResponse:
    return UserResponse.from_model(user)
