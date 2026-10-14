"""Weighted schedule allocations: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class WeightedScheduleAllocationStatus(StrEnum):
    """Where a weighted schedule allocation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedScheduleAllocation:
    """A weighted schedule allocation as the schedule team keeps it."""

    code: str
    name: str
    duration_minutes: int
    title: str
    watermark: int
    status: WeightedScheduleAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedScheduleAllocationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedScheduleAllocationStatus) -> bool:
        match self.status:
            case WeightedScheduleAllocationStatus.NEW:
                return next_ == WeightedScheduleAllocationStatus.DONE
            case WeightedScheduleAllocationStatus.QUEUED:
                match next_:
                    case WeightedScheduleAllocationStatus.RUNNING | WeightedScheduleAllocationStatus.DONE:
                        return True
                return False
            case WeightedScheduleAllocationStatus.RUNNING:
                return next_ == WeightedScheduleAllocationStatus.FAILED
            case WeightedScheduleAllocationStatus.DONE:
                return next_ == WeightedScheduleAllocationStatus.FAILED
        return False

    def move_to(self, next_: WeightedScheduleAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted schedule allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_value(self) -> float:
        return round(float(self.watermark) * float(self.duration_minutes), 2)

    def copy(self) -> WeightedScheduleAllocation:
        return WeightedScheduleAllocation(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            title=self.title,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_schedule_allocation(code: str, name: str) -> WeightedScheduleAllocation:
    """Starts a weighted schedule allocation in status new."""
    return WeightedScheduleAllocation(
        code=code,
        name=name,
        duration_minutes=0,
        title="",
        watermark=0,
        status=WeightedScheduleAllocationStatus.NEW,
    )


class WeightedScheduleAllocationRule(Protocol):
    """A rule a weighted schedule allocation must pass. Check returns its problems, or none."""

    def check(self, item: WeightedScheduleAllocation) -> list[str]: ...


@dataclass
class WeightedScheduleAllocationWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: WeightedScheduleAllocation) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedScheduleAllocationNameLengthRule:
    max_length: int

    def check(self, item: WeightedScheduleAllocation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedScheduleAllocationTitleLengthRule:
    max_length: int

    def check(self, item: WeightedScheduleAllocation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedScheduleAllocationValidator:
    """Runs every rule of a weighted schedule allocation."""

    rules: list[WeightedScheduleAllocationRule]

    def validate(self, item: WeightedScheduleAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedScheduleAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedScheduleAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_schedule_allocation_validator() -> WeightedScheduleAllocationValidator:
    return WeightedScheduleAllocationValidator(
        rules=[WeightedScheduleAllocationWatermarkRangeRule(min=16, max=120), WeightedScheduleAllocationNameLengthRule(max_length=86400), WeightedScheduleAllocationTitleLengthRule(max_length=3600)],
    )


class WeightedScheduleAllocationStore(Protocol):
    """Keeps weighted schedule allocations by code."""

    def find(self, code: str) -> WeightedScheduleAllocation | None: ...

    def save(self, item: WeightedScheduleAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedScheduleAllocation]: ...


@dataclass
class MemoryWeightedScheduleAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedScheduleAllocation]
    order: list[str]

    def find(self, code: str) -> WeightedScheduleAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedScheduleAllocation) -> None:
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

    def list(self) -> list[WeightedScheduleAllocation]:
        out: list[WeightedScheduleAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_schedule_allocation_store() -> WeightedScheduleAllocationStore:
    return MemoryWeightedScheduleAllocationStore(items={}, order=[])


@dataclass
class CachedWeightedScheduleAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedScheduleAllocationStore
    entries: dict[str, WeightedScheduleAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedScheduleAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedScheduleAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedScheduleAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedScheduleAllocation]:
        return self.inner.list()


def new_cached_weighted_schedule_allocation_store(
    inner: MemoryWeightedScheduleAllocationStore,
    ttl: int,
    clock: Clock,
) -> WeightedScheduleAllocationStore:
    return CachedWeightedScheduleAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedScheduleAllocationQuery:
    """Selects weighted schedule allocations. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedScheduleAllocation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedScheduleAllocation]) -> list[WeightedScheduleAllocation]:
        matched: list[WeightedScheduleAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_schedule_allocations(
    store: WeightedScheduleAllocationStore,
    query: WeightedScheduleAllocationQuery,
) -> list[WeightedScheduleAllocation]:
    return query.apply(store.list())


@dataclass
class WeightedScheduleAllocationService:
    """Moves weighted schedule allocations through their life cycle and keeps a journal of what it did."""

    store: WeightedScheduleAllocationStore
    validator: WeightedScheduleAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted schedule allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedScheduleAllocationStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted schedule allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedScheduleAllocationStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_schedule_allocation_service(
    store: WeightedScheduleAllocationStore,
    clock: Clock,
) -> WeightedScheduleAllocationService:
    return WeightedScheduleAllocationService(
        store=store,
        validator=default_weighted_schedule_allocation_validator(),
        clock=clock,
        journal=[],
    )


def classify_weighted_schedule_allocation(score: float) -> str:
    """Names the band a weighted schedule allocation score falls in."""
    if score < 44.3:
        return "critical"
    if score < 54.7:
        return "high"
    if score < 69.2:
        return "watch"
    return "ok"


def weighted_schedule_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_weighted_schedule_allocation_code(code: str) -> str:
    """Puts a weighted schedule allocation code in its canonical WSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WSA-"):
        return clean
    return f"WSA-{clean.replace(' ', '-')}"
