"""Sliding-window limiter, with a fake clock."""

from app.services.rate_limit import (
    MAX_TRACKED_KEYS,
    Limit,
    SlidingWindowLimiter,
    retry_after_header,
)


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_allows_up_to_the_limit_then_rejects_with_wait_time() -> None:
    clock = _Clock()
    limiter = SlidingWindowLimiter([Limit(3, 60)], clock=clock)
    for _ in range(3):
        assert limiter.hit("a") is None
        clock.now += 10
    # hits at 1000, 1010, 1020; the first leaves the window at 1060
    assert limiter.hit("a") == 30


def test_window_slides_and_lets_the_client_back_in() -> None:
    clock = _Clock()
    limiter = SlidingWindowLimiter([Limit(2, 60)], clock=clock)
    assert limiter.hit("a") is None
    assert limiter.hit("a") is None
    assert limiter.hit("a") is not None
    clock.now += 60
    assert limiter.hit("a") is None


def test_rejected_requests_do_not_extend_the_wait() -> None:
    clock = _Clock()
    limiter = SlidingWindowLimiter([Limit(1, 60)], clock=clock)
    assert limiter.hit("a") is None
    for _ in range(20):
        clock.now += 1
        assert limiter.hit("a") is not None
    clock.now = 1060
    assert limiter.hit("a") is None


def test_keys_are_counted_separately() -> None:
    limiter = SlidingWindowLimiter([Limit(1, 60)], clock=_Clock())
    assert limiter.hit("a") is None
    assert limiter.hit("b") is None
    assert limiter.hit("a") is not None


def test_longer_window_limit_applies_after_short_one_resets() -> None:
    clock = _Clock()
    limiter = SlidingWindowLimiter([Limit(2, 60), Limit(3, 3600)], clock=clock)
    for _ in range(3):
        assert limiter.hit("a") is None
        clock.now += 61
    wait = limiter.hit("a")
    assert wait is not None
    # the first hit (t=1000) leaves the hour window at t=4600
    assert wait == 4600 - clock.now


def test_zero_limit_disables_it() -> None:
    limiter = SlidingWindowLimiter([Limit(0, 60)], clock=_Clock())
    assert all(limiter.hit("a") is None for _ in range(100))


def test_idle_keys_are_evicted_when_too_many_are_tracked() -> None:
    clock = _Clock()
    limiter = SlidingWindowLimiter([Limit(1, 60)], clock=clock)
    for i in range(MAX_TRACKED_KEYS):
        limiter.hit(f"k{i}")
    clock.now += 61
    limiter.hit("new")
    assert len(limiter._hits) == 1


def test_retry_after_header_rounds_up_to_whole_seconds() -> None:
    assert retry_after_header(0.2) == "1"
    assert retry_after_header(29.1) == "30"
