"""Rolling analysis segments: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RollingAnalysisSegmentStatus(StrEnum):
    """Where a rolling analysis segment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingAnalysisSegment:
    """A rolling analysis segment as the analysis team keeps it."""

    code: str
    name: str
    summary: str
    amount: float
    updated_at: int
    external_ref: str
    status: RollingAnalysisSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingAnalysisSegmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingAnalysisSegmentStatus) -> bool:
        match self.status:
            case RollingAnalysisSegmentStatus.PLANNED:
                match next_:
                    case RollingAnalysisSegmentStatus.COMPLETED | RollingAnalysisSegmentStatus.CANCELLED:
                        return True
                return False
            case RollingAnalysisSegmentStatus.SCHEDULED:
                match next_:
                    case RollingAnalysisSegmentStatus.IN_PROGRESS | RollingAnalysisSegmentStatus.CANCELLED:
                        return True
                return False
            case RollingAnalysisSegmentStatus.IN_PROGRESS:
                return next_ == RollingAnalysisSegmentStatus.COMPLETED or next_ == RollingAnalysisSegmentStatus.CANCELLED
            case RollingAnalysisSegmentStatus.COMPLETED:
                match next_:
                    case RollingAnalysisSegmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingAnalysisSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling analysis segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_total(self) -> float:
        return round(float(self.updated_at) + self.amount, 2)

    def copy(self) -> RollingAnalysisSegment:
        return RollingAnalysisSegment(
            code=self.code,
            name=self.name,
            summary=self.summary,
            amount=self.amount,
            updated_at=self.updated_at,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_analysis_segment(code: str, name: str) -> RollingAnalysisSegment:
    """Starts a rolling analysis segment in status planned."""
    return RollingAnalysisSegment(
        code=code,
        name=name,
        summary="",
        amount=0.0,
        updated_at=0,
        external_ref="",
        status=RollingAnalysisSegmentStatus.PLANNED,
    )


class RollingAnalysisSegmentRule(Protocol):
    """A rule a rolling analysis segment must pass. Check returns its problems, or none."""

    def check(self, item: RollingAnalysisSegment) -> list[str]: ...


@dataclass
class RollingAnalysisSegmentExternalRefLengthRule:
    max_length: int

    def check(self, item: RollingAnalysisSegment) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAnalysisSegmentCodeLengthRule:
    max_length: int

    def check(self, item: RollingAnalysisSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAnalysisSegmentRequiredNameRule:
    message: str

    def check(self, item: RollingAnalysisSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingAnalysisSegmentValidator:
    """Runs every rule of a rolling analysis segment."""

    rules: list[RollingAnalysisSegmentRule]

    def validate(self, item: RollingAnalysisSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingAnalysisSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingAnalysisSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_analysis_segment_validator() -> RollingAnalysisSegmentValidator:
    return RollingAnalysisSegmentValidator(
        rules=[RollingAnalysisSegmentExternalRefLengthRule(max_length=86400), RollingAnalysisSegmentCodeLengthRule(max_length=1000), RollingAnalysisSegmentRequiredNameRule(message="rolling analysis segment needs this field")],
    )


class RollingAnalysisSegmentStore(Protocol):
    """Keeps rolling analysis segments by code."""

    def find(self, code: str) -> RollingAnalysisSegment | None: ...

    def save(self, item: RollingAnalysisSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingAnalysisSegment]: ...


@dataclass
class MemoryRollingAnalysisSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingAnalysisSegment]
    order: list[str]

    def find(self, code: str) -> RollingAnalysisSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingAnalysisSegment) -> None:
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

    def list(self) -> list[RollingAnalysisSegment]:
        out: list[RollingAnalysisSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_analysis_segment_store() -> RollingAnalysisSegmentStore:
    return MemoryRollingAnalysisSegmentStore(items={}, order=[])


@dataclass
class CachedRollingAnalysisSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingAnalysisSegmentStore
    entries: dict[str, RollingAnalysisSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingAnalysisSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingAnalysisSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingAnalysisSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingAnalysisSegment]:
        return self.inner.list()


def new_cached_rolling_analysis_segment_store(
    inner: MemoryRollingAnalysisSegmentStore,
    ttl: int,
    clock: Clock,
) -> RollingAnalysisSegmentStore:
    return CachedRollingAnalysisSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingAnalysisSegmentQuery:
    """Selects rolling analysis segments. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingAnalysisSegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingAnalysisSegment]) -> list[RollingAnalysisSegment]:
        matched: list[RollingAnalysisSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_analysis_segments(
    store: RollingAnalysisSegmentStore,
    query: RollingAnalysisSegmentQuery,
) -> list[RollingAnalysisSegment]:
    return query.apply(store.list())


class RollingAnalysisSegmentFactor(Protocol):
    """One step of the rolling analysis segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingAnalysisSegment, value: float) -> float: ...


@dataclass
class FlaggedRollingAnalysisSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingAnalysisSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollingAnalysisSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingAnalysisSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRollingAnalysisSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingAnalysisSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameRollingAnalysisSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RollingAnalysisSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingAnalysisSegmentUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: RollingAnalysisSegment, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class PercentRollingAnalysisSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingAnalysisSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingAnalysisSegmentEngine:
    """Runs the rolling analysis segment steps in order and keeps a trace of each."""

    steps: list[RollingAnalysisSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingAnalysisSegment) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[RollingAnalysisSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_analysis_segment_engine(flags: Registry) -> RollingAnalysisSegmentEngine:
    return RollingAnalysisSegmentEngine(
        steps=[FlaggedRollingAnalysisSegmentAdjuster(flags=flags, flag="rolling-analysis-segment-lenient", percent=3.7), TieredRollingAnalysisSegmentAdjuster(bounds=[1442.0, 4061.0], rates=[0.96, 0.88]), CapRollingAnalysisSegmentAdjuster(cap=32788.0), NameRollingAnalysisSegmentAdjuster(factors={"online": 1.0}), RollingAnalysisSegmentUpdatedAtOffsetAdjuster(weight=0.22), PercentRollingAnalysisSegmentAdjuster(percent=4.1)],
        trace=[],
        floor=0.5,
        ceiling=83649.1,
    )


def rolling_analysis_segment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def rolling_analysis_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def rolling_analysis_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57515.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57515.0:
            break
        spent += amount
        accepted += 1
    return accepted
