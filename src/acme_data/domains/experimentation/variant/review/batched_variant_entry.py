"""Batched variant entries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedVariantEntryStatus(StrEnum):
    """Where a batched variant entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedVariantEntry:
    """The record of a batched variant entry and its current status."""

    code: str
    title: str
    ends_at: int
    sample_rate: float
    attempts: int
    description: str
    region: str
    maximum: float
    job_id: str
    capacity: int
    schema_version: int
    status: BatchedVariantEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedVariantEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedVariantEntryStatus) -> bool:
        match self.status:
            case BatchedVariantEntryStatus.PROPOSED:
                match next_:
                    case BatchedVariantEntryStatus.REJECTED | BatchedVariantEntryStatus.WITHDRAWN:
                        return True
                return False
            case BatchedVariantEntryStatus.APPROVED:
                match next_:
                    case BatchedVariantEntryStatus.REJECTED:
                        return True
                return False
            case BatchedVariantEntryStatus.REJECTED:
                return next_ == BatchedVariantEntryStatus.WITHDRAWN
        return False

    def move_to(self, next_: BatchedVariantEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched variant entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_volume(self) -> float:
        return round(float(self.ends_at) + self.sample_rate, 2)

    def copy(self) -> BatchedVariantEntry:
        return BatchedVariantEntry(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            sample_rate=self.sample_rate,
            attempts=self.attempts,
            description=self.description,
            region=self.region,
            maximum=self.maximum,
            job_id=self.job_id,
            capacity=self.capacity,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_batched_variant_entry(code: str, title: str) -> BatchedVariantEntry:
    """Starts a batched variant entry in status proposed."""
    return BatchedVariantEntry(
        code=code,
        title=title,
        ends_at=0,
        sample_rate=0.0,
        attempts=0,
        description="",
        region="",
        maximum=0.0,
        job_id="",
        capacity=0,
        schema_version=0,
        status=BatchedVariantEntryStatus.PROPOSED,
    )


class BatchedVariantEntryRule(Protocol):
    """A rule a batched variant entry must pass. Check returns its problems, or none."""

    def check(self, item: BatchedVariantEntry) -> list[str]: ...


@dataclass
class BatchedVariantEntryTitleLengthRule:
    max_length: int

    def check(self, item: BatchedVariantEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedVariantEntryEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedVariantEntry) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedVariantEntryRequiredRegionRule:
    message: str

    def check(self, item: BatchedVariantEntry) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedVariantEntryAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: BatchedVariantEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is blocked"]
        return []


@dataclass
class BatchedVariantEntryDescriptionLengthRule:
    max_length: int

    def check(self, item: BatchedVariantEntry) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedVariantEntryRequiredCodeRule:
    message: str

    def check(self, item: BatchedVariantEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedVariantEntryValidator:
    """Runs every rule of a batched variant entry."""

    rules: list[BatchedVariantEntryRule]

    def validate(self, item: BatchedVariantEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedVariantEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedVariantEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_variant_entry_validator() -> BatchedVariantEntryValidator:
    return BatchedVariantEntryValidator(
        rules=[BatchedVariantEntryTitleLengthRule(max_length=80), BatchedVariantEntryEndsAtRangeRule(min=16, max=64), BatchedVariantEntryRequiredRegionRule(message="batched variant entry needs a value"), BatchedVariantEntryAllowedJobIdRule(allowed=["adaptive"]), BatchedVariantEntryDescriptionLengthRule(max_length=80), BatchedVariantEntryRequiredCodeRule(message="batched variant entry needs an entry")],
    )


class BatchedVariantEntryStore(Protocol):
    """Keeps batched variant entries by code."""

    def find(self, code: str) -> BatchedVariantEntry | None: ...

    def save(self, item: BatchedVariantEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedVariantEntry]: ...


@dataclass
class MemoryBatchedVariantEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedVariantEntry]
    order: list[str]

    def find(self, code: str) -> BatchedVariantEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedVariantEntry) -> None:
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

    def list(self) -> list[BatchedVariantEntry]:
        out: list[BatchedVariantEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_variant_entry_store() -> BatchedVariantEntryStore:
    return MemoryBatchedVariantEntryStore(items={}, order=[])


@dataclass
class CachedBatchedVariantEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedVariantEntryStore
    entries: dict[str, BatchedVariantEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedVariantEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedVariantEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedVariantEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedVariantEntry]:
        return self.inner.list()


def new_cached_batched_variant_entry_store(
    inner: MemoryBatchedVariantEntryStore,
    ttl: int,
    clock: Clock,
) -> BatchedVariantEntryStore:
    return CachedBatchedVariantEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedVariantEntryQuery:
    """Selects batched variant entries. Empty fields match all."""

    region: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedVariantEntry) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedVariantEntry]) -> list[BatchedVariantEntry]:
        matched: list[BatchedVariantEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_variant_entries(
    store: BatchedVariantEntryStore,
    query: BatchedVariantEntryQuery,
) -> list[BatchedVariantEntry]:
    return query.apply(store.list())


class BatchedVariantEntryStep(Protocol):
    """One step of the batched variant entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedVariantEntry, value: float) -> float: ...


@dataclass
class TieredBatchedVariantEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedVariantEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapBatchedVariantEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedVariantEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentBatchedVariantEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedVariantEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedVariantEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedVariantEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedVariantEntryEngine:
    """Runs the batched variant entry steps in order and keeps a trace of each."""

    steps: list[BatchedVariantEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedVariantEntry) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedVariantEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_variant_entry_engine() -> BatchedVariantEntryEngine:
    return BatchedVariantEntryEngine(
        steps=[TieredBatchedVariantEntryAdjuster(bounds=[4226.0, 9607.0], rates=[1.09, 0.94]), CapBatchedVariantEntryAdjuster(cap=8895.0), PercentBatchedVariantEntryAdjuster(percent=-15.6), MinimumBatchedVariantEntryAdjuster(minimum=22.8)],
        trace=[],
        floor=4.4,
        ceiling=26138.9,
    )


@dataclass
class BatchedVariantEntryService:
    """Moves batched variant entries through their life cycle and keeps a journal of what it did."""

    store: BatchedVariantEntryStore
    validator: BatchedVariantEntryValidator
    clock: Clock
    journal: list[str]
    engine: BatchedVariantEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched variant entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedVariantEntryStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched variant entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedVariantEntryStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched variant entry {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_batched_variant_entry_service(store: BatchedVariantEntryStore, clock: Clock) -> BatchedVariantEntryService:
    return BatchedVariantEntryService(
        store=store,
        validator=default_batched_variant_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_variant_entry_engine(),
    )


def probe_batched_variant_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-variant-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_batched_variant_entry(score: float) -> str:
    """Names the band a batched variant entry score falls in."""
    if score < 39.5:
        return "ok"
    if score < 71.7:
        return "critical"
    if score < 91.4:
        return "minimal"
    return "low"


def merge_batched_variant_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
