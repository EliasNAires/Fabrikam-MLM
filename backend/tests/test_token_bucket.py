import pytest

from app.services.token_bucket import SlidingWindowTokenBucket


class FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += max(seconds, 0.0)


@pytest.mark.asyncio
async def test_reserves_upfront_and_reconciles_actual_usage() -> None:
    clock = FakeClock()
    bucket = SlidingWindowTokenBucket(
        tpm_limit=10_000,
        window_seconds=60.0,
        clock=clock,
        sleep=clock.sleep,
    )

    waited = False

    async def on_wait() -> None:
        nonlocal waited
        waited = True

    lease = await bucket.acquire(6_000, on_wait=on_wait)
    assert waited is False
    assert bucket.used_tokens() == 6_000

    # Reconcile down to actual usage frees room immediately for the next call
    await bucket.reconcile(lease, actual_tokens=2_500)
    assert bucket.used_tokens() == 2_500

    lease2 = await bucket.acquire(7_000, on_wait=on_wait)
    assert waited is False
    assert bucket.used_tokens() == 9_500
    await bucket.reconcile(lease2, actual_tokens=3_000)
    assert bucket.used_tokens() == 5_500


@pytest.mark.asyncio
async def test_waits_for_window_expiry_and_triggers_on_wait_when_full() -> None:
    clock = FakeClock(start=100.0)
    bucket = SlidingWindowTokenBucket(
        tpm_limit=10_000,
        window_seconds=60.0,
        clock=clock,
        sleep=clock.sleep,
    )

    await bucket.acquire(7_000)
    clock.now = 115.0

    events: list[str] = []

    async def on_wait() -> None:
        events.append("wait")

    async def on_resume() -> None:
        events.append("resume")

    lease2 = await bucket.acquire(5_000, on_wait=on_wait, on_resume=on_resume)
    assert events == ["wait", "resume"]
    assert clock.sleeps == [pytest.approx(45.0)]
    assert clock.now == pytest.approx(160.0)
    assert bucket.used_tokens() == 5_000
    await bucket.reconcile(lease2, actual_tokens=4_000)
    assert bucket.used_tokens() == 4_000


@pytest.mark.asyncio
async def test_allows_single_request_larger_than_limit_once_bucket_empty() -> None:
    clock = FakeClock()
    bucket = SlidingWindowTokenBucket(
        tpm_limit=2_000,
        window_seconds=60.0,
        clock=clock,
        sleep=clock.sleep,
    )

    lease = await bucket.acquire(3_500)
    assert bucket.used_tokens() == 3_500
    assert clock.sleeps == []
    await bucket.reconcile(lease, actual_tokens=1_800)
    assert bucket.used_tokens() == 1_800
