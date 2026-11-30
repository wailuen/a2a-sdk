"""C-024 store half: bounded store with per-entry expiry and a fixed full policy."""

from __future__ import annotations

import pytest

from agent_sdk.common.bounded_store import BoundedStore


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _store(policy: str, size: int = 3) -> tuple[BoundedStore, _Clock]:
    clock = _Clock()
    return BoundedStore(size, full_policy=policy, clock=clock), clock  # type: ignore[arg-type]


def test_add_and_contains() -> None:
    store, _ = _store("evict_oldest")
    assert store.add("a", 10) is True
    assert store.contains("a")
    assert not store.contains("b")
    assert len(store) == 1


def test_add_is_single_use() -> None:
    store, _ = _store("evict_oldest")
    assert store.add("a", 10) is True
    assert store.add("a", 10) is False
    assert len(store) == 1


def test_expired_entries_are_pruned_on_access() -> None:
    store, clock = _store("refuse")
    store.add("a", 5)
    store.add("b", 50)
    clock.now += 6
    assert not store.contains("a")
    assert store.contains("b")
    assert len(store) == 1


def test_expired_key_can_be_added_again() -> None:
    store, clock = _store("refuse")
    store.add("a", 5)
    clock.now += 6
    assert store.add("a", 5) is True


def test_evict_oldest_drops_first_inserted_when_full() -> None:
    store, _ = _store("evict_oldest")
    for key in ("a", "b", "c"):
        assert store.add(key, 10)
    assert store.is_full()
    assert store.add("d", 10) is True
    assert len(store) == 3
    assert not store.contains("a")
    assert all(store.contains(k) for k in ("b", "c", "d"))


def test_refuse_never_evicts_a_live_entry() -> None:
    store, _ = _store("refuse")
    for key in ("a", "b", "c"):
        assert store.add(key, 10)
    assert store.add("d", 10) is False
    assert len(store) == 3
    assert all(store.contains(k) for k in ("a", "b", "c"))
    assert not store.contains("d")


def test_refuse_admits_after_expiry_frees_room() -> None:
    store, clock = _store("refuse", size=1)
    store.add("a", 5)
    clock.now += 6
    assert store.add("b", 5) is True


def test_bound_never_exceeded() -> None:
    store, _ = _store("evict_oldest", size=5)
    for i in range(50):
        store.add(f"k{i}", 100)
        assert len(store) <= 5


def test_unknown_policy_rejected() -> None:
    with pytest.raises(ValueError):
        BoundedStore(3, full_policy="nope")  # type: ignore[arg-type]


def test_max_entries_must_be_positive() -> None:
    with pytest.raises(ValueError):
        BoundedStore(0, full_policy="refuse")
