"""Dimension profiles: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DimensionProfileStatus(StrEnum):
    """Where a dimension profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DimensionProfile:
    """A dimension profile as the dimension team keeps it."""

    code: str
    title: str
    row_count: int
    capacity: int
    batch_size: int
    country: str
    accuracy: float
    segment: str
    approved: bool
    status: DimensionProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DimensionProfileStatus) -> bool:
        match self.status:
            case DimensionProfileStatus.IDLE:
                match next_:
                    case DimensionProfileStatus.WARMING | DimensionProfileStatus.STOPPED:
                        return True
                return False
            case DimensionProfileStatus.WARMING:
                return next_ == DimensionProfileStatus.READY or next_ == DimensionProfileStatus.STOPPED
            case DimensionProfileStatus.READY:
                match next_:
                    case DimensionProfileStatus.DRAINING | DimensionProfileStatus.STOPPED:
                        return True
                return False
            case DimensionProfileStatus.DRAINING:
                return next_ == DimensionProfileStatus.STOPPED
        return False

    def move_to(self, next_: DimensionProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_value(self) -> float:
        return round(float(self.capacity) + self.accuracy, 2)

    def copy(self) -> DimensionProfile:
        return DimensionProfile(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            capacity=self.capacity,
            batch_size=self.batch_size,
            country=self.country,
            accuracy=self.accuracy,
            segment=self.segment,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_dimension_profile(code: str, title: str) -> DimensionProfile:
    """Starts a dimension profile in status idle."""
    return DimensionProfile(
        code=code,
        title=title,
        row_count=0,
        capacity=0,
        batch_size=0,
        country="",
        accuracy=0.0,
        segment="",
        approved=False,
        status=DimensionProfileStatus.IDLE,
    )


class DimensionProfileRule(Protocol):
    """A rule a dimension profile must pass. Check returns its problems, or none."""

    def check(self, item: DimensionProfile) -> list[str]: ...


@dataclass
class DimensionProfileApprovedGuardRule:
    limit: int

    def check(self, item: DimensionProfile) -> list[str]:
        if item.approved and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while approved"]
        return []


@dataclass
class DimensionProfileRequiredCodeRule:
    message: str

    def check(self, item: DimensionProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionProfileCodePrefixRule:
    prefix: str

    def check(self, item: DimensionProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionProfileSegmentLengthRule:
    max_length: int

    def check(self, item: DimensionProfile) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionProfileValidator:
    """Runs every rule of a dimension profile."""

    rules: list[DimensionProfileRule]

    def validate(self, item: DimensionProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_profile_validator() -> DimensionProfileValidator:
    return DimensionProfileValidator(
        rules=[DimensionProfileApprovedGuardRule(limit=3600), DimensionProfileRequiredCodeRule(message="dimension profile needs this field"), DimensionProfileCodePrefixRule(prefix="Q"), DimensionProfileSegmentLengthRule(max_length=1000)],
    )


class DimensionProfileStore(Protocol):
    """Keeps dimension profiles by code."""

    def find(self, code: str) -> DimensionProfile | None: ...

    def save(self, item: DimensionProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionProfile]: ...


@dataclass
class MemoryDimensionProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionProfile]
    order: list[str]

    def find(self, code: str) -> DimensionProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionProfile) -> None:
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

    def list(self) -> list[DimensionProfile]:
        out: list[DimensionProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_profile_store() -> DimensionProfileStore:
    return MemoryDimensionProfileStore(items={}, order=[])


@dataclass
class CachedDimensionProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionProfileStore
    entries: dict[str, DimensionProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionProfile]:
        return self.inner.list()


def new_cached_dimension_profile_store(
    inner: MemoryDimensionProfileStore,
    ttl: int,
    clock: Clock,
) -> DimensionProfileStore:
    return CachedDimensionProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionProfileQuery:
    """Selects dimension profiles. Empty fields match all."""

    country: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionProfile) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionProfile]) -> list[DimensionProfile]:
        matched: list[DimensionProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_profiles(store: DimensionProfileStore, query: DimensionProfileQuery) -> list[DimensionProfile]:
    return query.apply(store.list())


class DimensionProfileAdjuster(Protocol):
    """One step of the dimension profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionProfile, value: float) -> float: ...


@dataclass
class DimensionProfileRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: DimensionProfile, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class TieredDimensionProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DimensionProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryDimensionProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: DimensionProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DimensionProfileEngine:
    """Runs the dimension profile steps in order and keeps a trace of each."""

    steps: list[DimensionProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DimensionProfile) -> float:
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

    def evaluate_all(self, items: list[DimensionProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_dimension_profile_engine() -> DimensionProfileEngine:
    return DimensionProfileEngine(
        steps=[DimensionProfileRowCountOffsetAdjuster(weight=1.23), TieredDimensionProfileAdjuster(bounds=[1962.0, 3957.0], rates=[1.19, 0.92]), CountryDimensionProfileAdjuster(factors={"retail": 1.14, "central": 1.39, "east": 1.0})],
        trace=[],
        floor=2.3,
        ceiling=16813.0,
    )


@dataclass
class DimensionProfileView:
    """How screens and exports show a dimension profile."""

    code: str
    title: str
    row_count: str
    capacity: str
    batch_size: str
    country: str
    accuracy_text: str
    segment: str
    approved: str
    status_label: str


def to_dimension_profile_view(item: DimensionProfile) -> DimensionProfileView:
    return DimensionProfileView(
        code=truncate(item.code, 40),
        title=item.title,
        row_count=str(item.row_count),
        capacity=str(item.capacity),
        batch_size=str(item.batch_size),
        country=item.country,
        accuracy_text=format(item.accuracy, ".2f"),
        segment=truncate(item.segment, 80),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_dimension_profile_views(items: list[DimensionProfile]) -> list[DimensionProfileView]:
    views: list[DimensionProfileView] = []
    for item in items:
        views.append(to_dimension_profile_view(item))
    return views


def sum_dimension_profile_view(view: DimensionProfileView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_capacity = int(view.capacity)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_row_count) + float(parsed_capacity) + float(parsed_batch_size)


@dataclass
class DimensionProfileDesk:
    """Moves dimension profiles through their life cycle and keeps a journal of what it did."""

    store: DimensionProfileStore
    validator: DimensionProfileValidator
    clock: Clock
    journal: list[str]
    engine: DimensionProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionProfileStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionProfileStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension profile {code} not found")
        result = self.engine.run(item)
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


def new_dimension_profile_desk(store: DimensionProfileStore, clock: Clock) -> DimensionProfileDesk:
    return DimensionProfileDesk(
        store=store,
        validator=default_dimension_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_dimension_profile_engine(),
    )


def dimension_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classify_dimension_profile(score: float) -> str:
    """Names the band a dimension profile score falls in."""
    if score < 48.9:
        return "watch"
    if score < 93.7:
        return "medium"
    return "critical"


def dimension_profile_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
