"""Batched schedule entries: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class BatchedScheduleEntryStatus(StrEnum):
    """Where a batched schedule entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedScheduleEntry:
    """One batched schedule entry, with what the planners need to act on it."""

    code: str
    name: str
    segment: str
    checksum: str
    partition: str
    column: str
    limit: int
    ceiling: float
    quantity: int
    approved: bool
    status: BatchedScheduleEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedScheduleEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedScheduleEntryStatus) -> bool:
        match self.status:
            case BatchedScheduleEntryStatus.IDLE:
                match next_:
                    case BatchedScheduleEntryStatus.WARMING:
                        return True
                return False
            case BatchedScheduleEntryStatus.WARMING:
                return next_ == BatchedScheduleEntryStatus.DRAINING
            case BatchedScheduleEntryStatus.READY:
                return next_ == BatchedScheduleEntryStatus.STOPPED
            case BatchedScheduleEntryStatus.DRAINING:
                return next_ == BatchedScheduleEntryStatus.STOPPED
        return False

    def move_to(self, next_: BatchedScheduleEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched schedule entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.quantity) + self.ceiling, 2)

    def copy(self) -> BatchedScheduleEntry:
        return BatchedScheduleEntry(
            code=self.code,
            name=self.name,
            segment=self.segment,
            checksum=self.checksum,
            partition=self.partition,
            column=self.column,
            limit=self.limit,
            ceiling=self.ceiling,
            quantity=self.quantity,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_batched_schedule_entry(code: str, name: str) -> BatchedScheduleEntry:
    """Starts a batched schedule entry in status idle."""
    return BatchedScheduleEntry(
        code=code,
        name=name,
        segment="",
        checksum="",
        partition="",
        column="",
        limit=0,
        ceiling=0.0,
        quantity=0,
        approved=False,
        status=BatchedScheduleEntryStatus.IDLE,
    )


class BatchedScheduleEntryRule(Protocol):
    """A rule a batched schedule entry must pass. Check returns its problems, or none."""

    def check(self, item: BatchedScheduleEntry) -> list[str]: ...


@dataclass
class BatchedScheduleEntryNameLengthRule:
    max_length: int

    def check(self, item: BatchedScheduleEntry) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedScheduleEntrySegmentLengthRule:
    max_length: int

    def check(self, item: BatchedScheduleEntry) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedScheduleEntryCodePrefixRule:
    prefix: str

    def check(self, item: BatchedScheduleEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedScheduleEntryValidator:
    """Runs every rule of a batched schedule entry."""

    rules: list[BatchedScheduleEntryRule]

    def validate(self, item: BatchedScheduleEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedScheduleEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedScheduleEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_schedule_entry_validator() -> BatchedScheduleEntryValidator:
    return BatchedScheduleEntryValidator(
        rules=[BatchedScheduleEntryNameLengthRule(max_length=32), BatchedScheduleEntrySegmentLengthRule(max_length=3600), BatchedScheduleEntryCodePrefixRule(prefix="Q")],
    )


class BatchedScheduleEntryStore(Protocol):
    """Keeps batched schedule entries by code."""

    def find(self, code: str) -> BatchedScheduleEntry | None: ...

    def save(self, item: BatchedScheduleEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedScheduleEntry]: ...


@dataclass
class MemoryBatchedScheduleEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedScheduleEntry]
    order: list[str]

    def find(self, code: str) -> BatchedScheduleEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedScheduleEntry) -> None:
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

    def list(self) -> list[BatchedScheduleEntry]:
        out: list[BatchedScheduleEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_schedule_entry_store() -> BatchedScheduleEntryStore:
    return MemoryBatchedScheduleEntryStore(items={}, order=[])


@dataclass
class CachedBatchedScheduleEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedScheduleEntryStore
    entries: dict[str, BatchedScheduleEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedScheduleEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedScheduleEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedScheduleEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedScheduleEntry]:
        return self.inner.list()


def new_cached_batched_schedule_entry_store(
    inner: MemoryBatchedScheduleEntryStore,
    ttl: int,
    clock: Clock,
) -> BatchedScheduleEntryStore:
    return CachedBatchedScheduleEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedScheduleEntryQuery:
    """Selects batched schedule entries. Empty fields match all."""

    segment: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedScheduleEntry) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedScheduleEntry]) -> list[BatchedScheduleEntry]:
        matched: list[BatchedScheduleEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_schedule_entries(
    store: BatchedScheduleEntryStore,
    query: BatchedScheduleEntryQuery,
) -> list[BatchedScheduleEntry]:
    return query.apply(store.list())


class BatchedScheduleEntryModifier(Protocol):
    """One step of the batched schedule entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedScheduleEntry, value: float) -> float: ...


@dataclass
class SegmentBatchedScheduleEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: BatchedScheduleEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredBatchedScheduleEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedScheduleEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentBatchedScheduleEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedScheduleEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedScheduleEntryEngine:
    """Runs the batched schedule entry steps in order and keeps a trace of each."""

    steps: list[BatchedScheduleEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedScheduleEntry) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedScheduleEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_schedule_entry_engine() -> BatchedScheduleEntryEngine:
    return BatchedScheduleEntryEngine(
        steps=[SegmentBatchedScheduleEntryAdjuster(factors={"retail": 0.87, "west": 0.74}), TieredBatchedScheduleEntryAdjuster(bounds=[2254.0, 3863.0, 6424.0, 6481.0], rates=[0.9, 0.94, 0.81, 1.12]), PercentBatchedScheduleEntryAdjuster(percent=-21.4)],
        trace=[],
        floor=3.9,
        ceiling=26700.9,
    )


@dataclass
class BatchedScheduleEntryView:
    """How screens and exports show a batched schedule entry."""

    code: str
    name: str
    segment: str
    checksum: str
    partition: str
    column: str
    limit: str
    ceiling: str
    quantity: str
    approved: str
    status_label: str


def to_batched_schedule_entry_view(item: BatchedScheduleEntry) -> BatchedScheduleEntryView:
    return BatchedScheduleEntryView(
        code=item.code,
        name=truncate(item.name, 80),
        segment=truncate(item.segment, 120),
        checksum=item.checksum,
        partition=item.partition,
        column=item.column,
        limit=str(item.limit),
        ceiling=format(item.ceiling, ".2f"),
        quantity=str(item.quantity),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_batched_schedule_entry_views(items: list[BatchedScheduleEntry]) -> list[BatchedScheduleEntryView]:
    views: list[BatchedScheduleEntryView] = []
    for item in items:
        views.append(to_batched_schedule_entry_view(item))
    return views


def sum_batched_schedule_entry_view(view: BatchedScheduleEntryView) -> float:
    parsed_limit = int(view.limit)
    parsed_ceiling = float(view.ceiling)
    parsed_quantity = int(view.quantity)
    return float(parsed_limit) + parsed_ceiling + float(parsed_quantity)


def batched_schedule_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_batched_schedule_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
