"""Weighted deployment groups: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class WeightedDeploymentGroupStatus(StrEnum):
    """Where a weighted deployment group is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedDeploymentGroup:
    """A weighted deployment group. Its code is unique within a tenant."""

    code: str
    title: str
    quantity: int
    rate: float
    attempts: int
    floor_value: float
    capacity: int
    status: WeightedDeploymentGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDeploymentGroupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedDeploymentGroupStatus) -> bool:
        match self.status:
            case WeightedDeploymentGroupStatus.DRAFT:
                return next_ == WeightedDeploymentGroupStatus.PENDING or next_ == WeightedDeploymentGroupStatus.ACTIVE
            case WeightedDeploymentGroupStatus.PENDING:
                return next_ == WeightedDeploymentGroupStatus.ACTIVE or next_ == WeightedDeploymentGroupStatus.SUSPENDED
            case WeightedDeploymentGroupStatus.ACTIVE:
                return next_ == WeightedDeploymentGroupStatus.SUSPENDED
            case WeightedDeploymentGroupStatus.SUSPENDED:
                match next_:
                    case WeightedDeploymentGroupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedDeploymentGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted deployment group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted deployment group'} {self.code}"

    def net_total(self) -> float:
        return round(self.floor_value + float(self.attempts), 2)

    def copy(self) -> WeightedDeploymentGroup:
        return WeightedDeploymentGroup(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            rate=self.rate,
            attempts=self.attempts,
            floor_value=self.floor_value,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_deployment_group(code: str, title: str) -> WeightedDeploymentGroup:
    """Starts a weighted deployment group in status draft."""
    return WeightedDeploymentGroup(
        code=code,
        title=title,
        quantity=0,
        rate=0.0,
        attempts=0,
        floor_value=0.0,
        capacity=0,
        status=WeightedDeploymentGroupStatus.DRAFT,
    )


class WeightedDeploymentGroupRule(Protocol):
    """A rule a weighted deployment group must pass. Check returns its problems, or none."""

    def check(self, item: WeightedDeploymentGroup) -> list[str]: ...


@dataclass
class WeightedDeploymentGroupAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: WeightedDeploymentGroup) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class WeightedDeploymentGroupAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WeightedDeploymentGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class WeightedDeploymentGroupTitleLengthRule:
    max_length: int

    def check(self, item: WeightedDeploymentGroup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedDeploymentGroupValidator:
    """Runs every rule of a weighted deployment group."""

    rules: list[WeightedDeploymentGroupRule]

    def validate(self, item: WeightedDeploymentGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedDeploymentGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedDeploymentGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_deployment_group_validator() -> WeightedDeploymentGroupValidator:
    return WeightedDeploymentGroupValidator(
        rules=[WeightedDeploymentGroupAttemptsRangeRule(min=64, max=120), WeightedDeploymentGroupAllowedTitleRule(allowed=[]), WeightedDeploymentGroupTitleLengthRule(max_length=64)],
    )


class WeightedDeploymentGroupStore(Protocol):
    """Keeps weighted deployment groups by code."""

    def find(self, code: str) -> WeightedDeploymentGroup | None: ...

    def save(self, item: WeightedDeploymentGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDeploymentGroup]: ...


@dataclass
class MemoryWeightedDeploymentGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDeploymentGroup]
    order: list[str]

    def find(self, code: str) -> WeightedDeploymentGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDeploymentGroup) -> None:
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

    def list(self) -> list[WeightedDeploymentGroup]:
        out: list[WeightedDeploymentGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_deployment_group_store() -> WeightedDeploymentGroupStore:
    return MemoryWeightedDeploymentGroupStore(items={}, order=[])


@dataclass
class CachedWeightedDeploymentGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDeploymentGroupStore
    entries: dict[str, WeightedDeploymentGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDeploymentGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDeploymentGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDeploymentGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDeploymentGroup]:
        return self.inner.list()


def new_cached_weighted_deployment_group_store(
    inner: MemoryWeightedDeploymentGroupStore,
    ttl: int,
    clock: Clock,
) -> WeightedDeploymentGroupStore:
    return CachedWeightedDeploymentGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDeploymentGroupQuery:
    """Selects weighted deployment groups. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDeploymentGroup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDeploymentGroup]) -> list[WeightedDeploymentGroup]:
        matched: list[WeightedDeploymentGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_deployment_groups(
    store: WeightedDeploymentGroupStore,
    query: WeightedDeploymentGroupQuery,
) -> list[WeightedDeploymentGroup]:
    return query.apply(store.list())


class WeightedDeploymentGroupAdjuster(Protocol):
    """One step of the weighted deployment group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedDeploymentGroup, value: float) -> float: ...


@dataclass
class MinimumWeightedDeploymentGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedDeploymentGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredWeightedDeploymentGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedDeploymentGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapWeightedDeploymentGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedDeploymentGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedDeploymentGroupCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: WeightedDeploymentGroup, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class PercentWeightedDeploymentGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedDeploymentGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedDeploymentGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedDeploymentGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedDeploymentGroupEngine:
    """Runs the weighted deployment group steps in order and keeps a trace of each."""

    steps: list[WeightedDeploymentGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedDeploymentGroup) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedDeploymentGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_deployment_group_engine(flags: Registry) -> WeightedDeploymentGroupEngine:
    return WeightedDeploymentGroupEngine(
        steps=[MinimumWeightedDeploymentGroupAdjuster(minimum=1.6), TieredWeightedDeploymentGroupAdjuster(bounds=[6569.0, 6920.0, 7976.0, 9743.0], rates=[1.15, 1.15, 1.02, 0.98]), CapWeightedDeploymentGroupAdjuster(cap=44086.0), WeightedDeploymentGroupCapacityOffsetAdjuster(weight=1.37), PercentWeightedDeploymentGroupAdjuster(percent=-24.4), FlaggedWeightedDeploymentGroupAdjuster(flags=flags, flag="weighted-deployment-group-adaptive", percent=-3.9)],
        trace=[],
        floor=1.0,
        ceiling=96013.6,
    )


def weighted_deployment_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_deployment_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
