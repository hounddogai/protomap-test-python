"""Storage tier rollups: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class StorageTierRollupStatus(StrEnum):
    """Where a storage tier rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StorageTierRollup:
    """The record of a storage tier rollup and its current status."""

    code: str
    label: str
    threshold: float
    cost: float
    margin: float
    archived: bool
    limit: int
    ends_at: int
    ceiling: float
    title: str
    status: StorageTierRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StorageTierRollupStatus) -> bool:
        match self.status:
            case StorageTierRollupStatus.PLANNED:
                return next_ == StorageTierRollupStatus.COMPLETED or next_ == StorageTierRollupStatus.CANCELLED
            case StorageTierRollupStatus.SCHEDULED:
                match next_:
                    case StorageTierRollupStatus.IN_PROGRESS | StorageTierRollupStatus.COMPLETED:
                        return True
                return False
            case StorageTierRollupStatus.IN_PROGRESS:
                return next_ == StorageTierRollupStatus.CANCELLED
            case StorageTierRollupStatus.COMPLETED:
                match next_:
                    case StorageTierRollupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_exposure(self) -> float:
        return round(self.cost - float(self.ends_at), 2)

    def copy(self) -> StorageTierRollup:
        return StorageTierRollup(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            cost=self.cost,
            margin=self.margin,
            archived=self.archived,
            limit=self.limit,
            ends_at=self.ends_at,
            ceiling=self.ceiling,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_storage_tier_rollup(code: str, label: str) -> StorageTierRollup:
    """Starts a storage tier rollup in status planned."""
    return StorageTierRollup(
        code=code,
        label=label,
        threshold=0.0,
        cost=0.0,
        margin=0.0,
        archived=False,
        limit=0,
        ends_at=0,
        ceiling=0.0,
        title="",
        status=StorageTierRollupStatus.PLANNED,
    )


class StorageTierRollupRule(Protocol):
    """A rule a storage tier rollup must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierRollup) -> list[str]: ...


@dataclass
class StorageTierRollupCodeLengthRule:
    max_length: int

    def check(self, item: StorageTierRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierRollupThresholdRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierRollup) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierRollupRequiredLabelRule:
    message: str

    def check(self, item: StorageTierRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierRollupCodePrefixRule:
    prefix: str

    def check(self, item: StorageTierRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StorageTierRollupMarginRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierRollup) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class StorageTierRollupValidator:
    """Runs every rule of a storage tier rollup."""

    rules: list[StorageTierRollupRule]

    def validate(self, item: StorageTierRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StorageTierRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_rollup_validator() -> StorageTierRollupValidator:
    return StorageTierRollupValidator(
        rules=[StorageTierRollupCodeLengthRule(max_length=32), StorageTierRollupThresholdRangeRule(min=5.0, max=2851.0), StorageTierRollupRequiredLabelRule(message="storage tier rollup needs an entry"), StorageTierRollupCodePrefixRule(prefix="X"), StorageTierRollupMarginRangeRule(min=3.9, max=235.5)],
    )


class StorageTierRollupStore(Protocol):
    """Keeps storage tier rollups by code."""

    def find(self, code: str) -> StorageTierRollup | None: ...

    def save(self, item: StorageTierRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierRollup]: ...


@dataclass
class MemoryStorageTierRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierRollup]
    order: list[str]

    def find(self, code: str) -> StorageTierRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierRollup) -> None:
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

    def list(self) -> list[StorageTierRollup]:
        out: list[StorageTierRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_rollup_store() -> StorageTierRollupStore:
    return MemoryStorageTierRollupStore(items={}, order=[])


@dataclass
class CachedStorageTierRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierRollupStore
    entries: dict[str, StorageTierRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierRollup]:
        return self.inner.list()


def new_cached_storage_tier_rollup_store(
    inner: MemoryStorageTierRollupStore,
    ttl: int,
    clock: Clock,
) -> StorageTierRollupStore:
    return CachedStorageTierRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierRollupQuery:
    """Selects storage tier rollups. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierRollup]) -> list[StorageTierRollup]:
        matched: list[StorageTierRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_rollups(
    store: StorageTierRollupStore,
    query: StorageTierRollupQuery,
) -> list[StorageTierRollup]:
    return query.apply(store.list())


@dataclass
class StorageTierRollupManager:
    """Moves storage tier rollups through their life cycle and keeps a journal of what it did."""

    store: StorageTierRollupStore
    validator: StorageTierRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(StorageTierRollupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StorageTierRollupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_storage_tier_rollup_manager(store: StorageTierRollupStore, clock: Clock) -> StorageTierRollupManager:
    return StorageTierRollupManager(
        store=store,
        validator=default_storage_tier_rollup_validator(),
        clock=clock,
        journal=[],
    )


def storage_tier_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def storage_tier_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_storage_tier_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
