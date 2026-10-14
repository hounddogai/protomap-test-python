"""Scheduled topic segments: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledTopicSegmentStatus(StrEnum):
    """Where a scheduled topic segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledTopicSegment:
    """The record of a scheduled topic segment and its current status."""

    code: str
    name: str
    created_at: int
    visible: bool
    unit: str
    status: ScheduledTopicSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledTopicSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledTopicSegmentStatus) -> bool:
        match self.status:
            case ScheduledTopicSegmentStatus.OPEN:
                return next_ == ScheduledTopicSegmentStatus.REOPENED
            case ScheduledTopicSegmentStatus.IN_REVIEW:
                match next_:
                    case ScheduledTopicSegmentStatus.RESOLVED:
                        return True
                return False
            case ScheduledTopicSegmentStatus.RESOLVED:
                return next_ == ScheduledTopicSegmentStatus.ARCHIVED
            case ScheduledTopicSegmentStatus.REOPENED:
                return next_ == ScheduledTopicSegmentStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduledTopicSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled topic segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> ScheduledTopicSegment:
        return ScheduledTopicSegment(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            visible=self.visible,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_scheduled_topic_segment(code: str, name: str) -> ScheduledTopicSegment:
    """Starts a scheduled topic segment in status open."""
    return ScheduledTopicSegment(
        code=code,
        name=name,
        created_at=0,
        visible=False,
        unit="",
        status=ScheduledTopicSegmentStatus.OPEN,
    )


class ScheduledTopicSegmentRule(Protocol):
    """A rule a scheduled topic segment must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledTopicSegment) -> list[str]: ...


@dataclass
class ScheduledTopicSegmentUnitLengthRule:
    max_length: int

    def check(self, item: ScheduledTopicSegment) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledTopicSegmentNameLengthRule:
    max_length: int

    def check(self, item: ScheduledTopicSegment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledTopicSegmentCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledTopicSegment) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledTopicSegmentRequiredNameRule:
    message: str

    def check(self, item: ScheduledTopicSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledTopicSegmentRequiredUnitRule:
    message: str

    def check(self, item: ScheduledTopicSegment) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledTopicSegmentCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledTopicSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledTopicSegmentValidator:
    """Runs every rule of a scheduled topic segment."""

    rules: list[ScheduledTopicSegmentRule]

    def validate(self, item: ScheduledTopicSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledTopicSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledTopicSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_topic_segment_validator() -> ScheduledTopicSegmentValidator:
    return ScheduledTopicSegmentValidator(
        rules=[ScheduledTopicSegmentUnitLengthRule(max_length=1000), ScheduledTopicSegmentNameLengthRule(max_length=255), ScheduledTopicSegmentCreatedAtRangeRule(min=16, max=80), ScheduledTopicSegmentRequiredNameRule(message="scheduled topic segment needs this field"), ScheduledTopicSegmentRequiredUnitRule(message="scheduled topic segment needs this field"), ScheduledTopicSegmentCodePrefixRule(prefix="OPS")],
    )


class ScheduledTopicSegmentStore(Protocol):
    """Keeps scheduled topic segments by code."""

    def find(self, code: str) -> ScheduledTopicSegment | None: ...

    def save(self, item: ScheduledTopicSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledTopicSegment]: ...


@dataclass
class MemoryScheduledTopicSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledTopicSegment]
    order: list[str]

    def find(self, code: str) -> ScheduledTopicSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledTopicSegment) -> None:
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

    def list(self) -> list[ScheduledTopicSegment]:
        out: list[ScheduledTopicSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_topic_segment_store() -> ScheduledTopicSegmentStore:
    return MemoryScheduledTopicSegmentStore(items={}, order=[])


@dataclass
class CachedScheduledTopicSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledTopicSegmentStore
    entries: dict[str, ScheduledTopicSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledTopicSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledTopicSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledTopicSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledTopicSegment]:
        return self.inner.list()


def new_cached_scheduled_topic_segment_store(
    inner: MemoryScheduledTopicSegmentStore,
    ttl: int,
    clock: Clock,
) -> ScheduledTopicSegmentStore:
    return CachedScheduledTopicSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledTopicSegmentQuery:
    """Selects scheduled topic segments. Empty fields match all."""

    unit: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledTopicSegment) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledTopicSegment]) -> list[ScheduledTopicSegment]:
        matched: list[ScheduledTopicSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_topic_segments(
    store: ScheduledTopicSegmentStore,
    query: ScheduledTopicSegmentQuery,
) -> list[ScheduledTopicSegment]:
    return query.apply(store.list())


class ScheduledTopicSegmentFactor(Protocol):
    """One step of the scheduled topic segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledTopicSegment, value: float) -> float: ...


@dataclass
class TieredScheduledTopicSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledTopicSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapScheduledTopicSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledTopicSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentScheduledTopicSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledTopicSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledTopicSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledTopicSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledTopicSegmentCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: ScheduledTopicSegment, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class ScheduledTopicSegmentEngine:
    """Runs the scheduled topic segment steps in order and keeps a trace of each."""

    steps: list[ScheduledTopicSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledTopicSegment) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ScheduledTopicSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_topic_segment_engine() -> ScheduledTopicSegmentEngine:
    return ScheduledTopicSegmentEngine(
        steps=[TieredScheduledTopicSegmentAdjuster(bounds=[3618.0, 7002.0, 7626.0, 9400.0], rates=[1.15, 1.1, 0.87, 1.12]), CapScheduledTopicSegmentAdjuster(cap=6078.0), PercentScheduledTopicSegmentAdjuster(percent=-21.8), RoundingScheduledTopicSegmentAdjuster(step=1.0), ScheduledTopicSegmentCreatedAtOffsetAdjuster(weight=1.09)],
        trace=[],
        floor=4.5,
        ceiling=22743.2,
    )


@dataclass
class ScheduledTopicSegmentView:
    """How screens and exports show a scheduled topic segment."""

    code: str
    name_text: str
    created_at: str
    visible: str
    unit: str
    status_label: str


def to_scheduled_topic_segment_view(item: ScheduledTopicSegment) -> ScheduledTopicSegmentView:
    return ScheduledTopicSegmentView(
        code=item.code,
        name_text=item.name,
        created_at=str(item.created_at),
        visible=f"{item.visible}",
        unit=truncate(item.unit, 40),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_topic_segment_views(items: list[ScheduledTopicSegment]) -> list[ScheduledTopicSegmentView]:
    views: list[ScheduledTopicSegmentView] = []
    for item in items:
        views.append(to_scheduled_topic_segment_view(item))
    return views


def sum_scheduled_topic_segment_view(view: ScheduledTopicSegmentView) -> float:
    parsed_created_at = int(view.created_at)
    return float(parsed_created_at)


@dataclass
class ScheduledTopicSegmentCoordinator:
    """Moves scheduled topic segments through their life cycle and keeps a journal of what it did."""

    store: ScheduledTopicSegmentStore
    validator: ScheduledTopicSegmentValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledTopicSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled topic segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledTopicSegmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled topic segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledTopicSegmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled topic segment {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_topic_segment_coordinator(
    store: ScheduledTopicSegmentStore,
    clock: Clock,
) -> ScheduledTopicSegmentCoordinator:
    return ScheduledTopicSegmentCoordinator(
        store=store,
        validator=default_scheduled_topic_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_topic_segment_engine(),
    )


def scheduled_topic_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_topic_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76281.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76281.0:
            break
        spent += amount
        accepted += 1
    return accepted
