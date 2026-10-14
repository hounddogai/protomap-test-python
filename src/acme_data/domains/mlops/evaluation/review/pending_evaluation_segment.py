"""Pending evaluation segments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class PendingEvaluationSegmentStatus(StrEnum):
    """Where a pending evaluation segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingEvaluationSegment:
    """The record of a pending evaluation segment and its current status."""

    code: str
    name: str
    amount: float
    revision: int
    score: float
    status: PendingEvaluationSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingEvaluationSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingEvaluationSegmentStatus) -> bool:
        match self.status:
            case PendingEvaluationSegmentStatus.OPEN:
                return next_ == PendingEvaluationSegmentStatus.IN_REVIEW or next_ == PendingEvaluationSegmentStatus.REOPENED
            case PendingEvaluationSegmentStatus.IN_REVIEW:
                return next_ == PendingEvaluationSegmentStatus.REOPENED
            case PendingEvaluationSegmentStatus.RESOLVED:
                match next_:
                    case PendingEvaluationSegmentStatus.REOPENED:
                        return True
                return False
            case PendingEvaluationSegmentStatus.REOPENED:
                match next_:
                    case PendingEvaluationSegmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingEvaluationSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending evaluation segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_exposure(self) -> float:
        return round(self.score + float(self.revision), 2)

    def copy(self) -> PendingEvaluationSegment:
        return PendingEvaluationSegment(
            code=self.code,
            name=self.name,
            amount=self.amount,
            revision=self.revision,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_evaluation_segment(code: str, name: str) -> PendingEvaluationSegment:
    """Starts a pending evaluation segment in status open."""
    return PendingEvaluationSegment(
        code=code,
        name=name,
        amount=0.0,
        revision=0,
        score=0.0,
        status=PendingEvaluationSegmentStatus.OPEN,
    )


class PendingEvaluationSegmentRule(Protocol):
    """A rule a pending evaluation segment must pass. Check returns its problems, or none."""

    def check(self, item: PendingEvaluationSegment) -> list[str]: ...


@dataclass
class PendingEvaluationSegmentRevisionRangeRule:
    min: int
    max: int

    def check(self, item: PendingEvaluationSegment) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingEvaluationSegmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: PendingEvaluationSegment) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class PendingEvaluationSegmentNameLengthRule:
    max_length: int

    def check(self, item: PendingEvaluationSegment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingEvaluationSegmentCodePrefixRule:
    prefix: str

    def check(self, item: PendingEvaluationSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingEvaluationSegmentCodeLengthRule:
    max_length: int

    def check(self, item: PendingEvaluationSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingEvaluationSegmentRequiredCodeRule:
    message: str

    def check(self, item: PendingEvaluationSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingEvaluationSegmentValidator:
    """Runs every rule of a pending evaluation segment."""

    rules: list[PendingEvaluationSegmentRule]

    def validate(self, item: PendingEvaluationSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingEvaluationSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingEvaluationSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_evaluation_segment_validator() -> PendingEvaluationSegmentValidator:
    return PendingEvaluationSegmentValidator(
        rules=[PendingEvaluationSegmentRevisionRangeRule(min=32, max=120), PendingEvaluationSegmentScoreRangeRule(min=4.8, max=2190.0), PendingEvaluationSegmentNameLengthRule(max_length=3600), PendingEvaluationSegmentCodePrefixRule(prefix="REF"), PendingEvaluationSegmentCodeLengthRule(max_length=16), PendingEvaluationSegmentRequiredCodeRule(message="pending evaluation segment needs a value")],
    )


class PendingEvaluationSegmentStore(Protocol):
    """Keeps pending evaluation segments by code."""

    def find(self, code: str) -> PendingEvaluationSegment | None: ...

    def save(self, item: PendingEvaluationSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingEvaluationSegment]: ...


@dataclass
class MemoryPendingEvaluationSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingEvaluationSegment]
    order: list[str]

    def find(self, code: str) -> PendingEvaluationSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingEvaluationSegment) -> None:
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

    def list(self) -> list[PendingEvaluationSegment]:
        out: list[PendingEvaluationSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_evaluation_segment_store() -> PendingEvaluationSegmentStore:
    return MemoryPendingEvaluationSegmentStore(items={}, order=[])


@dataclass
class CachedPendingEvaluationSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingEvaluationSegmentStore
    entries: dict[str, PendingEvaluationSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingEvaluationSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingEvaluationSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingEvaluationSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingEvaluationSegment]:
        return self.inner.list()


def new_cached_pending_evaluation_segment_store(
    inner: MemoryPendingEvaluationSegmentStore,
    ttl: int,
    clock: Clock,
) -> PendingEvaluationSegmentStore:
    return CachedPendingEvaluationSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingEvaluationSegmentQuery:
    """Selects pending evaluation segments. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingEvaluationSegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingEvaluationSegment]) -> list[PendingEvaluationSegment]:
        matched: list[PendingEvaluationSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_evaluation_segments(
    store: PendingEvaluationSegmentStore,
    query: PendingEvaluationSegmentQuery,
) -> list[PendingEvaluationSegment]:
    return query.apply(store.list())


class PendingEvaluationSegmentStep(Protocol):
    """One step of the pending evaluation segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingEvaluationSegment, value: float) -> float: ...


@dataclass
class FlaggedPendingEvaluationSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingEvaluationSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingEvaluationSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingEvaluationSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingEvaluationSegmentScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: PendingEvaluationSegment, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PercentPendingEvaluationSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingEvaluationSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingEvaluationSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingEvaluationSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPendingEvaluationSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingEvaluationSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingEvaluationSegmentEngine:
    """Runs the pending evaluation segment steps in order and keeps a trace of each."""

    steps: list[PendingEvaluationSegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingEvaluationSegment) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingEvaluationSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_evaluation_segment_engine(flags: Registry) -> PendingEvaluationSegmentEngine:
    return PendingEvaluationSegmentEngine(
        steps=[FlaggedPendingEvaluationSegmentAdjuster(flags=flags, flag="pending-evaluation-segment-primary", percent=7.7), MinimumPendingEvaluationSegmentAdjuster(minimum=30.6), PendingEvaluationSegmentScoreOffsetAdjuster(weight=0.2), PercentPendingEvaluationSegmentAdjuster(percent=20.1), TieredPendingEvaluationSegmentAdjuster(bounds=[263.0, 2419.0, 6293.0, 6310.0], rates=[1.13, 0.89, 0.85, 0.85]), CapPendingEvaluationSegmentAdjuster(cap=19766.0)],
        trace=[],
        floor=1.4,
        ceiling=11914.6,
    )


@dataclass
class PendingEvaluationSegmentWorkflow:
    """Moves pending evaluation segments through their life cycle and keeps a journal of what it did."""

    store: PendingEvaluationSegmentStore
    validator: PendingEvaluationSegmentValidator
    clock: Clock
    journal: list[str]
    engine: PendingEvaluationSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending evaluation segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingEvaluationSegmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending evaluation segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingEvaluationSegmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending evaluation segment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_pending_evaluation_segment_workflow(
    store: PendingEvaluationSegmentStore,
    clock: Clock,
    flags: Registry,
) -> PendingEvaluationSegmentWorkflow:
    return PendingEvaluationSegmentWorkflow(
        store=store,
        validator=default_pending_evaluation_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_evaluation_segment_engine(flags),
    )


def pending_evaluation_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_evaluation_segment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def pending_evaluation_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def merge_pending_evaluation_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
