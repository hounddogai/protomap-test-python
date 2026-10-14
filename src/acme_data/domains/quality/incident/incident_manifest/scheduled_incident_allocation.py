"""Scheduled incident allocations: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduledIncidentAllocationStatus(StrEnum):
    """Where a scheduled incident allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledIncidentAllocation:
    """One scheduled incident allocation, with what the planners need to act on it."""

    code: str
    name: str
    timezone: str
    threshold: float
    drift: float
    description: str
    external_ref: str
    duration_minutes: int
    status: ScheduledIncidentAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledIncidentAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledIncidentAllocationStatus) -> bool:
        match self.status:
            case ScheduledIncidentAllocationStatus.DRAFT:
                return next_ == ScheduledIncidentAllocationStatus.PENDING or next_ == ScheduledIncidentAllocationStatus.SUSPENDED
            case ScheduledIncidentAllocationStatus.PENDING:
                match next_:
                    case ScheduledIncidentAllocationStatus.SUSPENDED:
                        return True
                return False
            case ScheduledIncidentAllocationStatus.ACTIVE:
                match next_:
                    case ScheduledIncidentAllocationStatus.CLOSED:
                        return True
                return False
            case ScheduledIncidentAllocationStatus.SUSPENDED:
                match next_:
                    case ScheduledIncidentAllocationStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledIncidentAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled incident allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_value(self) -> float:
        return round(self.threshold - self.drift, 2)

    def copy(self) -> ScheduledIncidentAllocation:
        return ScheduledIncidentAllocation(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            threshold=self.threshold,
            drift=self.drift,
            description=self.description,
            external_ref=self.external_ref,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_incident_allocation(code: str, name: str) -> ScheduledIncidentAllocation:
    """Starts a scheduled incident allocation in status draft."""
    return ScheduledIncidentAllocation(
        code=code,
        name=name,
        timezone="",
        threshold=0.0,
        drift=0.0,
        description="",
        external_ref="",
        duration_minutes=0,
        status=ScheduledIncidentAllocationStatus.DRAFT,
    )


class ScheduledIncidentAllocationRule(Protocol):
    """A rule a scheduled incident allocation must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledIncidentAllocation) -> list[str]: ...


@dataclass
class ScheduledIncidentAllocationRequiredDescriptionRule:
    message: str

    def check(self, item: ScheduledIncidentAllocation) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledIncidentAllocationDescriptionLengthRule:
    max_length: int

    def check(self, item: ScheduledIncidentAllocation) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledIncidentAllocationDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledIncidentAllocation) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class ScheduledIncidentAllocationAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: ScheduledIncidentAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is duplicated"]
        return []


@dataclass
class ScheduledIncidentAllocationRequiredNameRule:
    message: str

    def check(self, item: ScheduledIncidentAllocation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledIncidentAllocationValidator:
    """Runs every rule of a scheduled incident allocation."""

    rules: list[ScheduledIncidentAllocationRule]

    def validate(self, item: ScheduledIncidentAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledIncidentAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledIncidentAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_incident_allocation_validator() -> ScheduledIncidentAllocationValidator:
    return ScheduledIncidentAllocationValidator(
        rules=[ScheduledIncidentAllocationRequiredDescriptionRule(message="scheduled incident allocation needs a value"), ScheduledIncidentAllocationDescriptionLengthRule(max_length=32), ScheduledIncidentAllocationDurationMinutesRangeRule(min=80, max=3600), ScheduledIncidentAllocationAllowedDescriptionRule(allowed=["capped", "default", "pending"]), ScheduledIncidentAllocationRequiredNameRule(message="scheduled incident allocation needs a value")],
    )


class ScheduledIncidentAllocationStore(Protocol):
    """Keeps scheduled incident allocations by code."""

    def find(self, code: str) -> ScheduledIncidentAllocation | None: ...

    def save(self, item: ScheduledIncidentAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledIncidentAllocation]: ...


@dataclass
class MemoryScheduledIncidentAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledIncidentAllocation]
    order: list[str]

    def find(self, code: str) -> ScheduledIncidentAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledIncidentAllocation) -> None:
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

    def list(self) -> list[ScheduledIncidentAllocation]:
        out: list[ScheduledIncidentAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_incident_allocation_store() -> ScheduledIncidentAllocationStore:
    return MemoryScheduledIncidentAllocationStore(items={}, order=[])


@dataclass
class CachedScheduledIncidentAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledIncidentAllocationStore
    entries: dict[str, ScheduledIncidentAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledIncidentAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledIncidentAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledIncidentAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledIncidentAllocation]:
        return self.inner.list()


def new_cached_scheduled_incident_allocation_store(
    inner: MemoryScheduledIncidentAllocationStore,
    ttl: int,
    clock: Clock,
) -> ScheduledIncidentAllocationStore:
    return CachedScheduledIncidentAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledIncidentAllocationQuery:
    """Selects scheduled incident allocations. Empty fields match all."""

    name: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledIncidentAllocation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledIncidentAllocation]) -> list[ScheduledIncidentAllocation]:
        matched: list[ScheduledIncidentAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_incident_allocations(
    store: ScheduledIncidentAllocationStore,
    query: ScheduledIncidentAllocationQuery,
) -> list[ScheduledIncidentAllocation]:
    return query.apply(store.list())


class ScheduledIncidentAllocationAdjuster(Protocol):
    """One step of the scheduled incident allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledIncidentAllocation, value: float) -> float: ...


@dataclass
class TieredScheduledIncidentAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledIncidentAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentScheduledIncidentAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledIncidentAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledIncidentAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledIncidentAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledIncidentAllocationDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: ScheduledIncidentAllocation, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class CapScheduledIncidentAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledIncidentAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledIncidentAllocationEngine:
    """Runs the scheduled incident allocation steps in order and keeps a trace of each."""

    steps: list[ScheduledIncidentAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledIncidentAllocation) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[ScheduledIncidentAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_incident_allocation_engine() -> ScheduledIncidentAllocationEngine:
    return ScheduledIncidentAllocationEngine(
        steps=[TieredScheduledIncidentAllocationAdjuster(bounds=[4764.0, 7830.0], rates=[0.88, 1.15]), PercentScheduledIncidentAllocationAdjuster(percent=3.6), RoundingScheduledIncidentAllocationAdjuster(step=5.0), ScheduledIncidentAllocationDurationMinutesOffsetAdjuster(weight=1.05), CapScheduledIncidentAllocationAdjuster(cap=16681.0)],
        trace=[],
        floor=3.2,
        ceiling=87040.2,
    )


@dataclass
class ScheduledIncidentAllocationView:
    """How screens and exports show a scheduled incident allocation."""

    code: str
    name: str
    timezone: str
    threshold: str
    drift_text: str
    description: str
    external_ref_text: str
    duration_minutes_text: str
    status_label: str


def to_scheduled_incident_allocation_view(item: ScheduledIncidentAllocation) -> ScheduledIncidentAllocationView:
    return ScheduledIncidentAllocationView(
        code=item.code,
        name=item.name,
        timezone=truncate(item.timezone, 80),
        threshold=format(item.threshold, ".2f"),
        drift_text=format(item.drift, ".2f"),
        description=item.description,
        external_ref_text=item.external_ref,
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_incident_allocation_views(
    items: list[ScheduledIncidentAllocation],
) -> list[ScheduledIncidentAllocationView]:
    views: list[ScheduledIncidentAllocationView] = []
    for item in items:
        views.append(to_scheduled_incident_allocation_view(item))
    return views


def sum_scheduled_incident_allocation_view(view: ScheduledIncidentAllocationView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_drift = float(view.drift_text)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return parsed_threshold + parsed_drift + float(parsed_duration_minutes)


def scheduled_incident_allocation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_scheduled_incident_allocation(score: float) -> str:
    """Names the band a scheduled incident allocation score falls in."""
    if score < 57.4:
        return "minimal"
    if score < 76.4:
        return "critical"
    return "watch"


def merge_scheduled_incident_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
