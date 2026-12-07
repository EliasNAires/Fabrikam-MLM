import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

DEFAULT_SSE_HEARTBEAT_SECONDS = 15.0


@dataclass(eq=False)
class _Subscriber:
    user_id: uuid.UUID
    queue: asyncio.Queue[dict[str, Any]]


class PositionEventHub:
    """In-memory per-Position SSE broker (uploader-scoped job events + shared report events)."""

    def __init__(self) -> None:
        self._subscribers: dict[uuid.UUID, set[_Subscriber]] = {}

    @asynccontextmanager
    async def subscribe(
        self,
        position_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        sub = _Subscriber(user_id=user_id, queue=asyncio.Queue())
        bucket = self._subscribers.setdefault(position_id, set())
        bucket.add(sub)
        try:
            yield sub.queue
        finally:
            bucket.discard(sub)
            if not bucket:
                self._subscribers.pop(position_id, None)

    def publish_job_event(
        self,
        *,
        position_id: uuid.UUID,
        uploader_user_id: uuid.UUID,
        client_id: str,
        job: dict[str, Any],
        candidate_name: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "type": "job",
            "client_id": client_id,
            "job": job,
        }
        if candidate_name:
            payload["candidate_name"] = candidate_name
        for sub in list(self._subscribers.get(position_id, ())):
            if sub.user_id == uploader_user_id:
                sub.queue.put_nowait(payload)

    def publish_report_event(
        self,
        *,
        position_id: uuid.UUID,
        candidate_id: uuid.UUID,
        status: str,
    ) -> None:
        payload = {
            "type": "report",
            "candidate_id": str(candidate_id),
            "status": status,
        }
        for sub in list(self._subscribers.get(position_id, ())):
            sub.queue.put_nowait(payload)


async def stream_position_sse(
    *,
    hub: PositionEventHub,
    position_id: uuid.UUID,
    user_id: uuid.UUID,
    heartbeat_seconds: float = DEFAULT_SSE_HEARTBEAT_SECONDS,
    max_frames: int | None = None,
) -> AsyncIterator[str]:
    """Yield SSE frames and periodic ': ping' heartbeats to keep proxies from timing out."""
    emitted = 0
    async with hub.subscribe(position_id, user_id) as queue:
        # Flush initial comment so upstream headers and stream establish immediately.
        yield ": connected\n\n"
        emitted += 1
        while max_frames is None or emitted < max_frames:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=heartbeat_seconds)
                yield f"data: {json.dumps(event)}\n\n"
            except TimeoutError:
                yield ": ping\n\n"
            emitted += 1
