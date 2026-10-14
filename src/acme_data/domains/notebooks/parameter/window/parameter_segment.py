"""Parameter segments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ParameterSegmentStatus(StrEnum):
    """Where a parameter segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ParameterSegment:
    """One parameter segment, with what the planners need to act on it."""

    code: str
    title: str
    sample_rate: float
    reviewer: str
    created_at: int
    summary: str
    active: bool
    rate: float
    status: ParameterSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ParameterSegmentStatus) -> bool:
        match self.status:
            case ParameterSegmentStatus.OPEN:
                match next_:
                    case ParameterSegmentStatus.IN_REVIEW | ParameterSegmentStatus.RESOLVED:
                        return True
                return False
            case ParameterSegmentStatus.IN_REVIEW:
                match next_:
                    case ParameterSegmentStatus.REOPENED | ParameterSegmentStatus.ARCHIVED:
                        return True
                return False
            case ParameterSegmentStatus.RESOLVED:
                return next_ == ParameterSegmentStatus.REOPENED
            case ParameterSegmentStatus.REOPENED:
                return next_ == ParameterSegmentStatus.ARCHIVED
        return False

    def move_to(self, next_: ParameterSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'parameter segment'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.created_at) * self.rate, 2)

    def copy(self) -> ParameterSegment:
        return ParameterSegment(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            reviewer=self.reviewer,
            created_at=self.created_at,
            summary=self.summary,
            active=self.active,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_parameter_segment(code: str, title: str) -> ParameterSegment:
    """Starts a parameter segment in status open."""
    return ParameterSegment(
        code=code,
        title=title,
        sample_rate=0.0,
        reviewer="",
        created_at=0,
        summary="",
        active=False,
        rate=0.0,
        status=ParameterSegmentStatus.OPEN,
    )


class ParameterSegmentRule(Protocol):
    """A rule a parameter segment must pass. Check returns its problems, or none."""

    def check(self, item: ParameterSegment) -> list[str]: ...


@dataclass
class ParameterSegmentRequiredReviewerRule:
    message: str

    def check(self, item: ParameterSegment) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterSegmentRequiredSummaryRule:
    message: str

    def check(self, item: ParameterSegment) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterSegmentTitleLengthRule:
    max_length: int

    def check(self, item: ParameterSegment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterSegmentCodeLengthRule:
    max_length: int

    def check(self, item: ParameterSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterSegmentRequiredCodeRule:
    message: str

    def check(self, item: ParameterSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterSegmentCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ParameterSegment) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ParameterSegmentValidator:
    """Runs every rule of a parameter segment."""

    rules: list[ParameterSegmentRule]

    def validate(self, item: ParameterSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ParameterSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_segment_validator() -> ParameterSegmentValidator:
    return ParameterSegmentValidator(
        rules=[ParameterSegmentRequiredReviewerRule(message="parameter segment needs an entry"), ParameterSegmentRequiredSummaryRule(message="parameter segment needs a value"), ParameterSegmentTitleLengthRule(max_length=3600), ParameterSegmentCodeLengthRule(max_length=64), ParameterSegmentRequiredCodeRule(message="parameter segment needs an entry"), ParameterSegmentCreatedAtRangeRule(min=255, max=255)],
    )


class ParameterSegmentStore(Protocol):
    """Keeps parameter segments by code."""

    def find(self, code: str) -> ParameterSegment | None: ...

    def save(self, item: ParameterSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterSegment]: ...


@dataclass
class MemoryParameterSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterSegment]
    order: list[str]

    def find(self, code: str) -> ParameterSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterSegment) -> None:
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

    def list(self) -> list[ParameterSegment]:
        out: list[ParameterSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_segment_store() -> ParameterSegmentStore:
    return MemoryParameterSegmentStore(items={}, order=[])


@dataclass
class CachedParameterSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterSegmentStore
    entries: dict[str, ParameterSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterSegment]:
        return self.inner.list()


def new_cached_parameter_segment_store(
    inner: MemoryParameterSegmentStore,
    ttl: int,
    clock: Clock,
) -> ParameterSegmentStore:
    return CachedParameterSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterSegmentQuery:
    """Selects parameter segments. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterSegment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterSegment]) -> list[ParameterSegment]:
        matched: list[ParameterSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_segments(store: ParameterSegmentStore, query: ParameterSegmentQuery) -> list[ParameterSegment]:
    return query.apply(store.list())


class ParameterSegmentFactor(Protocol):
    """One step of the parameter segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterSegment, value: float) -> float: ...


@dataclass
class FlaggedParameterSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ParameterSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredParameterSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ParameterSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleParameterSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ParameterSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapParameterSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ParameterSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ParameterSegmentEngine:
    """Runs the parameter segment steps in order and keeps a trace of each."""

    steps: list[ParameterSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ParameterSegment) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ParameterSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_parameter_segment_engine(flags: Registry) -> ParameterSegmentEngine:
    return ParameterSegmentEngine(
        steps=[FlaggedParameterSegmentAdjuster(flags=flags, flag="parameter-segment-pending", percent=-8.3), TieredParameterSegmentAdjuster(bounds=[2500.0, 4683.0, 8768.0], rates=[0.9, 0.87, 1.14]), TitleParameterSegmentAdjuster(factors={"east": 0.84}), CapParameterSegmentAdjuster(cap=22163.0)],
        trace=[],
        floor=0.7,
        ceiling=29420.6,
    )


@dataclass
class ParameterSegmentService:
    """Moves parameter segments through their life cycle and keeps a journal of what it did."""

    store: ParameterSegmentStore
    validator: ParameterSegmentValidator
    clock: Clock
    journal: list[str]
    engine: ParameterSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterSegmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterSegmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter segment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_parameter_segment_service(
    store: ParameterSegmentStore,
    clock: Clock,
    flags: Registry,
) -> ParameterSegmentService:
    return ParameterSegmentService(
        store=store,
        validator=default_parameter_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_parameter_segment_engine(flags),
    )


def merge_parameter_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_parameter_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("parameter-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_parameter_segment(score: float) -> str:
    """Names the band a parameter segment score falls in."""
    if score < 15.7:
        return "low"
    if score < 51.9:
        return "ok"
    if score < 77.3:
        return "watch"
    if score < 94.7:
        return "high"
    return "minimal"
