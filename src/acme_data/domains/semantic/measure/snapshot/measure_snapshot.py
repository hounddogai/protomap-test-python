"""Measure snapshots: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.claim.tiered_query_plan_batch import (
    TieredQueryPlanBatch,
    tiered_query_plan_batch_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MeasureSnapshotStatus(StrEnum):
    """Where a measure snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class MeasureSnapshot:
    """A measure snapshot as the measure team keeps it."""

    code: str
    title: str
    external_ref: str
    currency: str
    discount: float
    model_id: str
    capacity: int
    bytes_scanned: int
    status: MeasureSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureSnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: MeasureSnapshotStatus) -> bool:
        match self.status:
            case MeasureSnapshotStatus.CREATED:
                return next_ == MeasureSnapshotStatus.PUBLISHED
            case MeasureSnapshotStatus.VALIDATED:
                return next_ == MeasureSnapshotStatus.PUBLISHED or next_ == MeasureSnapshotStatus.RETIRED
            case MeasureSnapshotStatus.PUBLISHED:
                match next_:
                    case MeasureSnapshotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_value(self) -> float:
        return round(float(self.bytes_scanned) - float(self.capacity), 2)

    def copy(self) -> MeasureSnapshot:
        return MeasureSnapshot(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            currency=self.currency,
            discount=self.discount,
            model_id=self.model_id,
            capacity=self.capacity,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_measure_snapshot(code: str, title: str) -> MeasureSnapshot:
    """Starts a measure snapshot in status created."""
    return MeasureSnapshot(
        code=code,
        title=title,
        external_ref="",
        currency="",
        discount=0.0,
        model_id="",
        capacity=0,
        bytes_scanned=0,
        status=MeasureSnapshotStatus.CREATED,
    )


class MeasureSnapshotRule(Protocol):
    """A rule a measure snapshot must pass. Check returns its problems, or none."""

    def check(self, item: MeasureSnapshot) -> list[str]: ...


@dataclass
class MeasureSnapshotTitleLengthRule:
    max_length: int

    def check(self, item: MeasureSnapshot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureSnapshotExternalRefLengthRule:
    max_length: int

    def check(self, item: MeasureSnapshot) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureSnapshotDiscountRangeRule:
    min: float
    max: float

    def check(self, item: MeasureSnapshot) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class MeasureSnapshotCapacityRangeRule:
    min: int
    max: int

    def check(self, item: MeasureSnapshot) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class MeasureSnapshotValidator:
    """Runs every rule of a measure snapshot."""

    rules: list[MeasureSnapshotRule]

    def validate(self, item: MeasureSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_snapshot_validator() -> MeasureSnapshotValidator:
    return MeasureSnapshotValidator(
        rules=[MeasureSnapshotTitleLengthRule(max_length=64), MeasureSnapshotExternalRefLengthRule(max_length=32), MeasureSnapshotDiscountRangeRule(min=0.2, max=4378.7), MeasureSnapshotCapacityRangeRule(min=64, max=120)],
    )


class MeasureSnapshotStore(Protocol):
    """Keeps measure snapshots by code."""

    def find(self, code: str) -> MeasureSnapshot | None: ...

    def save(self, item: MeasureSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureSnapshot]: ...


@dataclass
class MemoryMeasureSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureSnapshot]
    order: list[str]

    def find(self, code: str) -> MeasureSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureSnapshot) -> None:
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

    def list(self) -> list[MeasureSnapshot]:
        out: list[MeasureSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_snapshot_store() -> MeasureSnapshotStore:
    return MemoryMeasureSnapshotStore(items={}, order=[])


@dataclass
class CachedMeasureSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureSnapshotStore
    entries: dict[str, MeasureSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureSnapshot]:
        return self.inner.list()


def new_cached_measure_snapshot_store(
    inner: MemoryMeasureSnapshotStore,
    ttl: int,
    clock: Clock,
) -> MeasureSnapshotStore:
    return CachedMeasureSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureSnapshotQuery:
    """Selects measure snapshots. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureSnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureSnapshot]) -> list[MeasureSnapshot]:
        matched: list[MeasureSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_snapshots(store: MeasureSnapshotStore, query: MeasureSnapshotQuery) -> list[MeasureSnapshot]:
    return query.apply(store.list())


class MeasureSnapshotAdjuster(Protocol):
    """One step of the measure snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureSnapshot, value: float) -> float: ...


@dataclass
class TitleMeasureSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: MeasureSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumMeasureSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MeasureSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapMeasureSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MeasureSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MeasureSnapshotEngine:
    """Runs the measure snapshot steps in order and keeps a trace of each."""

    steps: list[MeasureSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MeasureSnapshot) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[MeasureSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_measure_snapshot_engine() -> MeasureSnapshotEngine:
    return MeasureSnapshotEngine(
        steps=[TitleMeasureSnapshotAdjuster(factors={"central": 1.2, "north": 1.36, "east": 1.18}), MinimumMeasureSnapshotAdjuster(minimum=11.3), CapMeasureSnapshotAdjuster(cap=30584.0)],
        trace=[],
        floor=2.4,
        ceiling=16131.7,
    )


@dataclass
class MeasureSnapshotWorkflow:
    """Moves measure snapshots through their life cycle and keeps a journal of what it did."""

    store: MeasureSnapshotStore
    validator: MeasureSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: MeasureSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureSnapshotStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureSnapshotStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure snapshot {code} not found")
        result = self.engine.compute(item)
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


def new_measure_snapshot_workflow(store: MeasureSnapshotStore, clock: Clock) -> MeasureSnapshotWorkflow:
    return MeasureSnapshotWorkflow(
        store=store,
        validator=default_measure_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_measure_snapshot_engine(),
    )


def probe_measure_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def measure_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_measure_snapshot(score: float) -> str:
    """Names the band a measure snapshot score falls in."""
    if score < 4.9:
        return "low"
    if score < 38.2:
        return "minimal"
    return "medium"


def normalize_measure_snapshot_code(code: str) -> str:
    """Puts a measure snapshot code in its canonical MS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MS-"):
        return clean
    return f"MS-{clean.replace(' ', '-')}"


def summarize_tiered_query_plan_batches_for_snapshot(items: list[TieredQueryPlanBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_measure_snapshots_from_batch(items: list[TieredQueryPlanBatch]) -> list[MeasureSnapshot]:
    out: list[MeasureSnapshot] = []
    for item in items:
        derived = new_measure_snapshot(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def summarize_measure_snapshot(item: MeasureSnapshot) -> str:
    return tiered_query_plan_batch_bucket(item.effective_value())
