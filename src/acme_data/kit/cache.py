"""An in-memory cache with a time to live and a capacity."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Generic, TypeVar

from acme_data.kit.clock import Clock

V = TypeVar("V")


@dataclass
class TtlCache(Generic[V]):
    """TtlCache keeps up to capacity values for ttl seconds each, evicting the oldest first."""

    entries: dict[str, V]
    expires: dict[str, int]
    order: list[str]
    capacity: int
    ttl: int
    clock: Clock

    def get(self, key: str) -> V | None:
        deadline = self.expires.get(key)
        if deadline is None:
            return None
        if self.clock.now() > deadline:
            self.entries.pop(key, None)
            self.expires.pop(key, None)
            return None
        value = self.entries.get(key)
        if value is None:
            return None
        return value

    def put(self, key: str, value: V) -> None:
        if key not in self.entries:
            self.order.append(key)
        self.entries[key] = value
        self.expires[key] = self.clock.now() + self.ttl
        while len(self.order) > self.capacity and len(self.order) > 0:
            oldest = self.order[0]
            self.order = self.order[1:]
            self.entries.pop(oldest, None)
            self.expires.pop(oldest, None)

    def size(self) -> int:
        return len(self.entries)

    def purge_expired(self) -> int:
        now = self.clock.now()
        kept: list[str] = []
        removed = 0
        for key in self.order:
            deadline = self.expires.get(key, 0)
            if now > deadline:
                self.entries.pop(key, None)
                self.expires.pop(key, None)
                removed += 1
                continue
            kept.append(key)
        self.order = kept
        return removed


def new_ttl_cache(capacity: int, ttl: int, clock: Clock) -> TtlCache[V]:
    return TtlCache(entries={}, expires={}, order=[], capacity=capacity, ttl=ttl, clock=clock)
