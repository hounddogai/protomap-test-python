"""Regional consumer lag segments: the record, its validation rules, stores, calculation, views, and policies."""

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
from acme_data.kit.text import normalize, truncate


class RegionalConsumerLagSegmentStatus(StrEnum):
    """Where a regional consumer lag segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalConsumerLagSegment:
    """A regional consumer lag segment as the consumer lag team keeps it."""

    code: str
    label: str
    reviewer: str
    drift: float
    capacity: int
    updated_at: int
    duration_minutes: int
    ceiling: float
    status: RegionalConsumerLagSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalConsumerLagSegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalConsumerLagSegmentStatus) -> bool:
        match self.status:
            case RegionalConsumerLagSegmentStatus.PROPOSED:
                return next_ == RegionalConsumerLagSegmentStatus.REJECTED
            case RegionalConsumerLagSegmentStatus.APPROVED:
                match next_:
                    case RegionalConsumerLagSegmentStatus.REJECTED | RegionalConsumerLagSegmentStatus.WITHDRAWN:
                        return True
                return False
            case RegionalConsumerLagSegmentStatus.REJECTED:
                match next_:
                    case RegionalConsumerLagSegmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalConsumerLagSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional consumer lag segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_load(self) -> float:
        return round(float(self.duration_minutes) - self.ceiling, 2)

    def copy(self) -> RegionalConsumerLagSegment:
        return RegionalConsumerLagSegment(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            drift=self.drift,
            capacity=self.capacity,
            updated_at=self.updated_at,
            duration_minutes=self.duration_minutes,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_consumer_lag_segment(code: str, label: str) -> RegionalConsumerLagSegment:
    """Starts a regional consumer lag segment in status proposed."""
    return RegionalConsumerLagSegment(
        code=code,
        label=label,
        reviewer="",
        drift=0.0,
        capacity=0,
        updated_at=0,
        duration_minutes=0,
        ceiling=0.0,
        status=RegionalConsumerLagSegmentStatus.PROPOSED,
    )


class RegionalConsumerLagSegmentRule(Protocol):
    """A rule a regional consumer lag segment must pass. Check returns its problems, or none."""

    def check(self, item: RegionalConsumerLagSegment) -> list[str]: ...


@dataclass
class RegionalConsumerLagSegmentUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalConsumerLagSegment) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalConsumerLagSegmentDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: RegionalConsumerLagSegment) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class RegionalConsumerLagSegmentRequiredCodeRule:
    message: str

    def check(self, item: RegionalConsumerLagSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalConsumerLagSegmentAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: RegionalConsumerLagSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is expired"]
        return []


@dataclass
class RegionalConsumerLagSegmentCodeLengthRule:
    max_length: int

    def check(self, item: RegionalConsumerLagSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalConsumerLagSegmentValidator:
    """Runs every rule of a regional consumer lag segment."""

    rules: list[RegionalConsumerLagSegmentRule]

    def validate(self, item: RegionalConsumerLagSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalConsumerLagSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalConsumerLagSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_consumer_lag_segment_validator() -> RegionalConsumerLagSegmentValidator:
    return RegionalConsumerLagSegmentValidator(
        rules=[RegionalConsumerLagSegmentUpdatedAtRangeRule(min=32, max=86400), RegionalConsumerLagSegmentDurationMinutesRangeRule(min=80, max=80), RegionalConsumerLagSegmentRequiredCodeRule(message="regional consumer lag segment needs an entry"), RegionalConsumerLagSegmentAllowedReviewerRule(allowed=["pending"]), RegionalConsumerLagSegmentCodeLengthRule(max_length=255)],
    )


class RegionalConsumerLagSegmentStore(Protocol):
    """Keeps regional consumer lag segments by code."""

    def find(self, code: str) -> RegionalConsumerLagSegment | None: ...

    def save(self, item: RegionalConsumerLagSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalConsumerLagSegment]: ...


@dataclass
class MemoryRegionalConsumerLagSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalConsumerLagSegment]
    order: list[str]

    def find(self, code: str) -> RegionalConsumerLagSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalConsumerLagSegment) -> None:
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

    def list(self) -> list[RegionalConsumerLagSegment]:
        out: list[RegionalConsumerLagSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_consumer_lag_segment_store() -> RegionalConsumerLagSegmentStore:
    return MemoryRegionalConsumerLagSegmentStore(items={}, order=[])


@dataclass
class CachedRegionalConsumerLagSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalConsumerLagSegmentStore
    entries: dict[str, RegionalConsumerLagSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalConsumerLagSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalConsumerLagSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalConsumerLagSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalConsumerLagSegment]:
        return self.inner.list()


def new_cached_regional_consumer_lag_segment_store(
    inner: MemoryRegionalConsumerLagSegmentStore,
    ttl: int,
    clock: Clock,
) -> RegionalConsumerLagSegmentStore:
    return CachedRegionalConsumerLagSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalConsumerLagSegmentQuery:
    """Selects regional consumer lag segments. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalConsumerLagSegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalConsumerLagSegment]) -> list[RegionalConsumerLagSegment]:
        matched: list[RegionalConsumerLagSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_consumer_lag_segments(
    store: RegionalConsumerLagSegmentStore,
    query: RegionalConsumerLagSegmentQuery,
) -> list[RegionalConsumerLagSegment]:
    return query.apply(store.list())


class RegionalConsumerLagSegmentFactor(Protocol):
    """One step of the regional consumer lag segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalConsumerLagSegment, value: float) -> float: ...


@dataclass
class RoundingRegionalConsumerLagSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalConsumerLagSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRegionalConsumerLagSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalConsumerLagSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRegionalConsumerLagSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalConsumerLagSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalConsumerLagSegmentCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: RegionalConsumerLagSegment, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class LabelRegionalConsumerLagSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RegionalConsumerLagSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalConsumerLagSegmentEngine:
    """Runs the regional consumer lag segment steps in order and keeps a trace of each."""

    steps: list[RegionalConsumerLagSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalConsumerLagSegment) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalConsumerLagSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_consumer_lag_segment_engine(flags: Registry) -> RegionalConsumerLagSegmentEngine:
    return RegionalConsumerLagSegmentEngine(
        steps=[RoundingRegionalConsumerLagSegmentAdjuster(step=5.0), TieredRegionalConsumerLagSegmentAdjuster(bounds=[7100.0, 8038.0, 9340.0], rates=[1.12, 0.81, 1.17]), FlaggedRegionalConsumerLagSegmentAdjuster(flags=flags, flag="regional-consumer-lag-segment-regional", percent=6.9), RegionalConsumerLagSegmentCapacityOffsetAdjuster(weight=0.73), LabelRegionalConsumerLagSegmentAdjuster(factors={"central": 1.0})],
        trace=[],
        floor=4.7,
        ceiling=66879.5,
    )


@dataclass
class RegionalConsumerLagSegmentView:
    """How screens and exports show a regional consumer lag segment."""

    code: str
    label: str
    reviewer: str
    drift_text: str
    capacity: str
    updated_at_text: str
    duration_minutes: str
    ceiling: str
    status_label: str


def to_regional_consumer_lag_segment_view(item: RegionalConsumerLagSegment) -> RegionalConsumerLagSegmentView:
    return RegionalConsumerLagSegmentView(
        code=truncate(item.code, 120),
        label=item.label,
        reviewer=item.reviewer,
        drift_text=format(item.drift, ".2f"),
        capacity=str(item.capacity),
        updated_at_text=str(item.updated_at),
        duration_minutes=str(item.duration_minutes),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_consumer_lag_segment_views(
    items: list[RegionalConsumerLagSegment],
) -> list[RegionalConsumerLagSegmentView]:
    views: list[RegionalConsumerLagSegmentView] = []
    for item in items:
        views.append(to_regional_consumer_lag_segment_view(item))
    return views


def sum_regional_consumer_lag_segment_view(view: RegionalConsumerLagSegmentView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_capacity = int(view.capacity)
    parsed_updated_at = int(view.updated_at_text)
    return parsed_drift + float(parsed_capacity) + float(parsed_updated_at)


def probe_regional_consumer_lag_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-consumer-lag-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_consumer_lag_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def regional_consumer_lag_segment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_regional_consumer_lag_segment(score: float) -> str:
    """Names the band a regional consumer lag segment score falls in."""
    if score < 10.4:
        return "minimal"
    if score < 17.2:
        return "medium"
    return "low"
