"""Scheduled variant entries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledVariantEntryStatus(StrEnum):
    """Where a scheduled variant entry is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledVariantEntry:
    """A scheduled variant entry. Its code is unique within a tenant."""

    code: str
    title: str
    segment: str
    duration_minutes: int
    description: str
    status: ScheduledVariantEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledVariantEntryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledVariantEntryStatus) -> bool:
        match self.status:
            case ScheduledVariantEntryStatus.NEW:
                return next_ == ScheduledVariantEntryStatus.QUEUED
            case ScheduledVariantEntryStatus.QUEUED:
                match next_:
                    case ScheduledVariantEntryStatus.DONE | ScheduledVariantEntryStatus.FAILED:
                        return True
                return False
            case ScheduledVariantEntryStatus.RUNNING:
                match next_:
                    case ScheduledVariantEntryStatus.DONE:
                        return True
                return False
            case ScheduledVariantEntryStatus.DONE:
                match next_:
                    case ScheduledVariantEntryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledVariantEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled variant entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled variant entry'} {self.code}"

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> ScheduledVariantEntry:
        return ScheduledVariantEntry(
            code=self.code,
            title=self.title,
            segment=self.segment,
            duration_minutes=self.duration_minutes,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_variant_entry(code: str, title: str) -> ScheduledVariantEntry:
    """Starts a scheduled variant entry in status new."""
    return ScheduledVariantEntry(
        code=code,
        title=title,
        segment="",
        duration_minutes=0,
        description="",
        status=ScheduledVariantEntryStatus.NEW,
    )


class ScheduledVariantEntryRule(Protocol):
    """A rule a scheduled variant entry must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledVariantEntry) -> list[str]: ...


@dataclass
class ScheduledVariantEntryTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledVariantEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledVariantEntryRequiredSegmentRule:
    message: str

    def check(self, item: ScheduledVariantEntry) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledVariantEntryRequiredDescriptionRule:
    message: str

    def check(self, item: ScheduledVariantEntry) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledVariantEntryValidator:
    """Runs every rule of a scheduled variant entry."""

    rules: list[ScheduledVariantEntryRule]

    def validate(self, item: ScheduledVariantEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledVariantEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledVariantEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_variant_entry_validator() -> ScheduledVariantEntryValidator:
    return ScheduledVariantEntryValidator(
        rules=[ScheduledVariantEntryTitleLengthRule(max_length=255), ScheduledVariantEntryRequiredSegmentRule(message="scheduled variant entry needs this field"), ScheduledVariantEntryRequiredDescriptionRule(message="scheduled variant entry needs this field")],
    )


class ScheduledVariantEntryStore(Protocol):
    """Keeps scheduled variant entries by code."""

    def find(self, code: str) -> ScheduledVariantEntry | None: ...

    def save(self, item: ScheduledVariantEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledVariantEntry]: ...


@dataclass
class MemoryScheduledVariantEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledVariantEntry]
    order: list[str]

    def find(self, code: str) -> ScheduledVariantEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledVariantEntry) -> None:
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

    def list(self) -> list[ScheduledVariantEntry]:
        out: list[ScheduledVariantEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_variant_entry_store() -> ScheduledVariantEntryStore:
    return MemoryScheduledVariantEntryStore(items={}, order=[])


@dataclass
class CachedScheduledVariantEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledVariantEntryStore
    entries: dict[str, ScheduledVariantEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledVariantEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledVariantEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledVariantEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledVariantEntry]:
        return self.inner.list()


def new_cached_scheduled_variant_entry_store(
    inner: MemoryScheduledVariantEntryStore,
    ttl: int,
    clock: Clock,
) -> ScheduledVariantEntryStore:
    return CachedScheduledVariantEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledVariantEntryQuery:
    """Selects scheduled variant entries. Empty fields match all."""

    segment: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledVariantEntry) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledVariantEntry]) -> list[ScheduledVariantEntry]:
        matched: list[ScheduledVariantEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_variant_entries(
    store: ScheduledVariantEntryStore,
    query: ScheduledVariantEntryQuery,
) -> list[ScheduledVariantEntry]:
    return query.apply(store.list())


class ScheduledVariantEntryStep(Protocol):
    """One step of the scheduled variant entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledVariantEntry, value: float) -> float: ...


@dataclass
class PercentScheduledVariantEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledVariantEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledVariantEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledVariantEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentScheduledVariantEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ScheduledVariantEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledVariantEntryEngine:
    """Runs the scheduled variant entry steps in order and keeps a trace of each."""

    steps: list[ScheduledVariantEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledVariantEntry) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ScheduledVariantEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_variant_entry_engine() -> ScheduledVariantEntryEngine:
    return ScheduledVariantEntryEngine(
        steps=[PercentScheduledVariantEntryAdjuster(percent=-10.9), RoundingScheduledVariantEntryAdjuster(step=0.5), SegmentScheduledVariantEntryAdjuster(factors={"central": 1.21, "north": 0.97, "retail": 1.37})],
        trace=[],
        floor=5.0,
        ceiling=81549.2,
    )


@dataclass
class ScheduledVariantEntryService:
    """Moves scheduled variant entries through their life cycle and keeps a journal of what it did."""

    store: ScheduledVariantEntryStore
    validator: ScheduledVariantEntryValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledVariantEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled variant entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledVariantEntryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled variant entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledVariantEntryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled variant entry {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_scheduled_variant_entry_service(
    store: ScheduledVariantEntryStore,
    clock: Clock,
) -> ScheduledVariantEntryService:
    return ScheduledVariantEntryService(
        store=store,
        validator=default_scheduled_variant_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_variant_entry_engine(),
    )


def scheduled_variant_entry_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_scheduled_variant_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-variant-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_variant_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86392.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86392.0:
            break
        spent += amount
        accepted += 1
    return accepted
