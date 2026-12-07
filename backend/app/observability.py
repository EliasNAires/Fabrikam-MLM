import contextvars
import json
import logging
import sys
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, TextIO

from fastapi import FastAPI

from app.config import Settings

logger = logging.getLogger("app.http")

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_id", default=None
)

_SKIPPED_HTTP_PATHS = frozenset({"/api/health"})
_RESERVED_JSON_KEYS = frozenset({"timestamp", "level", "logger", "message", "exception"})
_telemetry_configured = False


class JsonLogFormatter(logging.Formatter):
    """Formats log records as single-line JSON for stdout / Azure Log Analytics."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        req_id = request_id_var.get()
        if req_id is not None:
            payload["request_id"] = req_id

        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            for key, value in fields.items():
                if key not in _RESERVED_JSON_KEYS:
                    payload[key] = value

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, default=str, ensure_ascii=False)


def configure_logging(
    *,
    stream: TextIO | None = None,
    level: int = logging.INFO,
) -> logging.Handler:
    """Configure Python's root logger to emit structured JSON lines to stdout."""
    root = logging.getLogger()
    root.setLevel(level)

    # Remove previously attached JSON handlers without disturbing pytest's LogCaptureHandler.
    for existing in list(root.handlers):
        if getattr(existing, "_fabrikam_json_handler", False) or (
            isinstance(existing, logging.StreamHandler)
            and type(existing).__name__ != "LogCaptureHandler"
            and stream is None
        ):
            root.removeHandler(existing)

    handler = logging.StreamHandler(stream if stream is not None else sys.stdout)
    handler.setLevel(level)
    handler.setFormatter(JsonLogFormatter())
    handler._fabrikam_json_handler = True  # type: ignore[attr-defined]
    root.addHandler(handler)

    # Prevent verbose third-party HTTP loggers from emitting request headers or tokens.
    logging.getLogger("azure.core.pipeline.policies.http_logging_policy").setLevel(
        logging.WARNING
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return handler


def _load_configure_azure_monitor() -> Callable[..., Any]:
    from azure.monitor.opentelemetry import configure_azure_monitor

    return configure_azure_monitor


def _instrument_fastapi_app(app: FastAPI) -> None:
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

    FastAPIInstrumentor.instrument_app(app)


def configure_telemetry(app: FastAPI, settings: Settings) -> bool:
    """Wire Azure Monitor OpenTelemetry when APPLICATIONINSIGHTS_CONNECTION_STRING is set."""
    global _telemetry_configured
    conn_str = settings.applicationinsights_connection_string.strip()
    if not conn_str:
        return False
    if _telemetry_configured:
        return True

    configure_azure_monitor = _load_configure_azure_monitor()
    configure_azure_monitor(connection_string=conn_str)
    _instrument_fastapi_app(app)
    _telemetry_configured = True
    return True


def log_auth_denied(
    target_logger: logging.Logger,
    *,
    status_code: int,
    method: str,
    path: str,
    reason: str,
    user_role: str | None = None,
) -> None:
    """Emit a PII-free structured auth failure audit event (401/403)."""
    fields: dict[str, Any] = {
        "event": "auth_denied",
        "status_code": status_code,
        "method": method,
        "path": path,
        "reason": reason,
    }
    if user_role is not None:
        fields["user_role"] = user_role
    target_logger.warning("auth_denied", extra={"fields": fields})


def _sanitize_request_id(raw_value: str | None) -> str:
    if raw_value:
        cleaned = "".join(ch for ch in raw_value.strip() if ch.isalnum() or ch in "-_")
        if cleaned:
            return cleaned[:64]
    return uuid.uuid4().hex[:16]


class RequestLoggingMiddleware:
    """Pure ASGI HTTP request logger (preserves unbuffered SSE streaming)."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        if path in _SKIPPED_HTTP_PATHS:
            await self.app(scope, receive, send)
            return

        method: str = scope.get("method", "UNKNOWN")
        raw_req_id: str | None = None
        for header_name, header_val in scope.get("headers", ()):
            if header_name.lower() == b"x-request-id":
                raw_req_id = header_val.decode("latin-1", errors="ignore")
                break
        req_id = _sanitize_request_id(raw_req_id)

        state = scope.setdefault("state", {})
        state["request_id"] = req_id
        state.setdefault("user_role", "anonymous")

        token = request_id_var.set(req_id)
        started_at = time.monotonic()
        status_code = 500

        async def send_wrapper(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 500))
                headers = list(message.get("headers", ()))
                if not any(name.lower() == b"x-request-id" for name, _ in headers):
                    headers.append((b"x-request-id", req_id.encode("ascii")))
                    message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = int((time.monotonic() - started_at) * 1000)
            user_role = str(scope.get("state", {}).get("user_role") or "anonymous")
            logger.info(
                "http_request",
                extra={
                    "fields": {
                        "event": "http_request",
                        "request_id": req_id,
                        "method": method,
                        "path": path,
                        "status_code": status_code,
                        "duration_ms": duration_ms,
                        "user_role": user_role,
                    }
                },
            )
            request_id_var.reset(token)
