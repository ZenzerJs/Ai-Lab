import pytest

from clock import Clock
from lock_store import LockStore
from coordinator import LockCoordinator


def test_clock_preserves_zero_and_rejects_coercion():
    readings = iter((0, 4))
    clock = Clock(lambda: next(readings))
    assert (clock.now(), clock.now()) == (0, 4)
    for invalid in (False, True, 1.0, 1.5, "1", None):
        with pytest.raises(ValueError):
            Clock(lambda: invalid).now()


def test_acquire_release_smoke():
    store = LockStore(Clock(lambda: 0))
    record = store.acquire("r", "a", 10)
    assert record.fencing_token == 1
    store.release("r", "a", record.fencing_token)
    assert store.owner("r") is None


def test_hold_smoke():
    store = LockStore(Clock(lambda: 0))
    with LockCoordinator(store).hold("r", "a", 10) as record:
        assert store.owner("r") == "a"
    assert store.owner("r") is None
