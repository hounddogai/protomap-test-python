"""Batched backfill overrides: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedBackfillOverrideStatus(StrEnum):
    """Where a batched backfill override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedBackfillOverride:
    """A batched backfill override. Its code is unique within a tenant."""

    code: str
    title: str
    contact_email: str
    retries: int
    capacity: int
    minimum: float
    schema_version: int
    dataset_id: str
    currency: str
    row_count: int
    segment: str
    status: BatchedBackfillOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedBackfillOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedBackfillOverrideStatus) -> bool:
        match self.status:
            case BatchedBackfillOverrideStatus.PLANNED:
                match next_:
                    case BatchedBackfillOverrideStatus.IN_PROGRESS:
                        return True
                return False
            case BatchedBackfillOverrideStatus.SCHEDULED:
                match next_:
                    case BatchedBackfillOverrideStatus.CANCELLED:
                        return True
                return False
            case BatchedBackfillOverrideStatus.IN_PROGRESS:
                return next_ == BatchedBackfillOverrideStatus.COMPLETED or next_ == BatchedBackfillOverrideStatus.CANCELLED
            case BatchedBackfillOverrideStatus.COMPLETED:
                return next_ == BatchedBackfillOverrideStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedBackfillOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched backfill override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'batched backfill override'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.retries) - float(self.capacity), 2)

    def copy(self) -> BatchedBackfillOverride:
        return BatchedBackfillOverride(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            retries=self.retries,
            capacity=self.capacity,
            minimum=self.minimum,
            schema_version=self.schema_version,
            dataset_id=self.dataset_id,
            currency=self.currency,
            row_count=self.row_count,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_batched_backfill_override(code: str, title: str) -> BatchedBackfillOverride:
    """Starts a batched backfill override in status planned."""
    return BatchedBackfillOverride(
        code=code,
        title=title,
        contact_email="",
        retries=0,
        capacity=0,
        minimum=0.0,
        schema_version=0,
        dataset_id="",
        currency="",
        row_count=0,
        segment="",
        status=BatchedBackfillOverrideStatus.PLANNED,
    )


class BatchedBackfillOverrideRule(Protocol):
    """A rule a batched backfill override must pass. Check returns its problems, or none."""

    def check(self, item: BatchedBackfillOverride) -> list[str]: ...


@dataclass
class BatchedBackfillOverrideDatasetIdLengthRule:
    max_length: int

    def check(self, item: BatchedBackfillOverride) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedBackfillOverrideRequiredTitleRule:
    message: str

    def check(self, item: BatchedBackfillOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedBackfillOverrideMinimumRangeRule:
    min: float
    max: float

    def check(self, item: BatchedBackfillOverride) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class BatchedBackfillOverrideValidator:
    """Runs every rule of a batched backfill override."""

    rules: list[BatchedBackfillOverrideRule]

    def validate(self, item: BatchedBackfillOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedBackfillOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedBackfillOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_backfill_override_validator() -> BatchedBackfillOverrideValidator:
    return BatchedBackfillOverrideValidator(
        rules=[BatchedBackfillOverrideDatasetIdLengthRule(max_length=64), BatchedBackfillOverrideRequiredTitleRule(message="batched backfill override needs a value"), BatchedBackfillOverrideMinimumRangeRule(min=1.7, max=1861.3)],
    )


class BatchedBackfillOverrideStore(Protocol):
    """Keeps batched backfill overrides by code."""

    def find(self, code: str) -> BatchedBackfillOverride | None: ...

    def save(self, item: BatchedBackfillOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedBackfillOverride]: ...


@dataclass
class MemoryBatchedBackfillOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedBackfillOverride]
    order: list[str]

    def find(self, code: str) -> BatchedBackfillOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedBackfillOverride) -> None:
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

    def list(self) -> list[BatchedBackfillOverride]:
        out: list[BatchedBackfillOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_backfill_override_store() -> BatchedBackfillOverrideStore:
    return MemoryBatchedBackfillOverrideStore(items={}, order=[])


@dataclass
class CachedBatchedBackfillOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedBackfillOverrideStore
    entries: dict[str, BatchedBackfillOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedBackfillOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedBackfillOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedBackfillOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedBackfillOverride]:
        return self.inner.list()


def new_cached_batched_backfill_override_store(
    inner: MemoryBatchedBackfillOverrideStore,
    ttl: int,
    clock: Clock,
) -> BatchedBackfillOverrideStore:
    return CachedBatchedBackfillOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedBackfillOverrideQuery:
    """Selects batched backfill overrides. Empty fields match all."""

    segment: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedBackfillOverride) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedBackfillOverride]) -> list[BatchedBackfillOverride]:
        matched: list[BatchedBackfillOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_backfill_overrides(
    store: BatchedBackfillOverrideStore,
    query: BatchedBackfillOverrideQuery,
) -> list[BatchedBackfillOverride]:
    return query.apply(store.list())


class BatchedBackfillOverrideAdjuster(Protocol):
    """One step of the batched backfill override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedBackfillOverride, value: float) -> float: ...


@dataclass
class PercentBatchedBackfillOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedBackfillOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedBackfillOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedBackfillOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingBatchedBackfillOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedBackfillOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumBatchedBackfillOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedBackfillOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedBackfillOverrideEngine:
    """Runs the batched backfill override steps in order and keeps a trace of each."""

    steps: list[BatchedBackfillOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedBackfillOverride) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[BatchedBackfillOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_backfill_override_engine() -> BatchedBackfillOverrideEngine:
    return BatchedBackfillOverrideEngine(
        steps=[PercentBatchedBackfillOverrideAdjuster(percent=-4.8), CapBatchedBackfillOverrideAdjuster(cap=46260.0), RoundingBatchedBackfillOverrideAdjuster(step=0.25), MinimumBatchedBackfillOverrideAdjuster(minimum=47.9)],
        trace=[],
        floor=0.7,
        ceiling=84793.1,
    )


@dataclass
class BatchedBackfillOverrideCoordinator:
    """Moves batched backfill overrides through their life cycle and keeps a journal of what it did."""

    store: BatchedBackfillOverrideStore
    validator: BatchedBackfillOverrideValidator
    clock: Clock
    journal: list[str]
    engine: BatchedBackfillOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched backfill override {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedBackfillOverrideStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched backfill override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedBackfillOverrideStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched backfill override {code} not found")
        result = self.engine.compute(item)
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


def new_batched_backfill_override_coordinator(
    store: BatchedBackfillOverrideStore,
    clock: Clock,
) -> BatchedBackfillOverrideCoordinator:
    return BatchedBackfillOverrideCoordinator(
        store=store,
        validator=default_batched_backfill_override_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_backfill_override_engine(),
    )


def probe_batched_backfill_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-backfill-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_batched_backfill_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_batched_backfill_override_code(code: str) -> str:
    """Puts a batched backfill override code in its canonical BBO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BBO-"):
        return clean
    return f"BBO-{clean.replace(' ', '-')}"
