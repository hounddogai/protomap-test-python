"""Lenient cache entry metrics: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientCacheEntryMetricStatus(StrEnum):
    """Where a lenient cache entry metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientCacheEntryMetric:
    """A lenient cache entry metric as the cache entry team keeps it."""

    code: str
    name: str
    floor_value: float
    sequence: int
    weight: float
    summary: str
    ends_at: int
    status: LenientCacheEntryMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCacheEntryMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientCacheEntryMetricStatus) -> bool:
        match self.status:
            case LenientCacheEntryMetricStatus.IDLE:
                return next_ == LenientCacheEntryMetricStatus.WARMING or next_ == LenientCacheEntryMetricStatus.STOPPED
            case LenientCacheEntryMetricStatus.WARMING:
                return next_ == LenientCacheEntryMetricStatus.STOPPED
            case LenientCacheEntryMetricStatus.READY:
                match next_:
                    case LenientCacheEntryMetricStatus.STOPPED:
                        return True
                return False
            case LenientCacheEntryMetricStatus.DRAINING:
                return next_ == LenientCacheEntryMetricStatus.STOPPED
        return False

    def move_to(self, next_: LenientCacheEntryMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient cache entry metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'lenient cache entry metric'} {self.code}"

    def projected_total(self) -> float:
        return round(self.floor_value + self.weight, 2)

    def copy(self) -> LenientCacheEntryMetric:
        return LenientCacheEntryMetric(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            sequence=self.sequence,
            weight=self.weight,
            summary=self.summary,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_cache_entry_metric(code: str, name: str) -> LenientCacheEntryMetric:
    """Starts a lenient cache entry metric in status idle."""
    return LenientCacheEntryMetric(
        code=code,
        name=name,
        floor_value=0.0,
        sequence=0,
        weight=0.0,
        summary="",
        ends_at=0,
        status=LenientCacheEntryMetricStatus.IDLE,
    )


class LenientCacheEntryMetricRule(Protocol):
    """A rule a lenient cache entry metric must pass. Check returns its problems, or none."""

    def check(self, item: LenientCacheEntryMetric) -> list[str]: ...


@dataclass
class LenientCacheEntryMetricWeightRangeRule:
    min: float
    max: float

    def check(self, item: LenientCacheEntryMetric) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientCacheEntryMetricFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: LenientCacheEntryMetric) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class LenientCacheEntryMetricSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LenientCacheEntryMetric) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class LenientCacheEntryMetricValidator:
    """Runs every rule of a lenient cache entry metric."""

    rules: list[LenientCacheEntryMetricRule]

    def validate(self, item: LenientCacheEntryMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientCacheEntryMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCacheEntryMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_cache_entry_metric_validator() -> LenientCacheEntryMetricValidator:
    return LenientCacheEntryMetricValidator(
        rules=[LenientCacheEntryMetricWeightRangeRule(min=5.4, max=3121.8), LenientCacheEntryMetricFloorValueRangeRule(min=1.0, max=2437.6), LenientCacheEntryMetricSequenceRangeRule(min=32, max=120)],
    )


class LenientCacheEntryMetricStore(Protocol):
    """Keeps lenient cache entry metrics by code."""

    def find(self, code: str) -> LenientCacheEntryMetric | None: ...

    def save(self, item: LenientCacheEntryMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCacheEntryMetric]: ...


@dataclass
class MemoryLenientCacheEntryMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCacheEntryMetric]
    order: list[str]

    def find(self, code: str) -> LenientCacheEntryMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCacheEntryMetric) -> None:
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

    def list(self) -> list[LenientCacheEntryMetric]:
        out: list[LenientCacheEntryMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_cache_entry_metric_store() -> LenientCacheEntryMetricStore:
    return MemoryLenientCacheEntryMetricStore(items={}, order=[])


@dataclass
class CachedLenientCacheEntryMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCacheEntryMetricStore
    entries: dict[str, LenientCacheEntryMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCacheEntryMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCacheEntryMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCacheEntryMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCacheEntryMetric]:
        return self.inner.list()


def new_cached_lenient_cache_entry_metric_store(
    inner: MemoryLenientCacheEntryMetricStore,
    ttl: int,
    clock: Clock,
) -> LenientCacheEntryMetricStore:
    return CachedLenientCacheEntryMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCacheEntryMetricQuery:
    """Selects lenient cache entry metrics. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCacheEntryMetric) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCacheEntryMetric]) -> list[LenientCacheEntryMetric]:
        matched: list[LenientCacheEntryMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_cache_entry_metrics(
    store: LenientCacheEntryMetricStore,
    query: LenientCacheEntryMetricQuery,
) -> list[LenientCacheEntryMetric]:
    return query.apply(store.list())


class LenientCacheEntryMetricAdjuster(Protocol):
    """One step of the lenient cache entry metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientCacheEntryMetric, value: float) -> float: ...


@dataclass
class CapLenientCacheEntryMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientCacheEntryMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameLenientCacheEntryMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LenientCacheEntryMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredLenientCacheEntryMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientCacheEntryMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientCacheEntryMetricSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: LenientCacheEntryMetric, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class FlaggedLenientCacheEntryMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientCacheEntryMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLenientCacheEntryMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientCacheEntryMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientCacheEntryMetricEngine:
    """Runs the lenient cache entry metric steps in order and keeps a trace of each."""

    steps: list[LenientCacheEntryMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientCacheEntryMetric) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientCacheEntryMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_cache_entry_metric_engine(flags: Registry) -> LenientCacheEntryMetricEngine:
    return LenientCacheEntryMetricEngine(
        steps=[CapLenientCacheEntryMetricAdjuster(cap=24204.0), NameLenientCacheEntryMetricAdjuster(factors={"west": 0.99, "south": 1.4, "retail": 1.03}), TieredLenientCacheEntryMetricAdjuster(bounds=[149.0, 5767.0, 7938.0, 9984.0], rates=[0.92, 0.81, 1.14, 1.12]), LenientCacheEntryMetricSequenceOffsetAdjuster(weight=1.19), FlaggedLenientCacheEntryMetricAdjuster(flags=flags, flag="lenient-cache-entry-metric-rolling", percent=2.1), PercentLenientCacheEntryMetricAdjuster(percent=24.6)],
        trace=[],
        floor=2.6,
        ceiling=71230.8,
    )


@dataclass
class LenientCacheEntryMetricView:
    """How screens and exports show a lenient cache entry metric."""

    code: str
    name: str
    floor_value: str
    sequence: str
    weight: str
    summary: str
    ends_at: str
    status_label: str


def to_lenient_cache_entry_metric_view(item: LenientCacheEntryMetric) -> LenientCacheEntryMetricView:
    return LenientCacheEntryMetricView(
        code=truncate(item.code, 40),
        name=item.name,
        floor_value=format(item.floor_value, ".2f"),
        sequence=str(item.sequence),
        weight=format(item.weight, ".2f"),
        summary=truncate(item.summary, 40),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_cache_entry_metric_views(items: list[LenientCacheEntryMetric]) -> list[LenientCacheEntryMetricView]:
    views: list[LenientCacheEntryMetricView] = []
    for item in items:
        views.append(to_lenient_cache_entry_metric_view(item))
    return views


def sum_lenient_cache_entry_metric_view(view: LenientCacheEntryMetricView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_sequence = int(view.sequence)
    parsed_weight = float(view.weight)
    return parsed_floor_value + float(parsed_sequence) + parsed_weight


@dataclass
class LenientCacheEntryMetricReport:
    """Totals of lenient cache entry metrics by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_lenient_cache_entry_metric_report(
    title: str,
    items: list[LenientCacheEntryMetric],
    clock: Clock,
) -> LenientCacheEntryMetricReport:
    groups: dict[str, list[LenientCacheEntryMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientCacheEntryMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return LenientCacheEntryMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientCacheEntryMetricService:
    """Moves lenient cache entry metrics through their life cycle and keeps a journal of what it did."""

    store: LenientCacheEntryMetricStore
    validator: LenientCacheEntryMetricValidator
    clock: Clock
    journal: list[str]
    engine: LenientCacheEntryMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient cache entry metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientCacheEntryMetricStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient cache entry metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientCacheEntryMetricStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient cache entry metric {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_cache_entry_metric_service(
    store: LenientCacheEntryMetricStore,
    clock: Clock,
    flags: Registry,
) -> LenientCacheEntryMetricService:
    return LenientCacheEntryMetricService(
        store=store,
        validator=default_lenient_cache_entry_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_cache_entry_metric_engine(flags),
    )


def classify_lenient_cache_entry_metric(score: float) -> str:
    """Names the band a lenient cache entry metric score falls in."""
    if score < 30.0:
        return "minimal"
    if score < 31.8:
        return "watch"
    if score < 67.4:
        return "elevated"
    if score < 79.0:
        return "ok"
    return "critical"


def probe_lenient_cache_entry_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-cache-entry-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
