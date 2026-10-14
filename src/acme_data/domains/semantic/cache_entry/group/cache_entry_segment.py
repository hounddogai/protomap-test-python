"""Cache entry segments: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CacheEntrySegmentStatus(StrEnum):
    """Where a cache entry segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CacheEntrySegment:
    """A cache entry segment. Its code is unique within a tenant."""

    code: str
    title: str
    timezone: str
    name: str
    country: str
    row_count: int
    status: CacheEntrySegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntrySegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CacheEntrySegmentStatus) -> bool:
        match self.status:
            case CacheEntrySegmentStatus.IDLE:
                match next_:
                    case CacheEntrySegmentStatus.DRAINING:
                        return True
                return False
            case CacheEntrySegmentStatus.WARMING:
                match next_:
                    case CacheEntrySegmentStatus.READY | CacheEntrySegmentStatus.STOPPED:
                        return True
                return False
            case CacheEntrySegmentStatus.READY:
                return next_ == CacheEntrySegmentStatus.DRAINING or next_ == CacheEntrySegmentStatus.STOPPED
            case CacheEntrySegmentStatus.DRAINING:
                return next_ == CacheEntrySegmentStatus.STOPPED
        return False

    def move_to(self, next_: CacheEntrySegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cache entry segment'} {self.code}"

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> CacheEntrySegment:
        return CacheEntrySegment(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            name=self.name,
            country=self.country,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_cache_entry_segment(code: str, title: str) -> CacheEntrySegment:
    """Starts a cache entry segment in status idle."""
    return CacheEntrySegment(
        code=code,
        title=title,
        timezone="",
        name="",
        country="",
        row_count=0,
        status=CacheEntrySegmentStatus.IDLE,
    )


class CacheEntrySegmentRule(Protocol):
    """A rule a cache entry segment must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntrySegment) -> list[str]: ...


@dataclass
class CacheEntrySegmentRequiredTitleRule:
    message: str

    def check(self, item: CacheEntrySegment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntrySegmentRequiredTimezoneRule:
    message: str

    def check(self, item: CacheEntrySegment) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntrySegmentTitleLengthRule:
    max_length: int

    def check(self, item: CacheEntrySegment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntrySegmentRowCountRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntrySegment) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntrySegmentTimezoneLengthRule:
    max_length: int

    def check(self, item: CacheEntrySegment) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntrySegmentValidator:
    """Runs every rule of a cache entry segment."""

    rules: list[CacheEntrySegmentRule]

    def validate(self, item: CacheEntrySegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntrySegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntrySegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_segment_validator() -> CacheEntrySegmentValidator:
    return CacheEntrySegmentValidator(
        rules=[CacheEntrySegmentRequiredTitleRule(message="cache entry segment needs a value"), CacheEntrySegmentRequiredTimezoneRule(message="cache entry segment needs this field"), CacheEntrySegmentTitleLengthRule(max_length=86400), CacheEntrySegmentRowCountRangeRule(min=16, max=64), CacheEntrySegmentTimezoneLengthRule(max_length=120)],
    )


class CacheEntrySegmentStore(Protocol):
    """Keeps cache entry segments by code."""

    def find(self, code: str) -> CacheEntrySegment | None: ...

    def save(self, item: CacheEntrySegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntrySegment]: ...


@dataclass
class MemoryCacheEntrySegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntrySegment]
    order: list[str]

    def find(self, code: str) -> CacheEntrySegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntrySegment) -> None:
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

    def list(self) -> list[CacheEntrySegment]:
        out: list[CacheEntrySegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_segment_store() -> CacheEntrySegmentStore:
    return MemoryCacheEntrySegmentStore(items={}, order=[])


@dataclass
class CachedCacheEntrySegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntrySegmentStore
    entries: dict[str, CacheEntrySegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntrySegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntrySegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntrySegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntrySegment]:
        return self.inner.list()


def new_cached_cache_entry_segment_store(
    inner: MemoryCacheEntrySegmentStore,
    ttl: int,
    clock: Clock,
) -> CacheEntrySegmentStore:
    return CachedCacheEntrySegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntrySegmentQuery:
    """Selects cache entry segments. Empty fields match all."""

    country: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntrySegment) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntrySegment]) -> list[CacheEntrySegment]:
        matched: list[CacheEntrySegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_segments(
    store: CacheEntrySegmentStore,
    query: CacheEntrySegmentQuery,
) -> list[CacheEntrySegment]:
    return query.apply(store.list())


class CacheEntrySegmentAdjuster(Protocol):
    """One step of the cache entry segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntrySegment, value: float) -> float: ...


@dataclass
class CapCacheEntrySegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntrySegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCacheEntrySegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntrySegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCacheEntrySegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntrySegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCacheEntrySegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntrySegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryCacheEntrySegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: CacheEntrySegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCacheEntrySegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntrySegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CacheEntrySegmentEngine:
    """Runs the cache entry segment steps in order and keeps a trace of each."""

    steps: list[CacheEntrySegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CacheEntrySegment) -> float:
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

    def evaluate_all(self, items: list[CacheEntrySegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cache_entry_segment_engine(flags: Registry) -> CacheEntrySegmentEngine:
    return CacheEntrySegmentEngine(
        steps=[CapCacheEntrySegmentAdjuster(cap=7154.0), MinimumCacheEntrySegmentAdjuster(minimum=19.0), FlaggedCacheEntrySegmentAdjuster(flags=flags, flag="cache-entry-segment-primary", percent=7.7), TieredCacheEntrySegmentAdjuster(bounds=[1620.0, 1974.0, 2046.0], rates=[0.87, 0.96, 1.12]), CountryCacheEntrySegmentAdjuster(factors={"online": 1.33, "north": 1.26, "retail": 1.17}), RoundingCacheEntrySegmentAdjuster(step=0.5)],
        trace=[],
        floor=3.7,
        ceiling=81392.9,
    )


@dataclass
class CacheEntrySegmentView:
    """How screens and exports show a cache entry segment."""

    code: str
    title: str
    timezone: str
    name_text: str
    country: str
    row_count: str
    status_label: str


def to_cache_entry_segment_view(item: CacheEntrySegment) -> CacheEntrySegmentView:
    return CacheEntrySegmentView(
        code=item.code,
        title=item.title,
        timezone=item.timezone,
        name_text=item.name,
        country=item.country,
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_segment_views(items: list[CacheEntrySegment]) -> list[CacheEntrySegmentView]:
    views: list[CacheEntrySegmentView] = []
    for item in items:
        views.append(to_cache_entry_segment_view(item))
    return views


def sum_cache_entry_segment_view(view: CacheEntrySegmentView) -> float:
    parsed_row_count = int(view.row_count)
    return float(parsed_row_count)


@dataclass
class CacheEntrySegmentReport:
    """Totals of cache entry segments by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_cache_entry_segment_report(
    title: str,
    items: list[CacheEntrySegment],
    clock: Clock,
) -> CacheEntrySegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CacheEntrySegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_cache_entry_segment(score: float) -> str:
    """Names the band a cache entry segment score falls in."""
    if score < 44.6:
        return "elevated"
    if score < 45.5:
        return "high"
    if score < 74.8:
        return "ok"
    if score < 93.3:
        return "minimal"
    return "critical"


def probe_cache_entry_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
