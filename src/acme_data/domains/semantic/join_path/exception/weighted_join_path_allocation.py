"""Weighted join path allocations: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedJoinPathAllocationStatus(StrEnum):
    """Where a weighted join path allocation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedJoinPathAllocation:
    """A weighted join path allocation. Its code is unique within a tenant."""

    code: str
    title: str
    accuracy: float
    starts_at: int
    freshness_hours: int
    duration_minutes: int
    schema_version: int
    unit: str
    status: WeightedJoinPathAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedJoinPathAllocationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedJoinPathAllocationStatus) -> bool:
        match self.status:
            case WeightedJoinPathAllocationStatus.NEW:
                return next_ == WeightedJoinPathAllocationStatus.QUEUED or next_ == WeightedJoinPathAllocationStatus.DONE
            case WeightedJoinPathAllocationStatus.QUEUED:
                match next_:
                    case WeightedJoinPathAllocationStatus.RUNNING:
                        return True
                return False
            case WeightedJoinPathAllocationStatus.RUNNING:
                match next_:
                    case WeightedJoinPathAllocationStatus.DONE | WeightedJoinPathAllocationStatus.FAILED:
                        return True
                return False
            case WeightedJoinPathAllocationStatus.DONE:
                return next_ == WeightedJoinPathAllocationStatus.FAILED
        return False

    def move_to(self, next_: WeightedJoinPathAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted join path allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'weighted join path allocation'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.schema_version) * float(self.duration_minutes), 2)

    def copy(self) -> WeightedJoinPathAllocation:
        return WeightedJoinPathAllocation(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            starts_at=self.starts_at,
            freshness_hours=self.freshness_hours,
            duration_minutes=self.duration_minutes,
            schema_version=self.schema_version,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_join_path_allocation(code: str, title: str) -> WeightedJoinPathAllocation:
    """Starts a weighted join path allocation in status new."""
    return WeightedJoinPathAllocation(
        code=code,
        title=title,
        accuracy=0.0,
        starts_at=0,
        freshness_hours=0,
        duration_minutes=0,
        schema_version=0,
        unit="",
        status=WeightedJoinPathAllocationStatus.NEW,
    )


class WeightedJoinPathAllocationRule(Protocol):
    """A rule a weighted join path allocation must pass. Check returns its problems, or none."""

    def check(self, item: WeightedJoinPathAllocation) -> list[str]: ...


@dataclass
class WeightedJoinPathAllocationRequiredCodeRule:
    message: str

    def check(self, item: WeightedJoinPathAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedJoinPathAllocationRequiredUnitRule:
    message: str

    def check(self, item: WeightedJoinPathAllocation) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedJoinPathAllocationStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedJoinPathAllocation) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class WeightedJoinPathAllocationValidator:
    """Runs every rule of a weighted join path allocation."""

    rules: list[WeightedJoinPathAllocationRule]

    def validate(self, item: WeightedJoinPathAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedJoinPathAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedJoinPathAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_join_path_allocation_validator() -> WeightedJoinPathAllocationValidator:
    return WeightedJoinPathAllocationValidator(
        rules=[WeightedJoinPathAllocationRequiredCodeRule(message="weighted join path allocation needs this field"), WeightedJoinPathAllocationRequiredUnitRule(message="weighted join path allocation needs a value"), WeightedJoinPathAllocationStartsAtRangeRule(min=255, max=86400)],
    )


class WeightedJoinPathAllocationStore(Protocol):
    """Keeps weighted join path allocations by code."""

    def find(self, code: str) -> WeightedJoinPathAllocation | None: ...

    def save(self, item: WeightedJoinPathAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedJoinPathAllocation]: ...


@dataclass
class MemoryWeightedJoinPathAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedJoinPathAllocation]
    order: list[str]

    def find(self, code: str) -> WeightedJoinPathAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedJoinPathAllocation) -> None:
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

    def list(self) -> list[WeightedJoinPathAllocation]:
        out: list[WeightedJoinPathAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_join_path_allocation_store() -> WeightedJoinPathAllocationStore:
    return MemoryWeightedJoinPathAllocationStore(items={}, order=[])


@dataclass
class CachedWeightedJoinPathAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedJoinPathAllocationStore
    entries: dict[str, WeightedJoinPathAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedJoinPathAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedJoinPathAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedJoinPathAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedJoinPathAllocation]:
        return self.inner.list()


def new_cached_weighted_join_path_allocation_store(
    inner: MemoryWeightedJoinPathAllocationStore,
    ttl: int,
    clock: Clock,
) -> WeightedJoinPathAllocationStore:
    return CachedWeightedJoinPathAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedJoinPathAllocationQuery:
    """Selects weighted join path allocations. Empty fields match all."""

    unit: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedJoinPathAllocation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedJoinPathAllocation]) -> list[WeightedJoinPathAllocation]:
        matched: list[WeightedJoinPathAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_join_path_allocations(
    store: WeightedJoinPathAllocationStore,
    query: WeightedJoinPathAllocationQuery,
) -> list[WeightedJoinPathAllocation]:
    return query.apply(store.list())


class WeightedJoinPathAllocationModifier(Protocol):
    """One step of the weighted join path allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedJoinPathAllocation, value: float) -> float: ...


@dataclass
class FlaggedWeightedJoinPathAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedJoinPathAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWeightedJoinPathAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedJoinPathAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitWeightedJoinPathAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: WeightedJoinPathAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapWeightedJoinPathAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedJoinPathAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentWeightedJoinPathAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedJoinPathAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWeightedJoinPathAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedJoinPathAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedJoinPathAllocationEngine:
    """Runs the weighted join path allocation steps in order and keeps a trace of each."""

    steps: list[WeightedJoinPathAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedJoinPathAllocation) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedJoinPathAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_join_path_allocation_engine(flags: Registry) -> WeightedJoinPathAllocationEngine:
    return WeightedJoinPathAllocationEngine(
        steps=[FlaggedWeightedJoinPathAllocationAdjuster(flags=flags, flag="weighted-join-path-allocation-legacy", percent=2.0), RoundingWeightedJoinPathAllocationAdjuster(step=1.0), UnitWeightedJoinPathAllocationAdjuster(factors={"retail": 1.37, "online": 0.76, "west": 0.72}), CapWeightedJoinPathAllocationAdjuster(cap=47201.0), PercentWeightedJoinPathAllocationAdjuster(percent=11.2), TieredWeightedJoinPathAllocationAdjuster(bounds=[6006.0, 9314.0, 9882.0], rates=[1.06, 1.16, 0.85])],
        trace=[],
        floor=4.2,
        ceiling=64214.8,
    )


@dataclass
class WeightedJoinPathAllocationView:
    """How screens and exports show a weighted join path allocation."""

    code_text: str
    title: str
    accuracy: str
    starts_at: str
    freshness_hours: str
    duration_minutes: str
    schema_version_text: str
    unit_text: str
    status_label: str


def to_weighted_join_path_allocation_view(item: WeightedJoinPathAllocation) -> WeightedJoinPathAllocationView:
    return WeightedJoinPathAllocationView(
        code_text=item.code,
        title=item.title,
        accuracy=format(item.accuracy, ".2f"),
        starts_at=str(item.starts_at),
        freshness_hours=str(item.freshness_hours),
        duration_minutes=str(item.duration_minutes),
        schema_version_text=str(item.schema_version),
        unit_text=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_join_path_allocation_views(
    items: list[WeightedJoinPathAllocation],
) -> list[WeightedJoinPathAllocationView]:
    views: list[WeightedJoinPathAllocationView] = []
    for item in items:
        views.append(to_weighted_join_path_allocation_view(item))
    return views


def sum_weighted_join_path_allocation_view(view: WeightedJoinPathAllocationView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_starts_at = int(view.starts_at)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_accuracy + float(parsed_starts_at) + float(parsed_freshness_hours)


def classify_weighted_join_path_allocation(score: float) -> str:
    """Names the band a weighted join path allocation score falls in."""
    if score < 1.4:
        return "elevated"
    if score < 3.7:
        return "watch"
    if score < 51.1:
        return "low"
    return "critical"


def probe_weighted_join_path_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-join-path-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_join_path_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def weighted_join_path_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62967.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62967.0:
            break
        spent += amount
        accepted += 1
    return accepted
