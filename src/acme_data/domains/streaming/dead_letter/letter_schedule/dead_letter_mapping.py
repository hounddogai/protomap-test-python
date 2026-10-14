"""Dead letter mappings: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DeadLetterMappingStatus(StrEnum):
    """Where a dead letter mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DeadLetterMapping:
    """A dead letter mapping. Its code is unique within a tenant."""

    code: str
    name: str
    visible: bool
    ratio: float
    source: str
    phone: str
    owner_team: str
    null_ratio: float
    window_days: int
    ceiling: float
    status: DeadLetterMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DeadLetterMappingStatus) -> bool:
        match self.status:
            case DeadLetterMappingStatus.PROPOSED:
                return next_ == DeadLetterMappingStatus.APPROVED
            case DeadLetterMappingStatus.APPROVED:
                match next_:
                    case DeadLetterMappingStatus.REJECTED | DeadLetterMappingStatus.WITHDRAWN:
                        return True
                return False
            case DeadLetterMappingStatus.REJECTED:
                match next_:
                    case DeadLetterMappingStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_total(self) -> float:
        return round(self.ceiling - self.null_ratio, 2)

    def copy(self) -> DeadLetterMapping:
        return DeadLetterMapping(
            code=self.code,
            name=self.name,
            visible=self.visible,
            ratio=self.ratio,
            source=self.source,
            phone=self.phone,
            owner_team=self.owner_team,
            null_ratio=self.null_ratio,
            window_days=self.window_days,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_dead_letter_mapping(code: str, name: str) -> DeadLetterMapping:
    """Starts a dead letter mapping in status proposed."""
    return DeadLetterMapping(
        code=code,
        name=name,
        visible=False,
        ratio=0.0,
        source="",
        phone="",
        owner_team="",
        null_ratio=0.0,
        window_days=0,
        ceiling=0.0,
        status=DeadLetterMappingStatus.PROPOSED,
    )


class DeadLetterMappingStore(Protocol):
    """Keeps dead letter mappings by code."""

    def find(self, code: str) -> DeadLetterMapping | None: ...

    def save(self, item: DeadLetterMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterMapping]: ...


@dataclass
class MemoryDeadLetterMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterMapping]
    order: list[str]

    def find(self, code: str) -> DeadLetterMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterMapping) -> None:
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

    def list(self) -> list[DeadLetterMapping]:
        out: list[DeadLetterMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_mapping_store() -> DeadLetterMappingStore:
    return MemoryDeadLetterMappingStore(items={}, order=[])


@dataclass
class CachedDeadLetterMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterMappingStore
    entries: dict[str, DeadLetterMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterMapping]:
        return self.inner.list()


def new_cached_dead_letter_mapping_store(
    inner: MemoryDeadLetterMappingStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterMappingStore:
    return CachedDeadLetterMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterMappingQuery:
    """Selects dead letter mappings. Empty fields match all."""

    source: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterMapping) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterMapping]) -> list[DeadLetterMapping]:
        matched: list[DeadLetterMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_mappings(
    store: DeadLetterMappingStore,
    query: DeadLetterMappingQuery,
) -> list[DeadLetterMapping]:
    return query.apply(store.list())


def classify_dead_letter_mapping(score: float) -> str:
    """Names the band a dead letter mapping score falls in."""
    if score < 3.1:
        return "minimal"
    if score < 84.7:
        return "elevated"
    return "watch"


def dead_letter_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_dead_letter_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
