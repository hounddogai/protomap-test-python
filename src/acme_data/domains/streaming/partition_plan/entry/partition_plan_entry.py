"""Partition plan entries: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.score.legacy_replay_batch import classify_legacy_replay_batch
from acme_data.domains.streaming.replay.score.replay_score import ReplayScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class PartitionPlanEntryStatus(StrEnum):
    """Where a partition plan entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PartitionPlanEntry:
    """A partition plan entry as the partition plan team keeps it."""

    code: str
    title: str
    rate: float
    capacity: int
    priority: int
    notes: str
    category: str
    status: PartitionPlanEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanEntryStatus) -> bool:
        match self.status:
            case PartitionPlanEntryStatus.OPEN:
                return next_ == PartitionPlanEntryStatus.IN_REVIEW or next_ == PartitionPlanEntryStatus.RESOLVED
            case PartitionPlanEntryStatus.IN_REVIEW:
                return next_ == PartitionPlanEntryStatus.ARCHIVED
            case PartitionPlanEntryStatus.RESOLVED:
                return next_ == PartitionPlanEntryStatus.REOPENED or next_ == PartitionPlanEntryStatus.ARCHIVED
            case PartitionPlanEntryStatus.REOPENED:
                return next_ == PartitionPlanEntryStatus.ARCHIVED
        return False

    def move_to(self, next_: PartitionPlanEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'partition plan entry'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.capacity) + self.rate, 2)

    def copy(self) -> PartitionPlanEntry:
        return PartitionPlanEntry(
            code=self.code,
            title=self.title,
            rate=self.rate,
            capacity=self.capacity,
            priority=self.priority,
            notes=self.notes,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_partition_plan_entry(code: str, title: str) -> PartitionPlanEntry:
    """Starts a partition plan entry in status open."""
    return PartitionPlanEntry(
        code=code,
        title=title,
        rate=0.0,
        capacity=0,
        priority=0,
        notes="",
        category="",
        status=PartitionPlanEntryStatus.OPEN,
    )


class PartitionPlanEntryRule(Protocol):
    """A rule a partition plan entry must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanEntry) -> list[str]: ...


@dataclass
class PartitionPlanEntryAllowedNotesRule:
    allowed: list[str]

    def check(self, item: PartitionPlanEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is expired"]
        return []


@dataclass
class PartitionPlanEntryRateRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanEntry) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanEntryTitleLengthRule:
    max_length: int

    def check(self, item: PartitionPlanEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanEntryCapacityRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanEntry) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanEntryCategoryLengthRule:
    max_length: int

    def check(self, item: PartitionPlanEntry) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanEntryRequiredNotesRule:
    message: str

    def check(self, item: PartitionPlanEntry) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanEntryValidator:
    """Runs every rule of a partition plan entry."""

    rules: list[PartitionPlanEntryRule]

    def validate(self, item: PartitionPlanEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_entry_validator() -> PartitionPlanEntryValidator:
    return PartitionPlanEntryValidator(
        rules=[PartitionPlanEntryAllowedNotesRule(allowed=[]), PartitionPlanEntryRateRangeRule(min=1.0, max=928.5), PartitionPlanEntryTitleLengthRule(max_length=255), PartitionPlanEntryCapacityRangeRule(min=80, max=255), PartitionPlanEntryCategoryLengthRule(max_length=120), PartitionPlanEntryRequiredNotesRule(message="partition plan entry needs a value")],
    )


class PartitionPlanEntryStore(Protocol):
    """Keeps partition plan entries by code."""

    def find(self, code: str) -> PartitionPlanEntry | None: ...

    def save(self, item: PartitionPlanEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanEntry]: ...


@dataclass
class MemoryPartitionPlanEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanEntry]
    order: list[str]

    def find(self, code: str) -> PartitionPlanEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanEntry) -> None:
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

    def list(self) -> list[PartitionPlanEntry]:
        out: list[PartitionPlanEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_entry_store() -> PartitionPlanEntryStore:
    return MemoryPartitionPlanEntryStore(items={}, order=[])


@dataclass
class CachedPartitionPlanEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanEntryStore
    entries: dict[str, PartitionPlanEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanEntry]:
        return self.inner.list()


def new_cached_partition_plan_entry_store(
    inner: MemoryPartitionPlanEntryStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanEntryStore:
    return CachedPartitionPlanEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanEntryQuery:
    """Selects partition plan entries. Empty fields match all."""

    category: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanEntry) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanEntry]) -> list[PartitionPlanEntry]:
        matched: list[PartitionPlanEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_entries(
    store: PartitionPlanEntryStore,
    query: PartitionPlanEntryQuery,
) -> list[PartitionPlanEntry]:
    return query.apply(store.list())


class PartitionPlanEntryModifier(Protocol):
    """One step of the partition plan entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanEntry, value: float) -> float: ...


@dataclass
class PercentPartitionPlanEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPartitionPlanEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PartitionPlanEntryCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: PartitionPlanEntry, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class PartitionPlanEntryEngine:
    """Runs the partition plan entry steps in order and keeps a trace of each."""

    steps: list[PartitionPlanEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PartitionPlanEntry) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[PartitionPlanEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_partition_plan_entry_engine() -> PartitionPlanEntryEngine:
    return PartitionPlanEntryEngine(
        steps=[PercentPartitionPlanEntryAdjuster(percent=-10.9), CapPartitionPlanEntryAdjuster(cap=29297.0), PartitionPlanEntryCapacityOffsetAdjuster(weight=1.39)],
        trace=[],
        floor=4.7,
        ceiling=27945.7,
    )


@dataclass
class PartitionPlanEntryManager:
    """Moves partition plan entries through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanEntryStore
    validator: PartitionPlanEntryValidator
    clock: Clock
    journal: list[str]
    engine: PartitionPlanEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanEntryStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanEntryStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan entry {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_partition_plan_entry_manager(store: PartitionPlanEntryStore, clock: Clock) -> PartitionPlanEntryManager:
    return PartitionPlanEntryManager(
        store=store,
        validator=default_partition_plan_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_partition_plan_entry_engine(),
    )


def normalize_partition_plan_entry_code(code: str) -> str:
    """Puts a partition plan entry code in its canonical PPE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPE-"):
        return clean
    return f"PPE-{clean.replace(' ', '-')}"


def partition_plan_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def partition_plan_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_replay_scores_for_entry(items: list[ReplayScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_partition_plan_entries_from_score(items: list[ReplayScore]) -> list[PartitionPlanEntry]:
    out: list[PartitionPlanEntry] = []
    for item in items:
        derived = new_partition_plan_entry(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def balance_partition_plan_entry(item: PartitionPlanEntry) -> str:
    return classify_legacy_replay_batch(item.net_total())
