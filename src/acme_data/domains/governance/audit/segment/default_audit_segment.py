"""Default audit segments: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultAuditSegmentStatus(StrEnum):
    """Where a default audit segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultAuditSegment:
    """A default audit segment as the audit team keeps it."""

    code: str
    name: str
    cost: float
    region: str
    unit: str
    minimum: float
    reviewer: str
    status: DefaultAuditSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultAuditSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultAuditSegmentStatus) -> bool:
        match self.status:
            case DefaultAuditSegmentStatus.IDLE:
                return next_ == DefaultAuditSegmentStatus.STOPPED
            case DefaultAuditSegmentStatus.WARMING:
                match next_:
                    case DefaultAuditSegmentStatus.READY | DefaultAuditSegmentStatus.STOPPED:
                        return True
                return False
            case DefaultAuditSegmentStatus.READY:
                match next_:
                    case DefaultAuditSegmentStatus.DRAINING:
                        return True
                return False
            case DefaultAuditSegmentStatus.DRAINING:
                return next_ == DefaultAuditSegmentStatus.STOPPED
        return False

    def move_to(self, next_: DefaultAuditSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default audit segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default audit segment'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.minimum + self.cost, 2)

    def copy(self) -> DefaultAuditSegment:
        return DefaultAuditSegment(
            code=self.code,
            name=self.name,
            cost=self.cost,
            region=self.region,
            unit=self.unit,
            minimum=self.minimum,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_audit_segment(code: str, name: str) -> DefaultAuditSegment:
    """Starts a default audit segment in status idle."""
    return DefaultAuditSegment(
        code=code,
        name=name,
        cost=0.0,
        region="",
        unit="",
        minimum=0.0,
        reviewer="",
        status=DefaultAuditSegmentStatus.IDLE,
    )


class DefaultAuditSegmentRule(Protocol):
    """A rule a default audit segment must pass. Check returns its problems, or none."""

    def check(self, item: DefaultAuditSegment) -> list[str]: ...


@dataclass
class DefaultAuditSegmentCostRangeRule:
    min: float
    max: float

    def check(self, item: DefaultAuditSegment) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultAuditSegmentNameLengthRule:
    max_length: int

    def check(self, item: DefaultAuditSegment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultAuditSegmentUnitLengthRule:
    max_length: int

    def check(self, item: DefaultAuditSegment) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultAuditSegmentValidator:
    """Runs every rule of a default audit segment."""

    rules: list[DefaultAuditSegmentRule]

    def validate(self, item: DefaultAuditSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultAuditSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultAuditSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_audit_segment_validator() -> DefaultAuditSegmentValidator:
    return DefaultAuditSegmentValidator(
        rules=[DefaultAuditSegmentCostRangeRule(min=4.0, max=3280.1), DefaultAuditSegmentNameLengthRule(max_length=80), DefaultAuditSegmentUnitLengthRule(max_length=80)],
    )


class DefaultAuditSegmentStore(Protocol):
    """Keeps default audit segments by code."""

    def find(self, code: str) -> DefaultAuditSegment | None: ...

    def save(self, item: DefaultAuditSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultAuditSegment]: ...


@dataclass
class MemoryDefaultAuditSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultAuditSegment]
    order: list[str]

    def find(self, code: str) -> DefaultAuditSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultAuditSegment) -> None:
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

    def list(self) -> list[DefaultAuditSegment]:
        out: list[DefaultAuditSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_audit_segment_store() -> DefaultAuditSegmentStore:
    return MemoryDefaultAuditSegmentStore(items={}, order=[])


@dataclass
class CachedDefaultAuditSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultAuditSegmentStore
    entries: dict[str, DefaultAuditSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultAuditSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultAuditSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultAuditSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultAuditSegment]:
        return self.inner.list()


def new_cached_default_audit_segment_store(
    inner: MemoryDefaultAuditSegmentStore,
    ttl: int,
    clock: Clock,
) -> DefaultAuditSegmentStore:
    return CachedDefaultAuditSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultAuditSegmentQuery:
    """Selects default audit segments. Empty fields match all."""

    region: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultAuditSegment) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultAuditSegment]) -> list[DefaultAuditSegment]:
        matched: list[DefaultAuditSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_audit_segments(
    store: DefaultAuditSegmentStore,
    query: DefaultAuditSegmentQuery,
) -> list[DefaultAuditSegment]:
    return query.apply(store.list())


class DefaultAuditSegmentStep(Protocol):
    """One step of the default audit segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultAuditSegment, value: float) -> float: ...


@dataclass
class RoundingDefaultAuditSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultAuditSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionDefaultAuditSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: DefaultAuditSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultAuditSegmentCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: DefaultAuditSegment, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class TieredDefaultAuditSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultAuditSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentDefaultAuditSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultAuditSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDefaultAuditSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultAuditSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultAuditSegmentEngine:
    """Runs the default audit segment steps in order and keeps a trace of each."""

    steps: list[DefaultAuditSegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultAuditSegment) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultAuditSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_audit_segment_engine(flags: Registry) -> DefaultAuditSegmentEngine:
    return DefaultAuditSegmentEngine(
        steps=[RoundingDefaultAuditSegmentAdjuster(step=0.1), RegionDefaultAuditSegmentAdjuster(factors={"online": 0.93}), DefaultAuditSegmentCostOffsetAdjuster(weight=0.19), TieredDefaultAuditSegmentAdjuster(bounds=[2771.0, 2797.0, 9384.0], rates=[0.82, 1.2, 1.05]), PercentDefaultAuditSegmentAdjuster(percent=-8.9), FlaggedDefaultAuditSegmentAdjuster(flags=flags, flag="default-audit-segment-fallback", percent=-6.3)],
        trace=[],
        floor=3.5,
        ceiling=21577.2,
    )


def default_audit_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def default_audit_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85578.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85578.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_default_audit_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-audit-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
