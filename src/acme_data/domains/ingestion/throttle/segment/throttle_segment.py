"""Throttle segments: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class ThrottleSegmentStatus(StrEnum):
    """Where a throttle segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ThrottleSegment:
    """One throttle segment, with what the planners need to act on it."""

    code: str
    label: str
    ends_at: int
    capacity: int
    cost: float
    sequence: int
    budget: float
    updated_at: int
    external_ref: str
    pinned: bool
    status: ThrottleSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ThrottleSegmentStatus) -> bool:
        match self.status:
            case ThrottleSegmentStatus.IDLE:
                return next_ == ThrottleSegmentStatus.READY
            case ThrottleSegmentStatus.WARMING:
                match next_:
                    case ThrottleSegmentStatus.READY | ThrottleSegmentStatus.DRAINING:
                        return True
                return False
            case ThrottleSegmentStatus.READY:
                match next_:
                    case ThrottleSegmentStatus.DRAINING | ThrottleSegmentStatus.STOPPED:
                        return True
                return False
            case ThrottleSegmentStatus.DRAINING:
                return next_ == ThrottleSegmentStatus.STOPPED
        return False

    def move_to(self, next_: ThrottleSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'throttle segment'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.ends_at) - self.cost, 2)

    def copy(self) -> ThrottleSegment:
        return ThrottleSegment(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            capacity=self.capacity,
            cost=self.cost,
            sequence=self.sequence,
            budget=self.budget,
            updated_at=self.updated_at,
            external_ref=self.external_ref,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_throttle_segment(code: str, label: str) -> ThrottleSegment:
    """Starts a throttle segment in status idle."""
    return ThrottleSegment(
        code=code,
        label=label,
        ends_at=0,
        capacity=0,
        cost=0.0,
        sequence=0,
        budget=0.0,
        updated_at=0,
        external_ref="",
        pinned=False,
        status=ThrottleSegmentStatus.IDLE,
    )


class ThrottleSegmentRule(Protocol):
    """A rule a throttle segment must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleSegment) -> list[str]: ...


@dataclass
class ThrottleSegmentCostRangeRule:
    min: float
    max: float

    def check(self, item: ThrottleSegment) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ThrottleSegmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ThrottleSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class ThrottleSegmentCodeLengthRule:
    max_length: int

    def check(self, item: ThrottleSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleSegmentRequiredLabelRule:
    message: str

    def check(self, item: ThrottleSegment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleSegmentPinnedGuardRule:
    limit: int

    def check(self, item: ThrottleSegment) -> list[str]:
        if item.pinned and item.ends_at > self.limit:
            return [f"ends at {item.ends_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ThrottleSegmentRequiredCodeRule:
    message: str

    def check(self, item: ThrottleSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleSegmentValidator:
    """Runs every rule of a throttle segment."""

    rules: list[ThrottleSegmentRule]

    def validate(self, item: ThrottleSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ThrottleSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_segment_validator() -> ThrottleSegmentValidator:
    return ThrottleSegmentValidator(
        rules=[ThrottleSegmentCostRangeRule(min=8.2, max=1509.9), ThrottleSegmentAllowedCodeRule(allowed=["tiered", "strict"]), ThrottleSegmentCodeLengthRule(max_length=3600), ThrottleSegmentRequiredLabelRule(message="throttle segment needs a value"), ThrottleSegmentPinnedGuardRule(limit=80), ThrottleSegmentRequiredCodeRule(message="throttle segment needs a value")],
    )


class ThrottleSegmentStore(Protocol):
    """Keeps throttle segments by code."""

    def find(self, code: str) -> ThrottleSegment | None: ...

    def save(self, item: ThrottleSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleSegment]: ...


@dataclass
class MemoryThrottleSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleSegment]
    order: list[str]

    def find(self, code: str) -> ThrottleSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleSegment) -> None:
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

    def list(self) -> list[ThrottleSegment]:
        out: list[ThrottleSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_segment_store() -> ThrottleSegmentStore:
    return MemoryThrottleSegmentStore(items={}, order=[])


@dataclass
class CachedThrottleSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleSegmentStore
    entries: dict[str, ThrottleSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleSegment]:
        return self.inner.list()


def new_cached_throttle_segment_store(
    inner: MemoryThrottleSegmentStore,
    ttl: int,
    clock: Clock,
) -> ThrottleSegmentStore:
    return CachedThrottleSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleSegmentQuery:
    """Selects throttle segments. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleSegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleSegment]) -> list[ThrottleSegment]:
        matched: list[ThrottleSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_segments(store: ThrottleSegmentStore, query: ThrottleSegmentQuery) -> list[ThrottleSegment]:
    return query.apply(store.list())


class ThrottleSegmentStep(Protocol):
    """One step of the throttle segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleSegment, value: float) -> float: ...


@dataclass
class ThrottleSegmentCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: ThrottleSegment, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class PercentThrottleSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ThrottleSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelThrottleSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ThrottleSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedThrottleSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ThrottleSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredThrottleSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ThrottleSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ThrottleSegmentEngine:
    """Runs the throttle segment steps in order and keeps a trace of each."""

    steps: list[ThrottleSegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ThrottleSegment) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottleSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_throttle_segment_engine(flags: Registry) -> ThrottleSegmentEngine:
    return ThrottleSegmentEngine(
        steps=[ThrottleSegmentCapacityOffsetAdjuster(weight=1.88), PercentThrottleSegmentAdjuster(percent=10.7), LabelThrottleSegmentAdjuster(factors={"east": 0.86, "central": 1.32, "west": 1.28}), FlaggedThrottleSegmentAdjuster(flags=flags, flag="throttle-segment-default", percent=5.3), TieredThrottleSegmentAdjuster(bounds=[305.0, 2938.0, 7138.0], rates=[1.0, 0.97, 0.86])],
        trace=[],
        floor=0.1,
        ceiling=89033.4,
    )


@dataclass
class ThrottleSegmentView:
    """How screens and exports show a throttle segment."""

    code: str
    label_text: str
    ends_at: str
    capacity: str
    cost: str
    sequence: str
    budget_text: str
    updated_at: str
    external_ref_text: str
    pinned: str
    status_label: str


def to_throttle_segment_view(item: ThrottleSegment) -> ThrottleSegmentView:
    return ThrottleSegmentView(
        code=item.code,
        label_text=item.label,
        ends_at=str(item.ends_at),
        capacity=str(item.capacity),
        cost=format(item.cost, ".2f"),
        sequence=str(item.sequence),
        budget_text=format(item.budget, ".2f"),
        updated_at=str(item.updated_at),
        external_ref_text=item.external_ref,
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_throttle_segment_views(items: list[ThrottleSegment]) -> list[ThrottleSegmentView]:
    views: list[ThrottleSegmentView] = []
    for item in items:
        views.append(to_throttle_segment_view(item))
    return views


def sum_throttle_segment_view(view: ThrottleSegmentView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_capacity = int(view.capacity)
    parsed_cost = float(view.cost)
    return float(parsed_ends_at) + float(parsed_capacity) + parsed_cost


@dataclass
class ThrottleSegmentCoordinator:
    """Moves throttle segments through their life cycle and keeps a journal of what it did."""

    store: ThrottleSegmentStore
    validator: ThrottleSegmentValidator
    clock: Clock
    journal: list[str]
    engine: ThrottleSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottleSegmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottleSegmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle segment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_throttle_segment_coordinator(
    store: ThrottleSegmentStore,
    clock: Clock,
    flags: Registry,
) -> ThrottleSegmentCoordinator:
    return ThrottleSegmentCoordinator(
        store=store,
        validator=default_throttle_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_throttle_segment_engine(flags),
    )


def merge_throttle_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def throttle_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_throttle_segment(score: float) -> str:
    """Names the band a throttle segment score falls in."""
    if score < 6.8:
        return "critical"
    if score < 42.9:
        return "ok"
    return "high"
