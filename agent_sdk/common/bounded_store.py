"""C-024 (store half) — a bounded in-memory key store with per-entry expiry.

Entries expire individually; expired entries are pruned on every access. The
full policy is fixed at construction: ``evict_oldest`` drops the earliest
inserted live entry to admit a new one, ``refuse`` never evicts a live entry
and rejects the new key. ``add`` is single use: it returns False when the key
is already held (or, under ``refuse``, when the store is full).

Only the subset the callers need today is built; a single-use ``pop`` and
burn-on-mismatch are not (no caller needs them).
"""

from __future__ import annotations

import time
from collections import OrderedDict
from typing import Callable, Literal

__all__ = ["BoundedStore", "FullPolicy"]

FullPolicy = Literal["evict_oldest", "refuse"]


class BoundedStore:
    def __init__(
        self,
        max_entries: int,
        *,
        full_policy: FullPolicy,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be at least 1")
        if full_policy not in ("evict_oldest", "refuse"):
            raise ValueError("full_policy must be 'evict_oldest' or 'refuse'")
        self._max = max_entries
        self._policy = full_policy
        self._clock = clock
        self._entries: OrderedDict[str, float] = OrderedDict()

    def _prune(self) -> None:
        now = self._clock()
        for key in [k for k, exp in self._entries.items() if exp <= now]:
            del self._entries[key]

    def add(self, key: str, ttl_seconds: float) -> bool:
        self._prune()
        if key in self._entries:
            return False
        if len(self._entries) >= self._max:
            if self._policy == "refuse":
                return False
            self._entries.popitem(last=False)
        self._entries[key] = self._clock() + ttl_seconds
        return True

    def contains(self, key: str) -> bool:
        self._prune()
        return key in self._entries

    def is_full(self) -> bool:
        self._prune()
        return len(self._entries) >= self._max

    def __len__(self) -> int:
        self._prune()
        return len(self._entries)
