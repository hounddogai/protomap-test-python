"""Legacy throttle metrics: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyThrottleMetricStatus(StrEnum):
    """Where a legacy throttle metric is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyThrottleMetric:
    """A legacy throttle metric as the throttle team keeps it."""

    code: str
    title: str
    version: int
    priority: int
    capacity: int
    active: bool
    attempts: int
    name: str
    status: LegacyThrottleMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyThrottleMetricStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyThrottleMetricStatus) -> bool:
        match self.status:
            case LegacyThrottleMetricStatus.PLANNED:
                return next_ == LegacyThrottleMetricStatus.CANCELLED
            case LegacyThrottleMetricStatus.SCHEDULED:
                return next_ == LegacyThrottleMetricStatus.IN_PROGRESS or next_ == LegacyThrottleMetricStatus.COMPLETED
            case LegacyThrottleMetricStatus.IN_PROGRESS:
                match next_:
                    case LegacyThrottleMetricStatus.CANCELLED:
                        return True
                return False
            case LegacyThrottleMetricStatus.COMPLETED:
                match next_:
                    case LegacyThrottleMetricStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyThrottleMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy throttle metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'legacy throttle metric'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.priority) - float(self.capacity), 2)

    def copy(self) -> LegacyThrottleMetric:
        return LegacyThrottleMetric(
            code=self.code,
            title=self.title,
            version=self.version,
            priority=self.priority,
            capacity=self.capacity,
            active=self.active,
            attempts=self.attempts,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_throttle_metric(code: str, title: str) -> LegacyThrottleMetric:
    """Starts a legacy throttle metric in status planned."""
    return LegacyThrottleMetric(
        code=code,
        title=title,
        version=0,
        priority=0,
        capacity=0,
        active=False,
        attempts=0,
        name="",
        status=LegacyThrottleMetricStatus.PLANNED,
    )


class LegacyThrottleMetricStore(Protocol):
    """Keeps legacy throttle metrics by code."""

    def find(self, code: str) -> LegacyThrottleMetric | None: ...

    def save(self, item: LegacyThrottleMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyThrottleMetric]: ...


@dataclass
class MemoryLegacyThrottleMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyThrottleMetric]
    order: list[str]

    def find(self, code: str) -> LegacyThrottleMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyThrottleMetric) -> None:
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

    def list(self) -> list[LegacyThrottleMetric]:
        out: list[LegacyThrottleMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_throttle_metric_store() -> LegacyThrottleMetricStore:
    return MemoryLegacyThrottleMetricStore(items={}, order=[])


@dataclass
class CachedLegacyThrottleMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyThrottleMetricStore
    entries: dict[str, LegacyThrottleMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyThrottleMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyThrottleMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyThrottleMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyThrottleMetric]:
        return self.inner.list()


def new_cached_legacy_throttle_metric_store(
    inner: MemoryLegacyThrottleMetricStore,
    ttl: int,
    clock: Clock,
) -> LegacyThrottleMetricStore:
    return CachedLegacyThrottleMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyThrottleMetricQuery:
    """Selects legacy throttle metrics. Empty fields match all."""

    title: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyThrottleMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyThrottleMetric]) -> list[LegacyThrottleMetric]:
        matched: list[LegacyThrottleMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_throttle_metrics(
    store: LegacyThrottleMetricStore,
    query: LegacyThrottleMetricQuery,
) -> list[LegacyThrottleMetric]:
    return query.apply(store.list())


class LegacyThrottleMetricFactor(Protocol):
    """One step of the legacy throttle metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyThrottleMetric, value: float) -> float: ...


@dataclass
class PercentLegacyThrottleMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyThrottleMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyThrottleMetricCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: LegacyThrottleMetric, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class CapLegacyThrottleMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyThrottleMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLegacyThrottleMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyThrottleMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLegacyThrottleMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyThrottleMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyThrottleMetricEngine:
    """Runs the legacy throttle metric steps in order and keeps a trace of each."""

    steps: list[LegacyThrottleMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyThrottleMetric) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyThrottleMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_throttle_metric_engine(flags: Registry) -> LegacyThrottleMetricEngine:
    return LegacyThrottleMetricEngine(
        steps=[PercentLegacyThrottleMetricAdjuster(percent=-4.1), LegacyThrottleMetricCapacityOffsetAdjuster(weight=0.29), CapLegacyThrottleMetricAdjuster(cap=17297.0), MinimumLegacyThrottleMetricAdjuster(minimum=46.3), FlaggedLegacyThrottleMetricAdjuster(flags=flags, flag="legacy-throttle-metric-batched", percent=-6.8)],
        trace=[],
        floor=1.9,
        ceiling=87281.7,
    )


@dataclass
class LegacyThrottleMetricView:
    """How screens and exports show a legacy throttle metric."""

    code_text: str
    title: str
    version: str
    priority: str
    capacity: str
    active_text: str
    attempts: str
    name: str
    status_label: str


def to_legacy_throttle_metric_view(item: LegacyThrottleMetric) -> LegacyThrottleMetricView:
    return LegacyThrottleMetricView(
        code_text=item.code,
        title=item.title,
        version=str(item.version),
        priority=str(item.priority),
        capacity=str(item.capacity),
        active_text=f"{item.active}",
        attempts=str(item.attempts),
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_throttle_metric_views(items: list[LegacyThrottleMetric]) -> list[LegacyThrottleMetricView]:
    views: list[LegacyThrottleMetricView] = []
    for item in items:
        views.append(to_legacy_throttle_metric_view(item))
    return views


def sum_legacy_throttle_metric_view(view: LegacyThrottleMetricView) -> float:
    parsed_version = int(view.version)
    parsed_priority = int(view.priority)
    parsed_capacity = int(view.capacity)
    return float(parsed_version) + float(parsed_priority) + float(parsed_capacity)


@dataclass
class LegacyThrottleMetricReport:
    """Totals of legacy throttle metrics by title."""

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


def build_legacy_throttle_metric_report(
    title: str,
    items: list[LegacyThrottleMetric],
    clock: Clock,
) -> LegacyThrottleMetricReport:
    groups: dict[str, list[LegacyThrottleMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyThrottleMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return LegacyThrottleMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_legacy_throttle_metric(score: float) -> str:
    """Names the band a legacy throttle metric score falls in."""
    if score < 16.3:
        return "low"
    if score < 20.7:
        return "medium"
    if score < 41.4:
        return "elevated"
    if score < 62.1:
        return "high"
    return "ok"


def legacy_throttle_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def legacy_throttle_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_throttle_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25200.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25200.0:
            break
        spent += amount
        accepted += 1
    return accepted
