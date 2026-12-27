import time

import pytest

import timing


def _swallowing_source():
    """Like the RSS / whale loops: every error is ignored and the next item is tried."""
    for _ in range(50):
        try:
            time.sleep(0.2)
        except Exception:  # noqa: BLE001
            continue


def test_stops_a_source_that_swallows_errors():
    b = timing.Budget()
    t = time.monotonic()
    with pytest.raises(TimeoutError):
        b.call("slow", _swallowing_source, 0.3)
    assert time.monotonic() - t < 1 and b.stopped == ["slow"]
    assert b.call("next", lambda: 5, 1) == 5  # the timer is cleared for the next source
    time.sleep(0.05)


def test_total_budget_skips_the_rest_but_not_local_work():
    b = timing.Budget(total=0.2)
    with pytest.raises(TimeoutError):
        b.call("a", lambda: time.sleep(5), 3)
    with pytest.raises(TimeoutError):
        b.call("b", lambda: 1)
    assert b.stopped == ["a", "b"] and b.local("engine", lambda: 7) == 7


def test_nested_limits():
    b = timing.Budget()

    def outer():
        for i in range(20):
            try:
                b.call(f"feed{i}", lambda: time.sleep(5), 0.1)
            except Exception:  # noqa: BLE001
                pass
    t = time.monotonic()
    with pytest.raises(TimeoutError):
        b.call("news", outer, 0.35)
    assert 0.3 < time.monotonic() - t < 1 and "news" in b.stopped and "feed0" in b.stopped
