import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

CHARS_PER_TOKEN_ESTIMATE = 4
VISION_TOKENS_PER_PAGE_ESTIMATE = 1200


@dataclass
class TokenLease:
    """Handle for an upfront TPM reservation that can be reconciled after completion."""

    lease_id: int
    timestamp: float
    tokens: int


def estimate_input_tokens(text: str = "", image_count: int = 0) -> int:
    """Conservative input token estimate for upfront TPM bucket reservation."""
    text_tokens = (len(text) + CHARS_PER_TOKEN_ESTIMATE - 1) // CHARS_PER_TOKEN_ESTIMATE
    return max(1, text_tokens + image_count * VISION_TOKENS_PER_PAGE_ESTIMATE)


class SlidingWindowTokenBucket:
    """In-memory 60-second sliding-window TPM pacer with upfront reservation and reconciliation."""

    def __init__(
        self,
        *,
        tpm_limit: int = 10_000,
        window_seconds: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if tpm_limit <= 0:
            raise ValueError("tpm_limit must be positive.")
        self._tpm_limit = tpm_limit
        self._window_seconds = window_seconds
        self._clock = clock
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._entries: list[TokenLease] = []
        self._next_id = 1

    @property
    def tpm_limit(self) -> int:
        return self._tpm_limit

    def _prune_locked(self, now: float) -> None:
        cutoff = now - self._window_seconds
        self._entries = [entry for entry in self._entries if entry.timestamp > cutoff]

    def used_tokens(self) -> int:
        now = self._clock()
        self._prune_locked(now)
        return sum(entry.tokens for entry in self._entries)

    async def acquire(
        self,
        estimated_tokens: int,
        *,
        on_wait: Callable[[], Awaitable[None]] | None = None,
        on_resume: Callable[[], Awaitable[None]] | None = None,
    ) -> TokenLease:
        needed = max(1, estimated_tokens)
        notified_wait = False

        while True:
            wait_seconds: float | None = None
            acquired_lease: TokenLease | None = None
            async with self._lock:
                now = self._clock()
                self._prune_locked(now)
                used = sum(entry.tokens for entry in self._entries)

                # Allow if fits within TPM limit, or if bucket is completely empty (avoid deadlock).
                if used == 0 or used + needed <= self._tpm_limit:
                    acquired_lease = TokenLease(
                        lease_id=self._next_id, timestamp=now, tokens=needed
                    )
                    self._next_id += 1
                    self._entries.append(acquired_lease)
                else:
                    oldest = self._entries[0]
                    wait_seconds = max(0.0, (oldest.timestamp + self._window_seconds) - now)

            if acquired_lease is not None:
                if notified_wait and on_resume is not None:
                    await on_resume()
                return acquired_lease

            if not notified_wait and on_wait is not None:
                notified_wait = True
                await on_wait()

            await self._sleep(wait_seconds if wait_seconds and wait_seconds > 0 else 0.05)

    async def reconcile(self, lease: TokenLease, *, actual_tokens: int) -> None:
        adjusted = max(0, actual_tokens)
        async with self._lock:
            now = self._clock()
            self._prune_locked(now)
            for entry in self._entries:
                if entry.lease_id == lease.lease_id:
                    entry.tokens = adjusted
                    if adjusted == 0:
                        self._entries = [e for e in self._entries if e.lease_id != lease.lease_id]
                    break
