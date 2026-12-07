import logging
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db import get_db_session
from app.config import Settings, get_settings
from app.models import User
from app.services.auth import (
    SESSION_COOKIE_NAME,
    SESSION_MAX_AGE_SECONDS,
    verify_session_token,
)

logger = logging.getLogger(__name__)


def get_session_max_age_seconds() -> int:
    return SESSION_MAX_AGE_SECONDS


async def get_current_user(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> User:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        logger.warning(
            "auth_denied",
            extra={
                "fields": {
                    "event": "auth_denied",
                    "status_code": 401,
                    "method": request.method,
                    "path": request.url.path,
                    "reason": "missing_session_cookie",
                }
            },
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated.",
        )

    user_id = verify_session_token(token, secret=settings.session_secret)
    if user_id is None:
        logger.warning(
            "auth_denied",
            extra={
                "fields": {
                    "event": "auth_denied",
                    "status_code": 401,
                    "method": request.method,
                    "path": request.url.path,
                    "reason": "invalid_session",
                }
            },
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired or invalid.",
        )

    user = await db.get(User, user_id)
    if user is None:
        logger.warning(
            "auth_denied",
            extra={
                "fields": {
                    "event": "auth_denied",
                    "status_code": 401,
                    "method": request.method,
                    "path": request.url.path,
                    "reason": "unknown_user",
                }
            },
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired or invalid.",
        )
    request.state.user_role = user.role
    return user


def get_session_validator(
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    max_age_seconds: Annotated[int, Depends(get_session_max_age_seconds)],
) -> Callable[[], bool]:
    """Return a stateless session validator for long-lived streams (SSE)."""
    token = request.cookies.get(SESSION_COOKIE_NAME)

    def _is_valid() -> bool:
        if not token:
            return False
        return (
            verify_session_token(
                token,
                secret=settings.session_secret,
                max_age_seconds=max_age_seconds,
            )
            == user.id
        )

    return _is_valid


async def require_manager(
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    if user.role != "manager":
        logger.warning(
            "auth_denied",
            extra={
                "fields": {
                    "event": "auth_denied",
                    "status_code": 403,
                    "method": request.method,
                    "path": request.url.path,
                    "user_role": user.role,
                    "reason": "manager_role_required",
                }
            },
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Manager role required.",
        )
    return user
