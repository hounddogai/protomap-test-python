"""Seasonal throttle groups: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class SeasonalThrottleGroupStatus(StrEnum):
    """Where a seasonal throttle group is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalThrottleGroup:
    """One seasonal throttle group, with what the planners need to act on it."""

    code: str
    name: str
    weight: float
    pinned: bool
    grace_days: int
    margin: float
    partition: str
    notes: str
    status: SeasonalThrottleGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalThrottleGroupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalThrottleGroupStatus) -> bool:
        match self.status:
            case SeasonalThrottleGroupStatus.PROPOSED:
                return next_ == SeasonalThrottleGroupStatus.REJECTED or next_ == SeasonalThrottleGroupStatus.WITHDRAWN
            case SeasonalThrottleGroupStatus.APPROVED:
                return next_ == SeasonalThrottleGroupStatus.REJECTED or next_ == SeasonalThrottleGroupStatus.WITHDRAWN
            case SeasonalThrottleGroupStatus.REJECTED:
                return next_ == SeasonalThrottleGroupStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalThrottleGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal throttle group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_value(self) -> float:
        return round(self.weight * float(self.grace_days), 2)

    def copy(self) -> SeasonalThrottleGroup:
        return SeasonalThrottleGroup(
            code=self.code,
            name=self.name,
            weight=self.weight,
            pinned=self.pinned,
            grace_days=self.grace_days,
            margin=self.margin,
            partition=self.partition,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_throttle_group(code: str, name: str) -> SeasonalThrottleGroup:
    """Starts a seasonal throttle group in status proposed."""
    return SeasonalThrottleGroup(
        code=code,
        name=name,
        weight=0.0,
        pinned=False,
        grace_days=0,
        margin=0.0,
        partition="",
        notes="",
        status=SeasonalThrottleGroupStatus.PROPOSED,
    )


class SeasonalThrottleGroupRule(Protocol):
    """A rule a seasonal throttle group must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalThrottleGroup) -> list[str]: ...


@dataclass
class SeasonalThrottleGroupWeightRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalThrottleGroup) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class SeasonalThrottleGroupPartitionLengthRule:
    max_length: int

    def check(self, item: SeasonalThrottleGroup) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalThrottleGroupGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalThrottleGroup) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class SeasonalThrottleGroupMarginRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalThrottleGroup) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalThrottleGroupValidator:
    """Runs every rule of a seasonal throttle group."""

    rules: list[SeasonalThrottleGroupRule]

    def validate(self, item: SeasonalThrottleGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalThrottleGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalThrottleGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_throttle_group_validator() -> SeasonalThrottleGroupValidator:
    return SeasonalThrottleGroupValidator(
        rules=[SeasonalThrottleGroupWeightRangeRule(min=1.8, max=2810.2), SeasonalThrottleGroupPartitionLengthRule(max_length=32), SeasonalThrottleGroupGraceDaysRangeRule(min=32, max=32), SeasonalThrottleGroupMarginRangeRule(min=0.7, max=3791.1)],
    )


class SeasonalThrottleGroupStore(Protocol):
    """Keeps seasonal throttle groups by code."""

    def find(self, code: str) -> SeasonalThrottleGroup | None: ...

    def save(self, item: SeasonalThrottleGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalThrottleGroup]: ...


@dataclass
class MemorySeasonalThrottleGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalThrottleGroup]
    order: list[str]

    def find(self, code: str) -> SeasonalThrottleGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalThrottleGroup) -> None:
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

    def list(self) -> list[SeasonalThrottleGroup]:
        out: list[SeasonalThrottleGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_throttle_group_store() -> SeasonalThrottleGroupStore:
    return MemorySeasonalThrottleGroupStore(items={}, order=[])


@dataclass
class CachedSeasonalThrottleGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalThrottleGroupStore
    entries: dict[str, SeasonalThrottleGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalThrottleGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalThrottleGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalThrottleGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalThrottleGroup]:
        return self.inner.list()


def new_cached_seasonal_throttle_group_store(
    inner: MemorySeasonalThrottleGroupStore,
    ttl: int,
    clock: Clock,
) -> SeasonalThrottleGroupStore:
    return CachedSeasonalThrottleGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalThrottleGroupQuery:
    """Selects seasonal throttle groups. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalThrottleGroup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalThrottleGroup]) -> list[SeasonalThrottleGroup]:
        matched: list[SeasonalThrottleGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_throttle_groups(
    store: SeasonalThrottleGroupStore,
    query: SeasonalThrottleGroupQuery,
) -> list[SeasonalThrottleGroup]:
    return query.apply(store.list())


class SeasonalThrottleGroupAdjuster(Protocol):
    """One step of the seasonal throttle group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalThrottleGroup, value: float) -> float: ...


@dataclass
class MinimumSeasonalThrottleGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalThrottleGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSeasonalThrottleGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalThrottleGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedSeasonalThrottleGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalThrottleGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalThrottleGroupGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: SeasonalThrottleGroup, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class CapSeasonalThrottleGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalThrottleGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSeasonalThrottleGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalThrottleGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalThrottleGroupEngine:
    """Runs the seasonal throttle group steps in order and keeps a trace of each."""

    steps: list[SeasonalThrottleGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalThrottleGroup) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalThrottleGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_throttle_group_engine(flags: Registry) -> SeasonalThrottleGroupEngine:
    return SeasonalThrottleGroupEngine(
        steps=[MinimumSeasonalThrottleGroupAdjuster(minimum=30.7), RoundingSeasonalThrottleGroupAdjuster(step=5.0), FlaggedSeasonalThrottleGroupAdjuster(flags=flags, flag="seasonal-throttle-group-default", percent=5.2), SeasonalThrottleGroupGraceDaysOffsetAdjuster(weight=0.25), CapSeasonalThrottleGroupAdjuster(cap=30244.0), TieredSeasonalThrottleGroupAdjuster(bounds=[7900.0, 7952.0], rates=[0.96, 1.01])],
        trace=[],
        floor=1.0,
        ceiling=12472.4,
    )


@dataclass
class SeasonalThrottleGroupManager:
    """Moves seasonal throttle groups through their life cycle and keeps a journal of what it did."""

    store: SeasonalThrottleGroupStore
    validator: SeasonalThrottleGroupValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalThrottleGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal throttle group {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalThrottleGroupStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal throttle group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalThrottleGroupStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal throttle group {code} not found")
        result = self.engine.price(item)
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


def new_seasonal_throttle_group_manager(
    store: SeasonalThrottleGroupStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalThrottleGroupManager:
    return SeasonalThrottleGroupManager(
        store=store,
        validator=default_seasonal_throttle_group_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_throttle_group_engine(flags),
    )


def merge_seasonal_throttle_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_throttle_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
