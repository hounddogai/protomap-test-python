"""Batched schema entries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedSchemaEntryStatus(StrEnum):
    """Where a batched schema entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedSchemaEntry:
    """One batched schema entry, with what the planners need to act on it."""

    code: str
    label: str
    job_id: str
    threshold: float
    accuracy: float
    maximum: float
    title: str
    owner_id: str
    attributes: dict[str, str]
    status: BatchedSchemaEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedSchemaEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedSchemaEntryStatus) -> bool:
        match self.status:
            case BatchedSchemaEntryStatus.DRAFT:
                match next_:
                    case BatchedSchemaEntryStatus.SUSPENDED | BatchedSchemaEntryStatus.CLOSED:
                        return True
                return False
            case BatchedSchemaEntryStatus.PENDING:
                match next_:
                    case BatchedSchemaEntryStatus.SUSPENDED | BatchedSchemaEntryStatus.CLOSED:
                        return True
                return False
            case BatchedSchemaEntryStatus.ACTIVE:
                return next_ == BatchedSchemaEntryStatus.SUSPENDED or next_ == BatchedSchemaEntryStatus.CLOSED
            case BatchedSchemaEntryStatus.SUSPENDED:
                match next_:
                    case BatchedSchemaEntryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedSchemaEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched schema entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(self.threshold * self.maximum, 2)

    def copy(self) -> BatchedSchemaEntry:
        return BatchedSchemaEntry(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            threshold=self.threshold,
            accuracy=self.accuracy,
            maximum=self.maximum,
            title=self.title,
            owner_id=self.owner_id,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_schema_entry(code: str, label: str) -> BatchedSchemaEntry:
    """Starts a batched schema entry in status draft."""
    return BatchedSchemaEntry(
        code=code,
        label=label,
        job_id="",
        threshold=0.0,
        accuracy=0.0,
        maximum=0.0,
        title="",
        owner_id="",
        attributes={},
        status=BatchedSchemaEntryStatus.DRAFT,
    )


class BatchedSchemaEntryRule(Protocol):
    """A rule a batched schema entry must pass. Check returns its problems, or none."""

    def check(self, item: BatchedSchemaEntry) -> list[str]: ...


@dataclass
class BatchedSchemaEntryMaximumRangeRule:
    min: float
    max: float

    def check(self, item: BatchedSchemaEntry) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class BatchedSchemaEntryRequiredLabelRule:
    message: str

    def check(self, item: BatchedSchemaEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedSchemaEntryLabelLengthRule:
    max_length: int

    def check(self, item: BatchedSchemaEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedSchemaEntryAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: BatchedSchemaEntry) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedSchemaEntryCodePrefixRule:
    prefix: str

    def check(self, item: BatchedSchemaEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedSchemaEntryThresholdRangeRule:
    min: float
    max: float

    def check(self, item: BatchedSchemaEntry) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class BatchedSchemaEntryValidator:
    """Runs every rule of a batched schema entry."""

    rules: list[BatchedSchemaEntryRule]

    def validate(self, item: BatchedSchemaEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedSchemaEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedSchemaEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_schema_entry_validator() -> BatchedSchemaEntryValidator:
    return BatchedSchemaEntryValidator(
        rules=[BatchedSchemaEntryMaximumRangeRule(min=8.4, max=2972.4), BatchedSchemaEntryRequiredLabelRule(message="batched schema entry needs an entry"), BatchedSchemaEntryLabelLengthRule(max_length=120), BatchedSchemaEntryAccuracyRangeRule(min=2.4, max=1340.6), BatchedSchemaEntryCodePrefixRule(prefix="Q"), BatchedSchemaEntryThresholdRangeRule(min=7.8, max=828.5)],
    )


class BatchedSchemaEntryStore(Protocol):
    """Keeps batched schema entries by code."""

    def find(self, code: str) -> BatchedSchemaEntry | None: ...

    def save(self, item: BatchedSchemaEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedSchemaEntry]: ...


@dataclass
class MemoryBatchedSchemaEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedSchemaEntry]
    order: list[str]

    def find(self, code: str) -> BatchedSchemaEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedSchemaEntry) -> None:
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

    def list(self) -> list[BatchedSchemaEntry]:
        out: list[BatchedSchemaEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_schema_entry_store() -> BatchedSchemaEntryStore:
    return MemoryBatchedSchemaEntryStore(items={}, order=[])


@dataclass
class CachedBatchedSchemaEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedSchemaEntryStore
    entries: dict[str, BatchedSchemaEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedSchemaEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedSchemaEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedSchemaEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedSchemaEntry]:
        return self.inner.list()


def new_cached_batched_schema_entry_store(
    inner: MemoryBatchedSchemaEntryStore,
    ttl: int,
    clock: Clock,
) -> BatchedSchemaEntryStore:
    return CachedBatchedSchemaEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedSchemaEntryQuery:
    """Selects batched schema entries. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedSchemaEntry) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedSchemaEntry]) -> list[BatchedSchemaEntry]:
        matched: list[BatchedSchemaEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_schema_entries(
    store: BatchedSchemaEntryStore,
    query: BatchedSchemaEntryQuery,
) -> list[BatchedSchemaEntry]:
    return query.apply(store.list())


class BatchedSchemaEntryStep(Protocol):
    """One step of the batched schema entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedSchemaEntry, value: float) -> float: ...


@dataclass
class RoundingBatchedSchemaEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedSchemaEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedSchemaEntryAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: BatchedSchemaEntry, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class CapBatchedSchemaEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedSchemaEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedSchemaEntryEngine:
    """Runs the batched schema entry steps in order and keeps a trace of each."""

    steps: list[BatchedSchemaEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedSchemaEntry) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedSchemaEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_schema_entry_engine() -> BatchedSchemaEntryEngine:
    return BatchedSchemaEntryEngine(
        steps=[RoundingBatchedSchemaEntryAdjuster(step=0.1), BatchedSchemaEntryAccuracyOffsetAdjuster(weight=1.52), CapBatchedSchemaEntryAdjuster(cap=664.0)],
        trace=[],
        floor=2.3,
        ceiling=68851.9,
    )


@dataclass
class BatchedSchemaEntryCoordinator:
    """Moves batched schema entries through their life cycle and keeps a journal of what it did."""

    store: BatchedSchemaEntryStore
    validator: BatchedSchemaEntryValidator
    clock: Clock
    journal: list[str]
    engine: BatchedSchemaEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched schema entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedSchemaEntryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched schema entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedSchemaEntryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched schema entry {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_batched_schema_entry_coordinator(
    store: BatchedSchemaEntryStore,
    clock: Clock,
) -> BatchedSchemaEntryCoordinator:
    return BatchedSchemaEntryCoordinator(
        store=store,
        validator=default_batched_schema_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_schema_entry_engine(),
    )


def classify_batched_schema_entry(score: float) -> str:
    """Names the band a batched schema entry score falls in."""
    if score < 17.2:
        return "elevated"
    if score < 39.5:
        return "critical"
    if score < 69.6:
        return "medium"
    return "watch"


def batched_schema_entry_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_batched_schema_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-schema-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
