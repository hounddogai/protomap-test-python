"""Legacy schedule batches: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class LegacyScheduleBatchStatus(StrEnum):
    """Where a legacy schedule batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyScheduleBatch:
    """A legacy schedule batch as the schedule team keeps it."""

    code: str
    title: str
    weight: float
    contact_email: str
    starts_at: int
    cost: float
    priority: int
    archived: bool
    capacity: int
    status: LegacyScheduleBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyScheduleBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyScheduleBatchStatus) -> bool:
        match self.status:
            case LegacyScheduleBatchStatus.PROPOSED:
                return next_ == LegacyScheduleBatchStatus.APPROVED or next_ == LegacyScheduleBatchStatus.WITHDRAWN
            case LegacyScheduleBatchStatus.APPROVED:
                return next_ == LegacyScheduleBatchStatus.REJECTED or next_ == LegacyScheduleBatchStatus.WITHDRAWN
            case LegacyScheduleBatchStatus.REJECTED:
                match next_:
                    case LegacyScheduleBatchStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyScheduleBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy schedule batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_total(self) -> float:
        return round(float(self.capacity) + float(self.starts_at), 2)

    def copy(self) -> LegacyScheduleBatch:
        return LegacyScheduleBatch(
            code=self.code,
            title=self.title,
            weight=self.weight,
            contact_email=self.contact_email,
            starts_at=self.starts_at,
            cost=self.cost,
            priority=self.priority,
            archived=self.archived,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_schedule_batch(code: str, title: str) -> LegacyScheduleBatch:
    """Starts a legacy schedule batch in status proposed."""
    return LegacyScheduleBatch(
        code=code,
        title=title,
        weight=0.0,
        contact_email="",
        starts_at=0,
        cost=0.0,
        priority=0,
        archived=False,
        capacity=0,
        status=LegacyScheduleBatchStatus.PROPOSED,
    )


class LegacyScheduleBatchRule(Protocol):
    """A rule a legacy schedule batch must pass. Check returns its problems, or none."""

    def check(self, item: LegacyScheduleBatch) -> list[str]: ...


@dataclass
class LegacyScheduleBatchRequiredCodeRule:
    message: str

    def check(self, item: LegacyScheduleBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyScheduleBatchCostRangeRule:
    min: float
    max: float

    def check(self, item: LegacyScheduleBatch) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyScheduleBatchRequiredContactEmailRule:
    message: str

    def check(self, item: LegacyScheduleBatch) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyScheduleBatchRequiredTitleRule:
    message: str

    def check(self, item: LegacyScheduleBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyScheduleBatchArchivedGuardRule:
    limit: float

    def check(self, item: LegacyScheduleBatch) -> list[str]:
        if item.archived and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while archived"]
        return []


@dataclass
class LegacyScheduleBatchWeightRangeRule:
    min: float
    max: float

    def check(self, item: LegacyScheduleBatch) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class LegacyScheduleBatchValidator:
    """Runs every rule of a legacy schedule batch."""

    rules: list[LegacyScheduleBatchRule]

    def validate(self, item: LegacyScheduleBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyScheduleBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyScheduleBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_schedule_batch_validator() -> LegacyScheduleBatchValidator:
    return LegacyScheduleBatchValidator(
        rules=[LegacyScheduleBatchRequiredCodeRule(message="legacy schedule batch needs a value"), LegacyScheduleBatchCostRangeRule(min=8.9, max=3116.8), LegacyScheduleBatchRequiredContactEmailRule(message="legacy schedule batch needs this field"), LegacyScheduleBatchRequiredTitleRule(message="legacy schedule batch needs a value"), LegacyScheduleBatchArchivedGuardRule(limit=4.1), LegacyScheduleBatchWeightRangeRule(min=5.2, max=2269.6)],
    )


class LegacyScheduleBatchStore(Protocol):
    """Keeps legacy schedule batches by code."""

    def find(self, code: str) -> LegacyScheduleBatch | None: ...

    def save(self, item: LegacyScheduleBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyScheduleBatch]: ...


@dataclass
class MemoryLegacyScheduleBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyScheduleBatch]
    order: list[str]

    def find(self, code: str) -> LegacyScheduleBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyScheduleBatch) -> None:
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

    def list(self) -> list[LegacyScheduleBatch]:
        out: list[LegacyScheduleBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_schedule_batch_store() -> LegacyScheduleBatchStore:
    return MemoryLegacyScheduleBatchStore(items={}, order=[])


@dataclass
class CachedLegacyScheduleBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyScheduleBatchStore
    entries: dict[str, LegacyScheduleBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyScheduleBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyScheduleBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyScheduleBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyScheduleBatch]:
        return self.inner.list()


def new_cached_legacy_schedule_batch_store(
    inner: MemoryLegacyScheduleBatchStore,
    ttl: int,
    clock: Clock,
) -> LegacyScheduleBatchStore:
    return CachedLegacyScheduleBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyScheduleBatchQuery:
    """Selects legacy schedule batches. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyScheduleBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyScheduleBatch]) -> list[LegacyScheduleBatch]:
        matched: list[LegacyScheduleBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_schedule_batches(
    store: LegacyScheduleBatchStore,
    query: LegacyScheduleBatchQuery,
) -> list[LegacyScheduleBatch]:
    return query.apply(store.list())


def normalize_legacy_schedule_batch_code(code: str) -> str:
    """Puts a legacy schedule batch code in its canonical LSB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSB-"):
        return clean
    return f"LSB-{clean.replace(' ', '-')}"


def legacy_schedule_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
