from fastapi import UploadFile, status
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.services.pdf_ingestion import MAX_BATCH_FILES, MAX_PDF_BYTES

MAX_SINGLE_UPLOAD_BYTES = MAX_PDF_BYTES  # 10 MB per uploaded file (PDF or .docx)
MULTIPART_OVERHEAD_BYTES = 1 * 1024 * 1024  # 1 MB allowance for multipart headers/fields
MAX_SINGLE_REQUEST_BYTES = MAX_SINGLE_UPLOAD_BYTES + MULTIPART_OVERHEAD_BYTES
MAX_BATCH_REQUEST_BYTES = MAX_BATCH_FILES * MAX_SINGLE_UPLOAD_BYTES + MULTIPART_OVERHEAD_BYTES


def _request_limit_for_path(method: str, path: str) -> int | None:
    if method != "POST":
        return None
    if path == "/api/templates/upload":
        return MAX_SINGLE_REQUEST_BYTES
    if path.startswith("/api/positions/") and path.endswith("/cv"):
        return MAX_SINGLE_REQUEST_BYTES
    if path.startswith("/api/positions/") and path.endswith("/candidates/upload"):
        return MAX_BATCH_REQUEST_BYTES
    return None


async def read_upload_bounded(upload: UploadFile, max_bytes: int) -> bytes:
    """Read at most max_bytes + 1 bytes from an UploadFile without buffering unbounded bodies."""
    return await upload.read(max_bytes + 1)


class ContentLengthLimitMiddleware:
    """Reject obviously oversized upload requests via Content-Length before buffering the body."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit = _request_limit_for_path(
            str(scope.get("method", "")).upper(),
            str(scope.get("path", "")),
        )
        if limit is not None:
            raw_length: bytes | None = None
            for name, value in scope.get("headers", ()):
                if name.lower() == b"content-length":
                    raw_length = value
                    break
            if raw_length is not None:
                try:
                    content_length = int(raw_length)
                except ValueError:
                    content_length = -1
                if content_length > limit:
                    max_mb = max(1, (limit - MULTIPART_OVERHEAD_BYTES) // (1024 * 1024))
                    response = JSONResponse(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        content={"detail": f"Upload exceeds the {max_mb} MB size limit."},
                    )
                    await response(scope, receive, send)
                    return

        await self.app(scope, receive, send)
