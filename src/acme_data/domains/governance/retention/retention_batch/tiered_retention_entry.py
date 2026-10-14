"""Tiered retention entries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class TieredRetentionEntryStatus(StrEnum):
    """Where a tiered retention entry is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredRetentionEntry:
    """The record of a tiered retention entry and its current status."""

    code: str
    name: str
    column: str
    description: str
    notes: str
    minimum: float
    created_at: int
    rate: float
    status: TieredRetentionEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredRetentionEntryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredRetentionEntryStatus) -> bool:
        match self.status:
            case TieredRetentionEntryStatus.NEW:
                return next_ == TieredRetentionEntryStatus.QUEUED or next_ == TieredRetentionEntryStatus.DONE
            case TieredRetentionEntryStatus.QUEUED:
                match next_:
                    case TieredRetentionEntryStatus.DONE:
                        return True
                return False
            case TieredRetentionEntryStatus.RUNNING:
                match next_:
                    case TieredRetentionEntryStatus.DONE | TieredRetentionEntryStatus.FAILED:
                        return True
                return False
            case TieredRetentionEntryStatus.DONE:
                match next_:
                    case TieredRetentionEntryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredRetentionEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered retention entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_total(self) -> float:
        return round(float(self.created_at) + self.rate, 2)

    def copy(self) -> TieredRetentionEntry:
        return TieredRetentionEntry(
            code=self.code,
            name=self.name,
            column=self.column,
            description=self.description,
            notes=self.notes,
            minimum=self.minimum,
            created_at=self.created_at,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_retention_entry(code: str, name: str) -> TieredRetentionEntry:
    """Starts a tiered retention entry in status new."""
    return TieredRetentionEntry(
        code=code,
        name=name,
        column="",
        description="",
        notes="",
        minimum=0.0,
        created_at=0,
        rate=0.0,
        status=TieredRetentionEntryStatus.NEW,
    )


class TieredRetentionEntryRule(Protocol):
    """A rule a tiered retention entry must pass. Check returns its problems, or none."""

    def check(self, item: TieredRetentionEntry) -> list[str]: ...


@dataclass
class TieredRetentionEntryColumnLengthRule:
    max_length: int

    def check(self, item: TieredRetentionEntry) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredRetentionEntryRequiredDescriptionRule:
    message: str

    def check(self, item: TieredRetentionEntry) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRetentionEntryNameLengthRule:
    max_length: int

    def check(self, item: TieredRetentionEntry) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredRetentionEntryRequiredColumnRule:
    message: str

    def check(self, item: TieredRetentionEntry) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRetentionEntryValidator:
    """Runs every rule of a tiered retention entry."""

    rules: list[TieredRetentionEntryRule]

    def validate(self, item: TieredRetentionEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredRetentionEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredRetentionEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_retention_entry_validator() -> TieredRetentionEntryValidator:
    return TieredRetentionEntryValidator(
        rules=[TieredRetentionEntryColumnLengthRule(max_length=80), TieredRetentionEntryRequiredDescriptionRule(message="tiered retention entry needs an entry"), TieredRetentionEntryNameLengthRule(max_length=86400), TieredRetentionEntryRequiredColumnRule(message="tiered retention entry needs this field")],
    )


class TieredRetentionEntryStore(Protocol):
    """Keeps tiered retention entries by code."""

    def find(self, code: str) -> TieredRetentionEntry | None: ...

    def save(self, item: TieredRetentionEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredRetentionEntry]: ...


@dataclass
class MemoryTieredRetentionEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredRetentionEntry]
    order: list[str]

    def find(self, code: str) -> TieredRetentionEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredRetentionEntry) -> None:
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

    def list(self) -> list[TieredRetentionEntry]:
        out: list[TieredRetentionEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_retention_entry_store() -> TieredRetentionEntryStore:
    return MemoryTieredRetentionEntryStore(items={}, order=[])


@dataclass
class CachedTieredRetentionEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredRetentionEntryStore
    entries: dict[str, TieredRetentionEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredRetentionEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredRetentionEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredRetentionEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredRetentionEntry]:
        return self.inner.list()


def new_cached_tiered_retention_entry_store(
    inner: MemoryTieredRetentionEntryStore,
    ttl: int,
    clock: Clock,
) -> TieredRetentionEntryStore:
    return CachedTieredRetentionEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredRetentionEntryQuery:
    """Selects tiered retention entries. Empty fields match all."""

    name: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredRetentionEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredRetentionEntry]) -> list[TieredRetentionEntry]:
        matched: list[TieredRetentionEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_retention_entries(
    store: TieredRetentionEntryStore,
    query: TieredRetentionEntryQuery,
) -> list[TieredRetentionEntry]:
    return query.apply(store.list())


class TieredRetentionEntryStep(Protocol):
    """One step of the tiered retention entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredRetentionEntry, value: float) -> float: ...


@dataclass
class MinimumTieredRetentionEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredRetentionEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingTieredRetentionEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredRetentionEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRetentionEntryRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: TieredRetentionEntry, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class TieredRetentionEntryEngine:
    """Runs the tiered retention entry steps in order and keeps a trace of each."""

    steps: list[TieredRetentionEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredRetentionEntry) -> float:
        current = item.effective_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredRetentionEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_retention_entry_engine() -> TieredRetentionEntryEngine:
    return TieredRetentionEntryEngine(
        steps=[MinimumTieredRetentionEntryAdjuster(minimum=20.2), RoundingTieredRetentionEntryAdjuster(step=0.1), TieredRetentionEntryRateOffsetAdjuster(weight=1.34)],
        trace=[],
        floor=0.3,
        ceiling=6747.7,
    )


@dataclass
class TieredRetentionEntryCoordinator:
    """Moves tiered retention entries through their life cycle and keeps a journal of what it did."""

    store: TieredRetentionEntryStore
    validator: TieredRetentionEntryValidator
    clock: Clock
    journal: list[str]
    engine: TieredRetentionEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered retention entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredRetentionEntryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered retention entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredRetentionEntryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered retention entry {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_retention_entry_coordinator(
    store: TieredRetentionEntryStore,
    clock: Clock,
) -> TieredRetentionEntryCoordinator:
    return TieredRetentionEntryCoordinator(
        store=store,
        validator=default_tiered_retention_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_retention_entry_engine(),
    )


def tiered_retention_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def merge_tiered_retention_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_retention_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
