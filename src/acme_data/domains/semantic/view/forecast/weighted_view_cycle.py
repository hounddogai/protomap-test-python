"""Weighted view cycles: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class WeightedViewCycleStatus(StrEnum):
    """Where a weighted view cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedViewCycle:
    """The record of a weighted view cycle and its current status."""

    code: str
    name: str
    country: str
    null_ratio: float
    external_ref: str
    schema_version: int
    rate: float
    priority: int
    contact_email: str
    limit: int
    sequence: int
    status: WeightedViewCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedViewCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedViewCycleStatus) -> bool:
        match self.status:
            case WeightedViewCycleStatus.CREATED:
                match next_:
                    case WeightedViewCycleStatus.RETIRED:
                        return True
                return False
            case WeightedViewCycleStatus.VALIDATED:
                match next_:
                    case WeightedViewCycleStatus.PUBLISHED | WeightedViewCycleStatus.RETIRED:
                        return True
                return False
            case WeightedViewCycleStatus.PUBLISHED:
                return next_ == WeightedViewCycleStatus.RETIRED
        return False

    def move_to(self, next_: WeightedViewCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted view cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'weighted view cycle'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.limit) + float(self.priority), 2)

    def copy(self) -> WeightedViewCycle:
        return WeightedViewCycle(
            code=self.code,
            name=self.name,
            country=self.country,
            null_ratio=self.null_ratio,
            external_ref=self.external_ref,
            schema_version=self.schema_version,
            rate=self.rate,
            priority=self.priority,
            contact_email=self.contact_email,
            limit=self.limit,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_weighted_view_cycle(code: str, name: str) -> WeightedViewCycle:
    """Starts a weighted view cycle in status created."""
    return WeightedViewCycle(
        code=code,
        name=name,
        country="",
        null_ratio=0.0,
        external_ref="",
        schema_version=0,
        rate=0.0,
        priority=0,
        contact_email="",
        limit=0,
        sequence=0,
        status=WeightedViewCycleStatus.CREATED,
    )


class WeightedViewCycleRule(Protocol):
    """A rule a weighted view cycle must pass. Check returns its problems, or none."""

    def check(self, item: WeightedViewCycle) -> list[str]: ...


@dataclass
class WeightedViewCyclePriorityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedViewCycle) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedViewCycleExternalRefLengthRule:
    max_length: int

    def check(self, item: WeightedViewCycle) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedViewCycleRateRangeRule:
    min: float
    max: float

    def check(self, item: WeightedViewCycle) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class WeightedViewCycleNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: WeightedViewCycle) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedViewCycleValidator:
    """Runs every rule of a weighted view cycle."""

    rules: list[WeightedViewCycleRule]

    def validate(self, item: WeightedViewCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedViewCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedViewCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_view_cycle_validator() -> WeightedViewCycleValidator:
    return WeightedViewCycleValidator(
        rules=[WeightedViewCyclePriorityRangeRule(min=80, max=3600), WeightedViewCycleExternalRefLengthRule(max_length=16), WeightedViewCycleRateRangeRule(min=0.9, max=3633.1), WeightedViewCycleNullRatioRangeRule(min=0.5, max=81.3)],
    )


class WeightedViewCycleStore(Protocol):
    """Keeps weighted view cycles by code."""

    def find(self, code: str) -> WeightedViewCycle | None: ...

    def save(self, item: WeightedViewCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedViewCycle]: ...


@dataclass
class MemoryWeightedViewCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedViewCycle]
    order: list[str]

    def find(self, code: str) -> WeightedViewCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedViewCycle) -> None:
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

    def list(self) -> list[WeightedViewCycle]:
        out: list[WeightedViewCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_view_cycle_store() -> WeightedViewCycleStore:
    return MemoryWeightedViewCycleStore(items={}, order=[])


@dataclass
class CachedWeightedViewCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedViewCycleStore
    entries: dict[str, WeightedViewCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedViewCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedViewCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedViewCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedViewCycle]:
        return self.inner.list()


def new_cached_weighted_view_cycle_store(
    inner: MemoryWeightedViewCycleStore,
    ttl: int,
    clock: Clock,
) -> WeightedViewCycleStore:
    return CachedWeightedViewCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class WeightedViewCycleQuery:
    """Selects weighted view cycles. Empty fields match all."""

    country: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedViewCycle) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedViewCycle]) -> list[WeightedViewCycle]:
        matched: list[WeightedViewCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_view_cycles(
    store: WeightedViewCycleStore,
    query: WeightedViewCycleQuery,
) -> list[WeightedViewCycle]:
    return query.apply(store.list())


class WeightedViewCycleModifier(Protocol):
    """One step of the weighted view cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedViewCycle, value: float) -> float: ...


@dataclass
class PercentWeightedViewCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedViewCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryWeightedViewCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: WeightedViewCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedViewCyclePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: WeightedViewCycle, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class MinimumWeightedViewCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedViewCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedWeightedViewCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedViewCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWeightedViewCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedViewCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedViewCycleEngine:
    """Runs the weighted view cycle steps in order and keeps a trace of each."""

    steps: list[WeightedViewCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedViewCycle) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[WeightedViewCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_view_cycle_engine(flags: Registry) -> WeightedViewCycleEngine:
    return WeightedViewCycleEngine(
        steps=[PercentWeightedViewCycleAdjuster(percent=13.5), CountryWeightedViewCycleAdjuster(factors={"south": 1.21, "north": 0.95}), WeightedViewCyclePriorityOffsetAdjuster(weight=0.43), MinimumWeightedViewCycleAdjuster(minimum=8.4), FlaggedWeightedViewCycleAdjuster(flags=flags, flag="weighted-view-cycle-adaptive", percent=-1.9), CapWeightedViewCycleAdjuster(cap=23986.0)],
        trace=[],
        floor=4.3,
        ceiling=88953.3,
    )


def weighted_view_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def weighted_view_cycle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
