"""Seasonal export segments: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class SeasonalExportSegmentStatus(StrEnum):
    """Where a seasonal export segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalExportSegment:
    """One seasonal export segment, with what the planners need to act on it."""

    code: str
    label: str
    grace_days: int
    sample_rate: float
    null_ratio: float
    segment: str
    category: str
    discount: float
    row_count: int
    accuracy: float
    external_ref: str
    status: SeasonalExportSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExportSegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExportSegmentStatus) -> bool:
        match self.status:
            case SeasonalExportSegmentStatus.CREATED:
                match next_:
                    case SeasonalExportSegmentStatus.VALIDATED | SeasonalExportSegmentStatus.RETIRED:
                        return True
                return False
            case SeasonalExportSegmentStatus.VALIDATED:
                return next_ == SeasonalExportSegmentStatus.RETIRED
            case SeasonalExportSegmentStatus.PUBLISHED:
                match next_:
                    case SeasonalExportSegmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalExportSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal export segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'seasonal export segment'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.accuracy + self.discount, 2)

    def copy(self) -> SeasonalExportSegment:
        return SeasonalExportSegment(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            sample_rate=self.sample_rate,
            null_ratio=self.null_ratio,
            segment=self.segment,
            category=self.category,
            discount=self.discount,
            row_count=self.row_count,
            accuracy=self.accuracy,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_seasonal_export_segment(code: str, label: str) -> SeasonalExportSegment:
    """Starts a seasonal export segment in status created."""
    return SeasonalExportSegment(
        code=code,
        label=label,
        grace_days=0,
        sample_rate=0.0,
        null_ratio=0.0,
        segment="",
        category="",
        discount=0.0,
        row_count=0,
        accuracy=0.0,
        external_ref="",
        status=SeasonalExportSegmentStatus.CREATED,
    )


class SeasonalExportSegmentRule(Protocol):
    """A rule a seasonal export segment must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExportSegment) -> list[str]: ...


@dataclass
class SeasonalExportSegmentNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalExportSegment) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class SeasonalExportSegmentDiscountRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalExportSegment) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class SeasonalExportSegmentRequiredLabelRule:
    message: str

    def check(self, item: SeasonalExportSegment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExportSegmentCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalExportSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExportSegmentValidator:
    """Runs every rule of a seasonal export segment."""

    rules: list[SeasonalExportSegmentRule]

    def validate(self, item: SeasonalExportSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalExportSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExportSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_export_segment_validator() -> SeasonalExportSegmentValidator:
    return SeasonalExportSegmentValidator(
        rules=[SeasonalExportSegmentNullRatioRangeRule(min=5.7, max=1824.1), SeasonalExportSegmentDiscountRangeRule(min=4.4, max=1237.7), SeasonalExportSegmentRequiredLabelRule(message="seasonal export segment needs an entry"), SeasonalExportSegmentCodeLengthRule(max_length=16)],
    )


class SeasonalExportSegmentStore(Protocol):
    """Keeps seasonal export segments by code."""

    def find(self, code: str) -> SeasonalExportSegment | None: ...

    def save(self, item: SeasonalExportSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExportSegment]: ...


@dataclass
class MemorySeasonalExportSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExportSegment]
    order: list[str]

    def find(self, code: str) -> SeasonalExportSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExportSegment) -> None:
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

    def list(self) -> list[SeasonalExportSegment]:
        out: list[SeasonalExportSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_export_segment_store() -> SeasonalExportSegmentStore:
    return MemorySeasonalExportSegmentStore(items={}, order=[])


@dataclass
class CachedSeasonalExportSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExportSegmentStore
    entries: dict[str, SeasonalExportSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExportSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExportSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExportSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExportSegment]:
        return self.inner.list()


def new_cached_seasonal_export_segment_store(
    inner: MemorySeasonalExportSegmentStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExportSegmentStore:
    return CachedSeasonalExportSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExportSegmentQuery:
    """Selects seasonal export segments. Empty fields match all."""

    segment: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExportSegment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExportSegment]) -> list[SeasonalExportSegment]:
        matched: list[SeasonalExportSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_export_segments(
    store: SeasonalExportSegmentStore,
    query: SeasonalExportSegmentQuery,
) -> list[SeasonalExportSegment]:
    return query.apply(store.list())


class SeasonalExportSegmentAdjuster(Protocol):
    """One step of the seasonal export segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExportSegment, value: float) -> float: ...


@dataclass
class CapSeasonalExportSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalExportSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSeasonalExportSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalExportSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentSeasonalExportSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: SeasonalExportSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSeasonalExportSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalExportSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedSeasonalExportSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalExportSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalExportSegmentEngine:
    """Runs the seasonal export segment steps in order and keeps a trace of each."""

    steps: list[SeasonalExportSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalExportSegment) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalExportSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_export_segment_engine(flags: Registry) -> SeasonalExportSegmentEngine:
    return SeasonalExportSegmentEngine(
        steps=[CapSeasonalExportSegmentAdjuster(cap=25450.0), TieredSeasonalExportSegmentAdjuster(bounds=[213.0, 3512.0, 8475.0], rates=[1.19, 1.11, 1.09]), SegmentSeasonalExportSegmentAdjuster(factors={"south": 1.23}), MinimumSeasonalExportSegmentAdjuster(minimum=11.0), FlaggedSeasonalExportSegmentAdjuster(flags=flags, flag="seasonal-export-segment-tiered", percent=3.1)],
        trace=[],
        floor=0.0,
        ceiling=63152.2,
    )


def classify_seasonal_export_segment(score: float) -> str:
    """Names the band a seasonal export segment score falls in."""
    if score < 10.7:
        return "high"
    if score < 18.9:
        return "minimal"
    if score < 82.3:
        return "low"
    if score < 94.8:
        return "medium"
    return "elevated"


def seasonal_export_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def seasonal_export_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_export_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30461.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30461.0:
            break
        spent += amount
        accepted += 1
    return accepted
