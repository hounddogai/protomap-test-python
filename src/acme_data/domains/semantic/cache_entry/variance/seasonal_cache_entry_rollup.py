"""Seasonal cache entry rollups: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalCacheEntryRollupStatus(StrEnum):
    """Where a seasonal cache entry rollup is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalCacheEntryRollup:
    """A seasonal cache entry rollup. Its code is unique within a tenant."""

    code: str
    label: str
    segment: str
    timezone: str
    approved: bool
    feature_name: str
    amount: float
    status: SeasonalCacheEntryRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCacheEntryRollupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalCacheEntryRollupStatus) -> bool:
        match self.status:
            case SeasonalCacheEntryRollupStatus.NEW:
                match next_:
                    case SeasonalCacheEntryRollupStatus.RUNNING | SeasonalCacheEntryRollupStatus.DONE:
                        return True
                return False
            case SeasonalCacheEntryRollupStatus.QUEUED:
                return next_ == SeasonalCacheEntryRollupStatus.DONE or next_ == SeasonalCacheEntryRollupStatus.FAILED
            case SeasonalCacheEntryRollupStatus.RUNNING:
                return next_ == SeasonalCacheEntryRollupStatus.DONE or next_ == SeasonalCacheEntryRollupStatus.FAILED
            case SeasonalCacheEntryRollupStatus.DONE:
                match next_:
                    case SeasonalCacheEntryRollupStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalCacheEntryRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal cache entry rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'seasonal cache entry rollup'} {self.code}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> SeasonalCacheEntryRollup:
        return SeasonalCacheEntryRollup(
            code=self.code,
            label=self.label,
            segment=self.segment,
            timezone=self.timezone,
            approved=self.approved,
            feature_name=self.feature_name,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_seasonal_cache_entry_rollup(code: str, label: str) -> SeasonalCacheEntryRollup:
    """Starts a seasonal cache entry rollup in status new."""
    return SeasonalCacheEntryRollup(
        code=code,
        label=label,
        segment="",
        timezone="",
        approved=False,
        feature_name="",
        amount=0.0,
        status=SeasonalCacheEntryRollupStatus.NEW,
    )


class SeasonalCacheEntryRollupRule(Protocol):
    """A rule a seasonal cache entry rollup must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalCacheEntryRollup) -> list[str]: ...


@dataclass
class SeasonalCacheEntryRollupRequiredLabelRule:
    message: str

    def check(self, item: SeasonalCacheEntryRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCacheEntryRollupRequiredSegmentRule:
    message: str

    def check(self, item: SeasonalCacheEntryRollup) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCacheEntryRollupLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalCacheEntryRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCacheEntryRollupSegmentLengthRule:
    max_length: int

    def check(self, item: SeasonalCacheEntryRollup) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCacheEntryRollupRequiredCodeRule:
    message: str

    def check(self, item: SeasonalCacheEntryRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCacheEntryRollupAmountRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalCacheEntryRollup) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalCacheEntryRollupValidator:
    """Runs every rule of a seasonal cache entry rollup."""

    rules: list[SeasonalCacheEntryRollupRule]

    def validate(self, item: SeasonalCacheEntryRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalCacheEntryRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalCacheEntryRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_cache_entry_rollup_validator() -> SeasonalCacheEntryRollupValidator:
    return SeasonalCacheEntryRollupValidator(
        rules=[SeasonalCacheEntryRollupRequiredLabelRule(message="seasonal cache entry rollup needs an entry"), SeasonalCacheEntryRollupRequiredSegmentRule(message="seasonal cache entry rollup needs this field"), SeasonalCacheEntryRollupLabelLengthRule(max_length=80), SeasonalCacheEntryRollupSegmentLengthRule(max_length=255), SeasonalCacheEntryRollupRequiredCodeRule(message="seasonal cache entry rollup needs a value"), SeasonalCacheEntryRollupAmountRangeRule(min=0.9, max=1858.7)],
    )


class SeasonalCacheEntryRollupStore(Protocol):
    """Keeps seasonal cache entry rollups by code."""

    def find(self, code: str) -> SeasonalCacheEntryRollup | None: ...

    def save(self, item: SeasonalCacheEntryRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalCacheEntryRollup]: ...


@dataclass
class MemorySeasonalCacheEntryRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalCacheEntryRollup]
    order: list[str]

    def find(self, code: str) -> SeasonalCacheEntryRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalCacheEntryRollup) -> None:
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

    def list(self) -> list[SeasonalCacheEntryRollup]:
        out: list[SeasonalCacheEntryRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_cache_entry_rollup_store() -> SeasonalCacheEntryRollupStore:
    return MemorySeasonalCacheEntryRollupStore(items={}, order=[])


@dataclass
class CachedSeasonalCacheEntryRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalCacheEntryRollupStore
    entries: dict[str, SeasonalCacheEntryRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalCacheEntryRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalCacheEntryRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalCacheEntryRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalCacheEntryRollup]:
        return self.inner.list()


def new_cached_seasonal_cache_entry_rollup_store(
    inner: MemorySeasonalCacheEntryRollupStore,
    ttl: int,
    clock: Clock,
) -> SeasonalCacheEntryRollupStore:
    return CachedSeasonalCacheEntryRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalCacheEntryRollupQuery:
    """Selects seasonal cache entry rollups. Empty fields match all."""

    segment: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalCacheEntryRollup) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalCacheEntryRollup]) -> list[SeasonalCacheEntryRollup]:
        matched: list[SeasonalCacheEntryRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_cache_entry_rollups(
    store: SeasonalCacheEntryRollupStore,
    query: SeasonalCacheEntryRollupQuery,
) -> list[SeasonalCacheEntryRollup]:
    return query.apply(store.list())


class SeasonalCacheEntryRollupAdjuster(Protocol):
    """One step of the seasonal cache entry rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalCacheEntryRollup, value: float) -> float: ...


@dataclass
class SegmentSeasonalCacheEntryRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: SeasonalCacheEntryRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingSeasonalCacheEntryRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalCacheEntryRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalCacheEntryRollupAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: SeasonalCacheEntryRollup, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class CapSeasonalCacheEntryRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalCacheEntryRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSeasonalCacheEntryRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalCacheEntryRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalCacheEntryRollupEngine:
    """Runs the seasonal cache entry rollup steps in order and keeps a trace of each."""

    steps: list[SeasonalCacheEntryRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalCacheEntryRollup) -> float:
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

    def evaluate_all(self, items: list[SeasonalCacheEntryRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_cache_entry_rollup_engine() -> SeasonalCacheEntryRollupEngine:
    return SeasonalCacheEntryRollupEngine(
        steps=[SegmentSeasonalCacheEntryRollupAdjuster(factors={"north": 1.05}), RoundingSeasonalCacheEntryRollupAdjuster(step=0.05), SeasonalCacheEntryRollupAmountOffsetAdjuster(weight=1.44), CapSeasonalCacheEntryRollupAdjuster(cap=13952.0), TieredSeasonalCacheEntryRollupAdjuster(bounds=[4395.0, 5178.0], rates=[0.87, 0.98])],
        trace=[],
        floor=3.5,
        ceiling=55950.7,
    )


@dataclass
class SeasonalCacheEntryRollupView:
    """How screens and exports show a seasonal cache entry rollup."""

    code: str
    label_text: str
    segment_text: str
    timezone: str
    approved_text: str
    feature_name_text: str
    amount: str
    status_label: str


def to_seasonal_cache_entry_rollup_view(item: SeasonalCacheEntryRollup) -> SeasonalCacheEntryRollupView:
    return SeasonalCacheEntryRollupView(
        code=truncate(item.code, 40),
        label_text=truncate(item.label, 80),
        segment_text=truncate(item.segment, 40),
        timezone=item.timezone,
        approved_text=f"{item.approved}",
        feature_name_text=truncate(item.feature_name, 120),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_cache_entry_rollup_views(
    items: list[SeasonalCacheEntryRollup],
) -> list[SeasonalCacheEntryRollupView]:
    views: list[SeasonalCacheEntryRollupView] = []
    for item in items:
        views.append(to_seasonal_cache_entry_rollup_view(item))
    return views


def sum_seasonal_cache_entry_rollup_view(view: SeasonalCacheEntryRollupView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


@dataclass
class SeasonalCacheEntryRollupReport:
    """Totals of seasonal cache entry rollups by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_seasonal_cache_entry_rollup_report(
    title: str,
    items: list[SeasonalCacheEntryRollup],
    clock: Clock,
) -> SeasonalCacheEntryRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalCacheEntryRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_seasonal_cache_entry_rollup_code(code: str) -> str:
    """Puts a seasonal cache entry rollup code in its canonical SCER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCER-"):
        return clean
    return f"SCER-{clean.replace(' ', '-')}"


def classify_seasonal_cache_entry_rollup(score: float) -> str:
    """Names the band a seasonal cache entry rollup score falls in."""
    if score < 71.6:
        return "critical"
    if score < 71.9:
        return "watch"
    if score < 81.1:
        return "elevated"
    if score < 90.4:
        return "low"
    return "minimal"


def seasonal_cache_entry_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
