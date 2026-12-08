import asyncio
import json
import logging
import time
import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

DEFAULT_SSE_HEARTBEAT_SECONDS = 15.0
DEFAULT_REPLAY_TTL_SECONDS = 120.0
DEFAULT_IN_PROGRESS_REPLAY_TTL_SECONDS = 900.0
DEFAULT_MAX_REPLAY_PER_USER = 200
DEFAULT_MAX_SUBSCRIBER_QUEUE_SIZE = 256
_TERMINAL_JOB_KINDS = frozenset({"ready", "flagged", "failed"})

logger = logging.getLogger(__name__)


@dataclass(eq=False)
class _Subscriber:
    user_id: uuid.UUID
    queue: asyncio.Queue[dict[str, Any]]


@dataclass(frozen=True)
class _ReplayEntry:
    expires_at: float
    payload: dict[str, Any]


class PositionEventHub:
    """In-memory per-Position SSE broker (uploader-scoped job events + shared report events)."""

    def __init__(
        self,
        *,
        replay_ttl_seconds: float = DEFAULT_REPLAY_TTL_SECONDS,
        in_progress_ttl_seconds: float = DEFAULT_IN_PROGRESS_REPLAY_TTL_SECONDS,
        max_replay_per_user: int = DEFAULT_MAX_REPLAY_PER_USER,
        max_subscriber_queue_size: int = DEFAULT_MAX_SUBSCRIBER_QUEUE_SIZE,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._subscribers: dict[uuid.UUID, set[_Subscriber]] = {}
        self._replay: dict[tuple[uuid.UUID, uuid.UUID], OrderedDict[str, _ReplayEntry]] = {}
        self._replay_ttl_seconds = replay_ttl_seconds
        self._in_progress_ttl_seconds = in_progress_ttl_seconds
        self._max_replay_per_user = max_replay_per_user
        self._max_subscriber_queue_size = max(1, max_subscriber_queue_size)
        self._clock = clock

    def _enqueue_subscriber_event(self, sub: _Subscriber, payload: dict[str, Any]) -> None:
        try:
            sub.queue.put_nowait(payload)
        except asyncio.QueueFull:
            try:
                sub.queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                sub.queue.put_nowait(payload)
            except asyncio.QueueFull:
                pass
            logger.warning(
                "sse_subscriber_queue_overflow maxsize=%d",
                sub.queue.maxsize,
            )

    def _prune_replay(
        self,
        key: tuple[uuid.UUID, uuid.UUID],
        now: float,
    ) -> OrderedDict[str, _ReplayEntry] | None:
        bucket = self._replay.get(key)
        if not bucket:
            return None
        expired_ids = [cid for cid, entry in bucket.items() if entry.expires_at <= now]
        for cid in expired_ids:
            bucket.pop(cid, None)
        if not bucket:
            self._replay.pop(key, None)
            return None
        return bucket

    @asynccontextmanager
    async def subscribe(
        self,
        position_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        sub = _Subscriber(
            user_id=user_id,
            queue=asyncio.Queue(maxsize=self._max_subscriber_queue_size),
        )
        replay_bucket = self._prune_replay((position_id, user_id), self._clock())
        if replay_bucket:
            for entry in replay_bucket.values():
                self._enqueue_subscriber_event(sub, entry.payload)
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

        now = self._clock()
        ttl = (
            self._replay_ttl_seconds
            if job.get("kind") in _TERMINAL_JOB_KINDS
            else self._in_progress_ttl_seconds
        )
        key = (position_id, uploader_user_id)
        replay_bucket = self._prune_replay(key, now)
        if replay_bucket is None:
            replay_bucket = OrderedDict()
            self._replay[key] = replay_bucket
        replay_bucket[client_id] = _ReplayEntry(expires_at=now + ttl, payload=payload)
        replay_bucket.move_to_end(client_id)
        while len(replay_bucket) > self._max_replay_per_user:
            replay_bucket.popitem(last=False)

        for sub in list(self._subscribers.get(position_id, ())):
            if sub.user_id == uploader_user_id:
                self._enqueue_subscriber_event(sub, payload)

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
            self._enqueue_subscriber_event(sub, payload)


async def stream_position_sse(
    *,
    hub: PositionEventHub,
    position_id: uuid.UUID,
    user_id: uuid.UUID,
    heartbeat_seconds: float = DEFAULT_SSE_HEARTBEAT_SECONDS,
    max_frames: int | None = None,
    is_session_valid: Callable[[], bool] | None = None,
) -> AsyncIterator[str]:
    """Yield SSE frames, initial job replay + sync marker, and periodic ': ping' heartbeats."""
    emitted = 0
    async with hub.subscribe(position_id, user_id) as queue:
        # Drain the synchronous replay snapshot before the first yield so every replayed
        # job arrives strictly before {"type": "sync"} and live events arrive after.
        initial_replay = [queue.get_nowait() for _ in range(queue.qsize())]
        yield ": connected\n\n"
        for replayed in initial_replay:
            yield f"data: {json.dumps(replayed)}\n\n"
        yield f"data: {json.dumps({'type': 'sync'})}\n\n"
        emitted += 1
        while max_frames is None or emitted < max_frames:
            try:
                event: dict[str, Any] | None = await asyncio.wait_for(
                    queue.get(), timeout=heartbeat_seconds
                )
            except TimeoutError:
                event = None
            if is_session_valid is not None and not is_session_valid():
                break
            yield f"data: {json.dumps(event)}\n\n" if event is not None else ": ping\n\n"
            emitted += 1
