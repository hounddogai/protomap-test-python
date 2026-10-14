"""Access request rollups: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AccessRequestRollupStatus(StrEnum):
    """Where a access request rollup is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AccessRequestRollup:
    """One access request rollup, with what the planners need to act on it."""

    code: str
    label: str
    job_id: str
    name: str
    column: str
    budget: float
    status: AccessRequestRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestRollupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestRollupStatus) -> bool:
        match self.status:
            case AccessRequestRollupStatus.IDLE:
                return next_ == AccessRequestRollupStatus.DRAINING
            case AccessRequestRollupStatus.WARMING:
                match next_:
                    case AccessRequestRollupStatus.STOPPED:
                        return True
                return False
            case AccessRequestRollupStatus.READY:
                match next_:
                    case AccessRequestRollupStatus.DRAINING | AccessRequestRollupStatus.STOPPED:
                        return True
                return False
            case AccessRequestRollupStatus.DRAINING:
                match next_:
                    case AccessRequestRollupStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'access request rollup'} {self.code}"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> AccessRequestRollup:
        return AccessRequestRollup(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            name=self.name,
            column=self.column,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_access_request_rollup(code: str, label: str) -> AccessRequestRollup:
    """Starts a access request rollup in status idle."""
    return AccessRequestRollup(
        code=code,
        label=label,
        job_id="",
        name="",
        column="",
        budget=0.0,
        status=AccessRequestRollupStatus.IDLE,
    )


class AccessRequestRollupStore(Protocol):
    """Keeps access request rollups by code."""

    def find(self, code: str) -> AccessRequestRollup | None: ...

    def save(self, item: AccessRequestRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestRollup]: ...


@dataclass
class MemoryAccessRequestRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestRollup]
    order: list[str]

    def find(self, code: str) -> AccessRequestRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestRollup) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[AccessRequestRollup]:
        out: list[AccessRequestRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_rollup_store() -> AccessRequestRollupStore:
    return MemoryAccessRequestRollupStore(items={}, order=[])


@dataclass
class CachedAccessRequestRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestRollupStore
    entries: dict[str, AccessRequestRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestRollup]:
        return self.inner.list()


def new_cached_access_request_rollup_store(
    inner: MemoryAccessRequestRollupStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestRollupStore:
    return CachedAccessRequestRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestRollupQuery:
    """Selects access request rollups. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestRollup]) -> list[AccessRequestRollup]:
        matched: list[AccessRequestRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_rollups(
    store: AccessRequestRollupStore,
    query: AccessRequestRollupQuery,
) -> list[AccessRequestRollup]:
    return query.apply(store.list())


def probe_access_request_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_access_request_rollup(score: float) -> str:
    """Names the band a access request rollup score falls in."""
    if score < 11.7:
        return "watch"
    if score < 25.4:
        return "critical"
    if score < 58.8:
        return "minimal"
    if score < 93.1:
        return "medium"
    return "ok"
