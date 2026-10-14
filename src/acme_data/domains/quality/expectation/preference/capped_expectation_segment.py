"""Capped expectation segments: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedExpectationSegmentStatus(StrEnum):
    """Where a capped expectation segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedExpectationSegment:
    """The record of a capped expectation segment and its current status."""

    code: str
    title: str
    watermark: int
    maximum: float
    name: str
    capacity: int
    accuracy: float
    threshold: float
    currency: str
    ceiling: float
    drift: float
    status: CappedExpectationSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedExpectationSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedExpectationSegmentStatus) -> bool:
        match self.status:
            case CappedExpectationSegmentStatus.OPEN:
                match next_:
                    case CappedExpectationSegmentStatus.IN_REVIEW:
                        return True
                return False
            case CappedExpectationSegmentStatus.IN_REVIEW:
                match next_:
                    case CappedExpectationSegmentStatus.RESOLVED:
                        return True
                return False
            case CappedExpectationSegmentStatus.RESOLVED:
                return next_ == CappedExpectationSegmentStatus.ARCHIVED
            case CappedExpectationSegmentStatus.REOPENED:
                return next_ == CappedExpectationSegmentStatus.ARCHIVED
        return False

    def move_to(self, next_: CappedExpectationSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped expectation segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_load(self) -> float:
        return round(float(self.watermark) - self.maximum, 2)

    def copy(self) -> CappedExpectationSegment:
        return CappedExpectationSegment(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            maximum=self.maximum,
            name=self.name,
            capacity=self.capacity,
            accuracy=self.accuracy,
            threshold=self.threshold,
            currency=self.currency,
            ceiling=self.ceiling,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_expectation_segment(code: str, title: str) -> CappedExpectationSegment:
    """Starts a capped expectation segment in status open."""
    return CappedExpectationSegment(
        code=code,
        title=title,
        watermark=0,
        maximum=0.0,
        name="",
        capacity=0,
        accuracy=0.0,
        threshold=0.0,
        currency="",
        ceiling=0.0,
        drift=0.0,
        status=CappedExpectationSegmentStatus.OPEN,
    )


class CappedExpectationSegmentRule(Protocol):
    """A rule a capped expectation segment must pass. Check returns its problems, or none."""

    def check(self, item: CappedExpectationSegment) -> list[str]: ...


@dataclass
class CappedExpectationSegmentRequiredNameRule:
    message: str

    def check(self, item: CappedExpectationSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedExpectationSegmentMaximumRangeRule:
    min: float
    max: float

    def check(self, item: CappedExpectationSegment) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class CappedExpectationSegmentRequiredCurrencyRule:
    message: str

    def check(self, item: CappedExpectationSegment) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedExpectationSegmentCodePrefixRule:
    prefix: str

    def check(self, item: CappedExpectationSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedExpectationSegmentValidator:
    """Runs every rule of a capped expectation segment."""

    rules: list[CappedExpectationSegmentRule]

    def validate(self, item: CappedExpectationSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedExpectationSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedExpectationSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_expectation_segment_validator() -> CappedExpectationSegmentValidator:
    return CappedExpectationSegmentValidator(
        rules=[CappedExpectationSegmentRequiredNameRule(message="capped expectation segment needs this field"), CappedExpectationSegmentMaximumRangeRule(min=1.0, max=4152.2), CappedExpectationSegmentRequiredCurrencyRule(message="capped expectation segment needs this field"), CappedExpectationSegmentCodePrefixRule(prefix="X")],
    )


class CappedExpectationSegmentStore(Protocol):
    """Keeps capped expectation segments by code."""

    def find(self, code: str) -> CappedExpectationSegment | None: ...

    def save(self, item: CappedExpectationSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedExpectationSegment]: ...


@dataclass
class MemoryCappedExpectationSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedExpectationSegment]
    order: list[str]

    def find(self, code: str) -> CappedExpectationSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedExpectationSegment) -> None:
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

    def list(self) -> list[CappedExpectationSegment]:
        out: list[CappedExpectationSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_expectation_segment_store() -> CappedExpectationSegmentStore:
    return MemoryCappedExpectationSegmentStore(items={}, order=[])


@dataclass
class CachedCappedExpectationSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedExpectationSegmentStore
    entries: dict[str, CappedExpectationSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedExpectationSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedExpectationSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedExpectationSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedExpectationSegment]:
        return self.inner.list()


def new_cached_capped_expectation_segment_store(
    inner: MemoryCappedExpectationSegmentStore,
    ttl: int,
    clock: Clock,
) -> CappedExpectationSegmentStore:
    return CachedCappedExpectationSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedExpectationSegmentQuery:
    """Selects capped expectation segments. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedExpectationSegment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedExpectationSegment]) -> list[CappedExpectationSegment]:
        matched: list[CappedExpectationSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_expectation_segments(
    store: CappedExpectationSegmentStore,
    query: CappedExpectationSegmentQuery,
) -> list[CappedExpectationSegment]:
    return query.apply(store.list())


class CappedExpectationSegmentModifier(Protocol):
    """One step of the capped expectation segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedExpectationSegment, value: float) -> float: ...


@dataclass
class CapCappedExpectationSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedExpectationSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCappedExpectationSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedExpectationSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedExpectationSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedExpectationSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCappedExpectationSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedExpectationSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedExpectationSegmentEngine:
    """Runs the capped expectation segment steps in order and keeps a trace of each."""

    steps: list[CappedExpectationSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedExpectationSegment) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[CappedExpectationSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_expectation_segment_engine() -> CappedExpectationSegmentEngine:
    return CappedExpectationSegmentEngine(
        steps=[CapCappedExpectationSegmentAdjuster(cap=9922.0), PercentCappedExpectationSegmentAdjuster(percent=10.5), TieredCappedExpectationSegmentAdjuster(bounds=[4498.0, 7599.0], rates=[1.19, 0.81]), MinimumCappedExpectationSegmentAdjuster(minimum=1.8)],
        trace=[],
        floor=2.7,
        ceiling=39729.3,
    )


@dataclass
class CappedExpectationSegmentView:
    """How screens and exports show a capped expectation segment."""

    code_text: str
    title: str
    watermark: str
    maximum: str
    name: str
    capacity: str
    accuracy: str
    threshold: str
    currency: str
    ceiling: str
    drift: str
    status_label: str


def to_capped_expectation_segment_view(item: CappedExpectationSegment) -> CappedExpectationSegmentView:
    return CappedExpectationSegmentView(
        code_text=item.code,
        title=item.title,
        watermark=str(item.watermark),
        maximum=format(item.maximum, ".2f"),
        name=item.name,
        capacity=str(item.capacity),
        accuracy=format(item.accuracy, ".2f"),
        threshold=format(item.threshold, ".2f"),
        currency=item.currency,
        ceiling=format(item.ceiling, ".2f"),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_expectation_segment_views(
    items: list[CappedExpectationSegment],
) -> list[CappedExpectationSegmentView]:
    views: list[CappedExpectationSegmentView] = []
    for item in items:
        views.append(to_capped_expectation_segment_view(item))
    return views


def sum_capped_expectation_segment_view(view: CappedExpectationSegmentView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_maximum = float(view.maximum)
    parsed_capacity = int(view.capacity)
    return float(parsed_watermark) + parsed_maximum + float(parsed_capacity)


@dataclass
class CappedExpectationSegmentReport:
    """Totals of capped expectation segments by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_capped_expectation_segment_report(
    title: str,
    items: list[CappedExpectationSegment],
    clock: Clock,
) -> CappedExpectationSegmentReport:
    groups: dict[str, list[CappedExpectationSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedExpectationSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return CappedExpectationSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_capped_expectation_segment(score: float) -> str:
    """Names the band a capped expectation segment score falls in."""
    if score < 21.8:
        return "elevated"
    if score < 26.2:
        return "minimal"
    if score < 54.8:
        return "critical"
    if score < 93.5:
        return "watch"
    return "ok"


def capped_expectation_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def capped_expectation_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_capped_expectation_segment_code(code: str) -> str:
    """Puts a capped expectation segment code in its canonical CES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CES-"):
        return clean
    return f"CES-{clean.replace(' ', '-')}"
