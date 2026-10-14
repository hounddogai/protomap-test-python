"""Primary partition plan targets: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class PrimaryPartitionPlanTargetStatus(StrEnum):
    """Where a primary partition plan target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryPartitionPlanTarget:
    """The record of a primary partition plan target and its current status."""

    code: str
    title: str
    timezone: str
    weight: float
    ends_at: int
    amount: float
    partition: str
    category: str
    row_count: int
    maximum: float
    status: PrimaryPartitionPlanTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryPartitionPlanTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryPartitionPlanTargetStatus) -> bool:
        match self.status:
            case PrimaryPartitionPlanTargetStatus.OPEN:
                return next_ == PrimaryPartitionPlanTargetStatus.RESOLVED
            case PrimaryPartitionPlanTargetStatus.IN_REVIEW:
                return next_ == PrimaryPartitionPlanTargetStatus.RESOLVED or next_ == PrimaryPartitionPlanTargetStatus.ARCHIVED
            case PrimaryPartitionPlanTargetStatus.RESOLVED:
                match next_:
                    case PrimaryPartitionPlanTargetStatus.REOPENED | PrimaryPartitionPlanTargetStatus.ARCHIVED:
                        return True
                return False
            case PrimaryPartitionPlanTargetStatus.REOPENED:
                match next_:
                    case PrimaryPartitionPlanTargetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryPartitionPlanTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary partition plan target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_exposure(self) -> float:
        return round(self.amount - float(self.ends_at), 2)

    def copy(self) -> PrimaryPartitionPlanTarget:
        return PrimaryPartitionPlanTarget(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            weight=self.weight,
            ends_at=self.ends_at,
            amount=self.amount,
            partition=self.partition,
            category=self.category,
            row_count=self.row_count,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_partition_plan_target(code: str, title: str) -> PrimaryPartitionPlanTarget:
    """Starts a primary partition plan target in status open."""
    return PrimaryPartitionPlanTarget(
        code=code,
        title=title,
        timezone="",
        weight=0.0,
        ends_at=0,
        amount=0.0,
        partition="",
        category="",
        row_count=0,
        maximum=0.0,
        status=PrimaryPartitionPlanTargetStatus.OPEN,
    )


class PrimaryPartitionPlanTargetRule(Protocol):
    """A rule a primary partition plan target must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryPartitionPlanTarget) -> list[str]: ...


@dataclass
class PrimaryPartitionPlanTargetAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: PrimaryPartitionPlanTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is blocked"]
        return []


@dataclass
class PrimaryPartitionPlanTargetRequiredTimezoneRule:
    message: str

    def check(self, item: PrimaryPartitionPlanTarget) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryPartitionPlanTargetEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryPartitionPlanTarget) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class PrimaryPartitionPlanTargetPartitionLengthRule:
    max_length: int

    def check(self, item: PrimaryPartitionPlanTarget) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryPartitionPlanTargetCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryPartitionPlanTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryPartitionPlanTargetValidator:
    """Runs every rule of a primary partition plan target."""

    rules: list[PrimaryPartitionPlanTargetRule]

    def validate(self, item: PrimaryPartitionPlanTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryPartitionPlanTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryPartitionPlanTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_partition_plan_target_validator() -> PrimaryPartitionPlanTargetValidator:
    return PrimaryPartitionPlanTargetValidator(
        rules=[PrimaryPartitionPlanTargetAllowedTimezoneRule(allowed=[]), PrimaryPartitionPlanTargetRequiredTimezoneRule(message="primary partition plan target needs this field"), PrimaryPartitionPlanTargetEndsAtRangeRule(min=64, max=1000), PrimaryPartitionPlanTargetPartitionLengthRule(max_length=1000), PrimaryPartitionPlanTargetCodeLengthRule(max_length=255)],
    )


class PrimaryPartitionPlanTargetStore(Protocol):
    """Keeps primary partition plan targets by code."""

    def find(self, code: str) -> PrimaryPartitionPlanTarget | None: ...

    def save(self, item: PrimaryPartitionPlanTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryPartitionPlanTarget]: ...


@dataclass
class MemoryPrimaryPartitionPlanTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryPartitionPlanTarget]
    order: list[str]

    def find(self, code: str) -> PrimaryPartitionPlanTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryPartitionPlanTarget) -> None:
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

    def list(self) -> list[PrimaryPartitionPlanTarget]:
        out: list[PrimaryPartitionPlanTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_partition_plan_target_store() -> PrimaryPartitionPlanTargetStore:
    return MemoryPrimaryPartitionPlanTargetStore(items={}, order=[])


@dataclass
class CachedPrimaryPartitionPlanTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryPartitionPlanTargetStore
    entries: dict[str, PrimaryPartitionPlanTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryPartitionPlanTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryPartitionPlanTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryPartitionPlanTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryPartitionPlanTarget]:
        return self.inner.list()


def new_cached_primary_partition_plan_target_store(
    inner: MemoryPrimaryPartitionPlanTargetStore,
    ttl: int,
    clock: Clock,
) -> PrimaryPartitionPlanTargetStore:
    return CachedPrimaryPartitionPlanTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryPartitionPlanTargetQuery:
    """Selects primary partition plan targets. Empty fields match all."""

    category: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryPartitionPlanTarget) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryPartitionPlanTarget]) -> list[PrimaryPartitionPlanTarget]:
        matched: list[PrimaryPartitionPlanTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_partition_plan_targets(
    store: PrimaryPartitionPlanTargetStore,
    query: PrimaryPartitionPlanTargetQuery,
) -> list[PrimaryPartitionPlanTarget]:
    return query.apply(store.list())


class PrimaryPartitionPlanTargetModifier(Protocol):
    """One step of the primary partition plan target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryPartitionPlanTarget, value: float) -> float: ...


@dataclass
class CapPrimaryPartitionPlanTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryPartitionPlanTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPrimaryPartitionPlanTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryPartitionPlanTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentPrimaryPartitionPlanTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryPartitionPlanTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryPartitionPlanTargetMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: PrimaryPartitionPlanTarget, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class CategoryPrimaryPartitionPlanTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: PrimaryPartitionPlanTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryPartitionPlanTargetEngine:
    """Runs the primary partition plan target steps in order and keeps a trace of each."""

    steps: list[PrimaryPartitionPlanTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryPartitionPlanTarget) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryPartitionPlanTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_partition_plan_target_engine(flags: Registry) -> PrimaryPartitionPlanTargetEngine:
    return PrimaryPartitionPlanTargetEngine(
        steps=[CapPrimaryPartitionPlanTargetAdjuster(cap=9201.0), FlaggedPrimaryPartitionPlanTargetAdjuster(flags=flags, flag="primary-partition-plan-target-rolling", percent=-0.2), PercentPrimaryPartitionPlanTargetAdjuster(percent=5.9), PrimaryPartitionPlanTargetMaximumOffsetAdjuster(weight=0.9), CategoryPrimaryPartitionPlanTargetAdjuster(factors={"online": 0.82, "south": 1.05})],
        trace=[],
        floor=2.5,
        ceiling=29653.4,
    )


def primary_partition_plan_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_primary_partition_plan_target(score: float) -> str:
    """Names the band a primary partition plan target score falls in."""
    if score < 34.9:
        return "ok"
    if score < 80.5:
        return "elevated"
    if score < 99.4:
        return "critical"
    return "high"
