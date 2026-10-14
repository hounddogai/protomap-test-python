"""Fallback rule set segments: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.segment.lenient_check_run_assignment import (
    lenient_check_run_assignment_weight,
)
from acme_data.domains.quality.check_run.segment.regional_check_run_metric import RegionalCheckRunMetric
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class FallbackRuleSetSegmentStatus(StrEnum):
    """Where a fallback rule set segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackRuleSetSegment:
    """A fallback rule set segment. Its code is unique within a tenant."""

    code: str
    name: str
    sequence: int
    active: bool
    updated_at: int
    segment: str
    status: FallbackRuleSetSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackRuleSetSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackRuleSetSegmentStatus) -> bool:
        match self.status:
            case FallbackRuleSetSegmentStatus.OPEN:
                match next_:
                    case FallbackRuleSetSegmentStatus.IN_REVIEW | FallbackRuleSetSegmentStatus.RESOLVED:
                        return True
                return False
            case FallbackRuleSetSegmentStatus.IN_REVIEW:
                return next_ == FallbackRuleSetSegmentStatus.RESOLVED or next_ == FallbackRuleSetSegmentStatus.ARCHIVED
            case FallbackRuleSetSegmentStatus.RESOLVED:
                match next_:
                    case FallbackRuleSetSegmentStatus.ARCHIVED:
                        return True
                return False
            case FallbackRuleSetSegmentStatus.REOPENED:
                match next_:
                    case FallbackRuleSetSegmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackRuleSetSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback rule set segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'fallback rule set segment'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.sequence) - float(self.updated_at), 2)

    def copy(self) -> FallbackRuleSetSegment:
        return FallbackRuleSetSegment(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            active=self.active,
            updated_at=self.updated_at,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_rule_set_segment(code: str, name: str) -> FallbackRuleSetSegment:
    """Starts a fallback rule set segment in status open."""
    return FallbackRuleSetSegment(
        code=code,
        name=name,
        sequence=0,
        active=False,
        updated_at=0,
        segment="",
        status=FallbackRuleSetSegmentStatus.OPEN,
    )


class FallbackRuleSetSegmentRule(Protocol):
    """A rule a fallback rule set segment must pass. Check returns its problems, or none."""

    def check(self, item: FallbackRuleSetSegment) -> list[str]: ...


@dataclass
class FallbackRuleSetSegmentRequiredSegmentRule:
    message: str

    def check(self, item: FallbackRuleSetSegment) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackRuleSetSegmentRequiredNameRule:
    message: str

    def check(self, item: FallbackRuleSetSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackRuleSetSegmentSequenceRangeRule:
    min: int
    max: int

    def check(self, item: FallbackRuleSetSegment) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class FallbackRuleSetSegmentNameLengthRule:
    max_length: int

    def check(self, item: FallbackRuleSetSegment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRuleSetSegmentValidator:
    """Runs every rule of a fallback rule set segment."""

    rules: list[FallbackRuleSetSegmentRule]

    def validate(self, item: FallbackRuleSetSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackRuleSetSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackRuleSetSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_rule_set_segment_validator() -> FallbackRuleSetSegmentValidator:
    return FallbackRuleSetSegmentValidator(
        rules=[FallbackRuleSetSegmentRequiredSegmentRule(message="fallback rule set segment needs an entry"), FallbackRuleSetSegmentRequiredNameRule(message="fallback rule set segment needs this field"), FallbackRuleSetSegmentSequenceRangeRule(min=120, max=3600), FallbackRuleSetSegmentNameLengthRule(max_length=32)],
    )


class FallbackRuleSetSegmentStore(Protocol):
    """Keeps fallback rule set segments by code."""

    def find(self, code: str) -> FallbackRuleSetSegment | None: ...

    def save(self, item: FallbackRuleSetSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackRuleSetSegment]: ...


@dataclass
class MemoryFallbackRuleSetSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackRuleSetSegment]
    order: list[str]

    def find(self, code: str) -> FallbackRuleSetSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackRuleSetSegment) -> None:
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

    def list(self) -> list[FallbackRuleSetSegment]:
        out: list[FallbackRuleSetSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_rule_set_segment_store() -> FallbackRuleSetSegmentStore:
    return MemoryFallbackRuleSetSegmentStore(items={}, order=[])


@dataclass
class CachedFallbackRuleSetSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackRuleSetSegmentStore
    entries: dict[str, FallbackRuleSetSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackRuleSetSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackRuleSetSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackRuleSetSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackRuleSetSegment]:
        return self.inner.list()


def new_cached_fallback_rule_set_segment_store(
    inner: MemoryFallbackRuleSetSegmentStore,
    ttl: int,
    clock: Clock,
) -> FallbackRuleSetSegmentStore:
    return CachedFallbackRuleSetSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackRuleSetSegmentQuery:
    """Selects fallback rule set segments. Empty fields match all."""

    segment: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackRuleSetSegment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackRuleSetSegment]) -> list[FallbackRuleSetSegment]:
        matched: list[FallbackRuleSetSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_rule_set_segments(
    store: FallbackRuleSetSegmentStore,
    query: FallbackRuleSetSegmentQuery,
) -> list[FallbackRuleSetSegment]:
    return query.apply(store.list())


class FallbackRuleSetSegmentModifier(Protocol):
    """One step of the fallback rule set segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackRuleSetSegment, value: float) -> float: ...


@dataclass
class FlaggedFallbackRuleSetSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackRuleSetSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackRuleSetSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackRuleSetSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackRuleSetSegmentSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: FallbackRuleSetSegment, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class MinimumFallbackRuleSetSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackRuleSetSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackRuleSetSegmentEngine:
    """Runs the fallback rule set segment steps in order and keeps a trace of each."""

    steps: list[FallbackRuleSetSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackRuleSetSegment) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[FallbackRuleSetSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_rule_set_segment_engine(flags: Registry) -> FallbackRuleSetSegmentEngine:
    return FallbackRuleSetSegmentEngine(
        steps=[FlaggedFallbackRuleSetSegmentAdjuster(flags=flags, flag="fallback-rule-set-segment-lenient", percent=4.1), CapFallbackRuleSetSegmentAdjuster(cap=2323.0), FallbackRuleSetSegmentSequenceOffsetAdjuster(weight=1.56), MinimumFallbackRuleSetSegmentAdjuster(minimum=28.1)],
        trace=[],
        floor=0.4,
        ceiling=27803.0,
    )


@dataclass
class FallbackRuleSetSegmentView:
    """How screens and exports show a fallback rule set segment."""

    code: str
    name: str
    sequence_text: str
    active_text: str
    updated_at: str
    segment_text: str
    status_label: str


def to_fallback_rule_set_segment_view(item: FallbackRuleSetSegment) -> FallbackRuleSetSegmentView:
    return FallbackRuleSetSegmentView(
        code=item.code,
        name=item.name,
        sequence_text=str(item.sequence),
        active_text=f"{item.active}",
        updated_at=str(item.updated_at),
        segment_text=truncate(item.segment, 40),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_rule_set_segment_views(items: list[FallbackRuleSetSegment]) -> list[FallbackRuleSetSegmentView]:
    views: list[FallbackRuleSetSegmentView] = []
    for item in items:
        views.append(to_fallback_rule_set_segment_view(item))
    return views


def sum_fallback_rule_set_segment_view(view: FallbackRuleSetSegmentView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_sequence) + float(parsed_updated_at)


@dataclass
class FallbackRuleSetSegmentCoordinator:
    """Moves fallback rule set segments through their life cycle and keeps a journal of what it did."""

    store: FallbackRuleSetSegmentStore
    validator: FallbackRuleSetSegmentValidator
    clock: Clock
    journal: list[str]
    engine: FallbackRuleSetSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback rule set segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackRuleSetSegmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback rule set segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackRuleSetSegmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback rule set segment {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_rule_set_segment_coordinator(
    store: FallbackRuleSetSegmentStore,
    clock: Clock,
    flags: Registry,
) -> FallbackRuleSetSegmentCoordinator:
    return FallbackRuleSetSegmentCoordinator(
        store=store,
        validator=default_fallback_rule_set_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_rule_set_segment_engine(flags),
    )


def normalize_fallback_rule_set_segment_code(code: str) -> str:
    """Puts a fallback rule set segment code in its canonical FRSS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FRSS-"):
        return clean
    return f"FRSS-{clean.replace(' ', '-')}"


def fallback_rule_set_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_regional_check_run_metrics_for_segment(items: list[RegionalCheckRunMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_fallback_rule_set_segments_from_metric(
    items: list[RegionalCheckRunMetric],
) -> list[FallbackRuleSetSegment]:
    out: list[FallbackRuleSetSegment] = []
    for item in items:
        derived = new_fallback_rule_set_segment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_fallback_rule_set_segment(item: FallbackRuleSetSegment) -> float:
    return lenient_check_run_assignment_weight(1, True)
