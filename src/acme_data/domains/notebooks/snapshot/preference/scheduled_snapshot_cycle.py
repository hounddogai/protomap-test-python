"""Scheduled snapshot cycles: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledSnapshotCycleStatus(StrEnum):
    """Where a scheduled snapshot cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledSnapshotCycle:
    """The record of a scheduled snapshot cycle and its current status."""

    code: str
    name: str
    schema_version: int
    partition: str
    dataset_id: str
    status: ScheduledSnapshotCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSnapshotCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSnapshotCycleStatus) -> bool:
        match self.status:
            case ScheduledSnapshotCycleStatus.PLANNED:
                return next_ == ScheduledSnapshotCycleStatus.SCHEDULED or next_ == ScheduledSnapshotCycleStatus.COMPLETED
            case ScheduledSnapshotCycleStatus.SCHEDULED:
                return next_ == ScheduledSnapshotCycleStatus.COMPLETED
            case ScheduledSnapshotCycleStatus.IN_PROGRESS:
                return next_ == ScheduledSnapshotCycleStatus.COMPLETED or next_ == ScheduledSnapshotCycleStatus.CANCELLED
            case ScheduledSnapshotCycleStatus.COMPLETED:
                match next_:
                    case ScheduledSnapshotCycleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledSnapshotCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled snapshot cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'scheduled snapshot cycle'} {self.code}"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> ScheduledSnapshotCycle:
        return ScheduledSnapshotCycle(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            partition=self.partition,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_snapshot_cycle(code: str, name: str) -> ScheduledSnapshotCycle:
    """Starts a scheduled snapshot cycle in status planned."""
    return ScheduledSnapshotCycle(
        code=code,
        name=name,
        schema_version=0,
        partition="",
        dataset_id="",
        status=ScheduledSnapshotCycleStatus.PLANNED,
    )


class ScheduledSnapshotCycleRule(Protocol):
    """A rule a scheduled snapshot cycle must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledSnapshotCycle) -> list[str]: ...


@dataclass
class ScheduledSnapshotCycleRequiredDatasetIdRule:
    message: str

    def check(self, item: ScheduledSnapshotCycle) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSnapshotCycleCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledSnapshotCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSnapshotCycleRequiredPartitionRule:
    message: str

    def check(self, item: ScheduledSnapshotCycle) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSnapshotCycleValidator:
    """Runs every rule of a scheduled snapshot cycle."""

    rules: list[ScheduledSnapshotCycleRule]

    def validate(self, item: ScheduledSnapshotCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledSnapshotCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledSnapshotCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_snapshot_cycle_validator() -> ScheduledSnapshotCycleValidator:
    return ScheduledSnapshotCycleValidator(
        rules=[ScheduledSnapshotCycleRequiredDatasetIdRule(message="scheduled snapshot cycle needs this field"), ScheduledSnapshotCycleCodeLengthRule(max_length=1000), ScheduledSnapshotCycleRequiredPartitionRule(message="scheduled snapshot cycle needs a value")],
    )


class ScheduledSnapshotCycleStore(Protocol):
    """Keeps scheduled snapshot cycles by code."""

    def find(self, code: str) -> ScheduledSnapshotCycle | None: ...

    def save(self, item: ScheduledSnapshotCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledSnapshotCycle]: ...


@dataclass
class MemoryScheduledSnapshotCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledSnapshotCycle]
    order: list[str]

    def find(self, code: str) -> ScheduledSnapshotCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledSnapshotCycle) -> None:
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

    def list(self) -> list[ScheduledSnapshotCycle]:
        out: list[ScheduledSnapshotCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_snapshot_cycle_store() -> ScheduledSnapshotCycleStore:
    return MemoryScheduledSnapshotCycleStore(items={}, order=[])


@dataclass
class CachedScheduledSnapshotCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledSnapshotCycleStore
    entries: dict[str, ScheduledSnapshotCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledSnapshotCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledSnapshotCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledSnapshotCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledSnapshotCycle]:
        return self.inner.list()


def new_cached_scheduled_snapshot_cycle_store(
    inner: MemoryScheduledSnapshotCycleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledSnapshotCycleStore:
    return CachedScheduledSnapshotCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledSnapshotCycleQuery:
    """Selects scheduled snapshot cycles. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledSnapshotCycle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledSnapshotCycle]) -> list[ScheduledSnapshotCycle]:
        matched: list[ScheduledSnapshotCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_snapshot_cycles(
    store: ScheduledSnapshotCycleStore,
    query: ScheduledSnapshotCycleQuery,
) -> list[ScheduledSnapshotCycle]:
    return query.apply(store.list())


class ScheduledSnapshotCycleAdjuster(Protocol):
    """One step of the scheduled snapshot cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledSnapshotCycle, value: float) -> float: ...


@dataclass
class CapScheduledSnapshotCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledSnapshotCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledSnapshotCycleSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: ScheduledSnapshotCycle, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class RoundingScheduledSnapshotCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledSnapshotCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumScheduledSnapshotCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledSnapshotCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredScheduledSnapshotCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledSnapshotCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedScheduledSnapshotCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledSnapshotCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledSnapshotCycleEngine:
    """Runs the scheduled snapshot cycle steps in order and keeps a trace of each."""

    steps: list[ScheduledSnapshotCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledSnapshotCycle) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledSnapshotCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_snapshot_cycle_engine(flags: Registry) -> ScheduledSnapshotCycleEngine:
    return ScheduledSnapshotCycleEngine(
        steps=[CapScheduledSnapshotCycleAdjuster(cap=5397.0), ScheduledSnapshotCycleSchemaVersionOffsetAdjuster(weight=0.97), RoundingScheduledSnapshotCycleAdjuster(step=0.05), MinimumScheduledSnapshotCycleAdjuster(minimum=22.9), TieredScheduledSnapshotCycleAdjuster(bounds=[4709.0, 6890.0], rates=[0.85, 0.82]), FlaggedScheduledSnapshotCycleAdjuster(flags=flags, flag="scheduled-snapshot-cycle-legacy", percent=-4.5)],
        trace=[],
        floor=0.3,
        ceiling=60286.0,
    )


@dataclass
class ScheduledSnapshotCycleView:
    """How screens and exports show a scheduled snapshot cycle."""

    code_text: str
    name: str
    schema_version: str
    partition: str
    dataset_id: str
    status_label: str


def to_scheduled_snapshot_cycle_view(item: ScheduledSnapshotCycle) -> ScheduledSnapshotCycleView:
    return ScheduledSnapshotCycleView(
        code_text=truncate(item.code, 120),
        name=item.name,
        schema_version=str(item.schema_version),
        partition=truncate(item.partition, 120),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_snapshot_cycle_views(items: list[ScheduledSnapshotCycle]) -> list[ScheduledSnapshotCycleView]:
    views: list[ScheduledSnapshotCycleView] = []
    for item in items:
        views.append(to_scheduled_snapshot_cycle_view(item))
    return views


def sum_scheduled_snapshot_cycle_view(view: ScheduledSnapshotCycleView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


@dataclass
class ScheduledSnapshotCycleManager:
    """Moves scheduled snapshot cycles through their life cycle and keeps a journal of what it did."""

    store: ScheduledSnapshotCycleStore
    validator: ScheduledSnapshotCycleValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledSnapshotCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled snapshot cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledSnapshotCycleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled snapshot cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledSnapshotCycleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled snapshot cycle {code} not found")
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


def new_scheduled_snapshot_cycle_manager(
    store: ScheduledSnapshotCycleStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledSnapshotCycleManager:
    return ScheduledSnapshotCycleManager(
        store=store,
        validator=default_scheduled_snapshot_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_snapshot_cycle_engine(flags),
    )


def classify_scheduled_snapshot_cycle(score: float) -> str:
    """Names the band a scheduled snapshot cycle score falls in."""
    if score < 6.6:
        return "medium"
    if score < 64.0:
        return "critical"
    if score < 77.5:
        return "high"
    return "watch"


def normalize_scheduled_snapshot_cycle_code(code: str) -> str:
    """Puts a scheduled snapshot cycle code in its canonical SSC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSC-"):
        return clean
    return f"SSC-{clean.replace(' ', '-')}"


def scheduled_snapshot_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_snapshot_cycle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
