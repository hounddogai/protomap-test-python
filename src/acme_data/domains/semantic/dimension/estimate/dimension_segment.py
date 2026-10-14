"""Dimension segments: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DimensionSegmentStatus(StrEnum):
    """Where a dimension segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DimensionSegment:
    """A dimension segment as the dimension team keeps it."""

    code: str
    title: str
    currency: str
    channel: str
    updated_at: int
    reviewer: str
    active: bool
    phone: str
    limit: int
    name: str
    tags: list[str]
    status: DimensionSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DimensionSegmentStatus) -> bool:
        match self.status:
            case DimensionSegmentStatus.OPEN:
                return next_ == DimensionSegmentStatus.IN_REVIEW or next_ == DimensionSegmentStatus.RESOLVED
            case DimensionSegmentStatus.IN_REVIEW:
                return next_ == DimensionSegmentStatus.ARCHIVED
            case DimensionSegmentStatus.RESOLVED:
                return next_ == DimensionSegmentStatus.REOPENED
            case DimensionSegmentStatus.REOPENED:
                return next_ == DimensionSegmentStatus.ARCHIVED
        return False

    def move_to(self, next_: DimensionSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'dimension segment'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(float(self.updated_at) * float(self.limit), 2)

    def copy(self) -> DimensionSegment:
        return DimensionSegment(
            code=self.code,
            title=self.title,
            currency=self.currency,
            channel=self.channel,
            updated_at=self.updated_at,
            reviewer=self.reviewer,
            active=self.active,
            phone=self.phone,
            limit=self.limit,
            name=self.name,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_dimension_segment(code: str, title: str) -> DimensionSegment:
    """Starts a dimension segment in status open."""
    return DimensionSegment(
        code=code,
        title=title,
        currency="",
        channel="",
        updated_at=0,
        reviewer="",
        active=False,
        phone="",
        limit=0,
        name="",
        tags=[],
        status=DimensionSegmentStatus.OPEN,
    )


class DimensionSegmentRule(Protocol):
    """A rule a dimension segment must pass. Check returns its problems, or none."""

    def check(self, item: DimensionSegment) -> list[str]: ...


@dataclass
class DimensionSegmentRequiredCurrencyRule:
    message: str

    def check(self, item: DimensionSegment) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionSegmentTitleLengthRule:
    max_length: int

    def check(self, item: DimensionSegment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionSegmentActiveGuardRule:
    limit: int

    def check(self, item: DimensionSegment) -> list[str]:
        if item.active and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while active"]
        return []


@dataclass
class DimensionSegmentChannelLengthRule:
    max_length: int

    def check(self, item: DimensionSegment) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionSegmentValidator:
    """Runs every rule of a dimension segment."""

    rules: list[DimensionSegmentRule]

    def validate(self, item: DimensionSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_segment_validator() -> DimensionSegmentValidator:
    return DimensionSegmentValidator(
        rules=[DimensionSegmentRequiredCurrencyRule(message="dimension segment needs an entry"), DimensionSegmentTitleLengthRule(max_length=80), DimensionSegmentActiveGuardRule(limit=80), DimensionSegmentChannelLengthRule(max_length=80)],
    )


class DimensionSegmentStore(Protocol):
    """Keeps dimension segments by code."""

    def find(self, code: str) -> DimensionSegment | None: ...

    def save(self, item: DimensionSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionSegment]: ...


@dataclass
class MemoryDimensionSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionSegment]
    order: list[str]

    def find(self, code: str) -> DimensionSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionSegment) -> None:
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

    def list(self) -> list[DimensionSegment]:
        out: list[DimensionSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_segment_store() -> DimensionSegmentStore:
    return MemoryDimensionSegmentStore(items={}, order=[])


@dataclass
class CachedDimensionSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionSegmentStore
    entries: dict[str, DimensionSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionSegment]:
        return self.inner.list()


def new_cached_dimension_segment_store(
    inner: MemoryDimensionSegmentStore,
    ttl: int,
    clock: Clock,
) -> DimensionSegmentStore:
    return CachedDimensionSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionSegmentQuery:
    """Selects dimension segments. Empty fields match all."""

    channel: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionSegment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionSegment]) -> list[DimensionSegment]:
        matched: list[DimensionSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_segments(store: DimensionSegmentStore, query: DimensionSegmentQuery) -> list[DimensionSegment]:
    return query.apply(store.list())


class DimensionSegmentFactor(Protocol):
    """One step of the dimension segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionSegment, value: float) -> float: ...


@dataclass
class ChannelDimensionSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: DimensionSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDimensionSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDimensionSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DimensionSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDimensionSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DimensionSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDimensionSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DimensionSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDimensionSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DimensionSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DimensionSegmentEngine:
    """Runs the dimension segment steps in order and keeps a trace of each."""

    steps: list[DimensionSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DimensionSegment) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[DimensionSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_dimension_segment_engine(flags: Registry) -> DimensionSegmentEngine:
    return DimensionSegmentEngine(
        steps=[ChannelDimensionSegmentAdjuster(factors={"south": 0.85, "online": 1.02}), FlaggedDimensionSegmentAdjuster(flags=flags, flag="dimension-segment-pending", percent=4.5), TieredDimensionSegmentAdjuster(bounds=[488.0, 1039.0, 5302.0], rates=[1.1, 1.04, 0.92]), MinimumDimensionSegmentAdjuster(minimum=18.1), PercentDimensionSegmentAdjuster(percent=-22.3), CapDimensionSegmentAdjuster(cap=24540.0)],
        trace=[],
        floor=0.3,
        ceiling=78310.2,
    )


@dataclass
class DimensionSegmentView:
    """How screens and exports show a dimension segment."""

    code_text: str
    title: str
    currency_text: str
    channel_text: str
    updated_at: str
    reviewer: str
    active: str
    phone: str
    limit: str
    name: str
    status_label: str


def to_dimension_segment_view(item: DimensionSegment) -> DimensionSegmentView:
    return DimensionSegmentView(
        code_text=item.code,
        title=item.title,
        currency_text=item.currency,
        channel_text=item.channel,
        updated_at=str(item.updated_at),
        reviewer=truncate(item.reviewer, 80),
        active=f"{item.active}",
        phone=truncate(item.phone, 120),
        limit=str(item.limit),
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_dimension_segment_views(items: list[DimensionSegment]) -> list[DimensionSegmentView]:
    views: list[DimensionSegmentView] = []
    for item in items:
        views.append(to_dimension_segment_view(item))
    return views


def sum_dimension_segment_view(view: DimensionSegmentView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_limit = int(view.limit)
    return float(parsed_updated_at) + float(parsed_limit)


@dataclass
class DimensionSegmentReport:
    """Totals of dimension segments by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_dimension_segment_report(
    title: str,
    items: list[DimensionSegment],
    clock: Clock,
) -> DimensionSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return DimensionSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_dimension_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_dimension_segment(score: float) -> str:
    """Names the band a dimension segment score falls in."""
    if score < 2.5:
        return "low"
    if score < 14.7:
        return "elevated"
    if score < 27.0:
        return "high"
    if score < 80.0:
        return "watch"
    return "minimal"
