"""Default join path metrics: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.allocation.manual_cache_entry_override import (
    normalize_manual_cache_entry_override_code,
)
from acme_data.domains.semantic.cache_entry.allocation.regional_cache_entry_preference import (
    RegionalCacheEntryPreference,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultJoinPathMetricStatus(StrEnum):
    """Where a default join path metric is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultJoinPathMetric:
    """A default join path metric. Its code is unique within a tenant."""

    code: str
    label: str
    freshness_hours: int
    starts_at: int
    region: str
    ceiling: float
    status: DefaultJoinPathMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultJoinPathMetricStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultJoinPathMetricStatus) -> bool:
        match self.status:
            case DefaultJoinPathMetricStatus.DRAFT:
                match next_:
                    case DefaultJoinPathMetricStatus.ACTIVE | DefaultJoinPathMetricStatus.SUSPENDED:
                        return True
                return False
            case DefaultJoinPathMetricStatus.PENDING:
                return next_ == DefaultJoinPathMetricStatus.ACTIVE
            case DefaultJoinPathMetricStatus.ACTIVE:
                match next_:
                    case DefaultJoinPathMetricStatus.SUSPENDED | DefaultJoinPathMetricStatus.CLOSED:
                        return True
                return False
            case DefaultJoinPathMetricStatus.SUSPENDED:
                return next_ == DefaultJoinPathMetricStatus.CLOSED
        return False

    def move_to(self, next_: DefaultJoinPathMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default join path metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'default join path metric'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.starts_at) + self.ceiling, 2)

    def copy(self) -> DefaultJoinPathMetric:
        return DefaultJoinPathMetric(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            starts_at=self.starts_at,
            region=self.region,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_join_path_metric(code: str, label: str) -> DefaultJoinPathMetric:
    """Starts a default join path metric in status draft."""
    return DefaultJoinPathMetric(
        code=code,
        label=label,
        freshness_hours=0,
        starts_at=0,
        region="",
        ceiling=0.0,
        status=DefaultJoinPathMetricStatus.DRAFT,
    )


class DefaultJoinPathMetricRule(Protocol):
    """A rule a default join path metric must pass. Check returns its problems, or none."""

    def check(self, item: DefaultJoinPathMetric) -> list[str]: ...


@dataclass
class DefaultJoinPathMetricLabelLengthRule:
    max_length: int

    def check(self, item: DefaultJoinPathMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultJoinPathMetricCodePrefixRule:
    prefix: str

    def check(self, item: DefaultJoinPathMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultJoinPathMetricAllowedRegionRule:
    allowed: list[str]

    def check(self, item: DefaultJoinPathMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is not allowed"]
        return []


@dataclass
class DefaultJoinPathMetricValidator:
    """Runs every rule of a default join path metric."""

    rules: list[DefaultJoinPathMetricRule]

    def validate(self, item: DefaultJoinPathMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultJoinPathMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultJoinPathMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_join_path_metric_validator() -> DefaultJoinPathMetricValidator:
    return DefaultJoinPathMetricValidator(
        rules=[DefaultJoinPathMetricLabelLengthRule(max_length=120), DefaultJoinPathMetricCodePrefixRule(prefix="OPS"), DefaultJoinPathMetricAllowedRegionRule(allowed=["seasonal"])],
    )


class DefaultJoinPathMetricStore(Protocol):
    """Keeps default join path metrics by code."""

    def find(self, code: str) -> DefaultJoinPathMetric | None: ...

    def save(self, item: DefaultJoinPathMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultJoinPathMetric]: ...


@dataclass
class MemoryDefaultJoinPathMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultJoinPathMetric]
    order: list[str]

    def find(self, code: str) -> DefaultJoinPathMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultJoinPathMetric) -> None:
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

    def list(self) -> list[DefaultJoinPathMetric]:
        out: list[DefaultJoinPathMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_join_path_metric_store() -> DefaultJoinPathMetricStore:
    return MemoryDefaultJoinPathMetricStore(items={}, order=[])


@dataclass
class CachedDefaultJoinPathMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultJoinPathMetricStore
    entries: dict[str, DefaultJoinPathMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultJoinPathMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultJoinPathMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultJoinPathMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultJoinPathMetric]:
        return self.inner.list()


def new_cached_default_join_path_metric_store(
    inner: MemoryDefaultJoinPathMetricStore,
    ttl: int,
    clock: Clock,
) -> DefaultJoinPathMetricStore:
    return CachedDefaultJoinPathMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultJoinPathMetricQuery:
    """Selects default join path metrics. Empty fields match all."""

    region: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultJoinPathMetric) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultJoinPathMetric]) -> list[DefaultJoinPathMetric]:
        matched: list[DefaultJoinPathMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_join_path_metrics(
    store: DefaultJoinPathMetricStore,
    query: DefaultJoinPathMetricQuery,
) -> list[DefaultJoinPathMetric]:
    return query.apply(store.list())


class DefaultJoinPathMetricStep(Protocol):
    """One step of the default join path metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultJoinPathMetric, value: float) -> float: ...


@dataclass
class DefaultJoinPathMetricFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: DefaultJoinPathMetric, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class MinimumDefaultJoinPathMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultJoinPathMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultJoinPathMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultJoinPathMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultJoinPathMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultJoinPathMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingDefaultJoinPathMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultJoinPathMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultJoinPathMetricEngine:
    """Runs the default join path metric steps in order and keeps a trace of each."""

    steps: list[DefaultJoinPathMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultJoinPathMetric) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultJoinPathMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_join_path_metric_engine() -> DefaultJoinPathMetricEngine:
    return DefaultJoinPathMetricEngine(
        steps=[DefaultJoinPathMetricFreshnessHoursOffsetAdjuster(weight=1.26), MinimumDefaultJoinPathMetricAdjuster(minimum=11.1), PercentDefaultJoinPathMetricAdjuster(percent=-6.9), TieredDefaultJoinPathMetricAdjuster(bounds=[3162.0, 3238.0], rates=[1.05, 0.92]), RoundingDefaultJoinPathMetricAdjuster(step=0.1)],
        trace=[],
        floor=3.3,
        ceiling=28414.9,
    )


@dataclass
class DefaultJoinPathMetricView:
    """How screens and exports show a default join path metric."""

    code: str
    label: str
    freshness_hours: str
    starts_at_text: str
    region: str
    ceiling: str
    status_label: str


def to_default_join_path_metric_view(item: DefaultJoinPathMetric) -> DefaultJoinPathMetricView:
    return DefaultJoinPathMetricView(
        code=truncate(item.code, 120),
        label=item.label,
        freshness_hours=str(item.freshness_hours),
        starts_at_text=str(item.starts_at),
        region=item.region,
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_join_path_metric_views(items: list[DefaultJoinPathMetric]) -> list[DefaultJoinPathMetricView]:
    views: list[DefaultJoinPathMetricView] = []
    for item in items:
        views.append(to_default_join_path_metric_view(item))
    return views


def sum_default_join_path_metric_view(view: DefaultJoinPathMetricView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_starts_at = int(view.starts_at_text)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_freshness_hours) + float(parsed_starts_at) + parsed_ceiling


@dataclass
class DefaultJoinPathMetricReport:
    """Totals of default join path metrics by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_default_join_path_metric_report(
    title: str,
    items: list[DefaultJoinPathMetric],
    clock: Clock,
) -> DefaultJoinPathMetricReport:
    groups: dict[str, list[DefaultJoinPathMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultJoinPathMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return DefaultJoinPathMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultJoinPathMetricCoordinator:
    """Moves default join path metrics through their life cycle and keeps a journal of what it did."""

    store: DefaultJoinPathMetricStore
    validator: DefaultJoinPathMetricValidator
    clock: Clock
    journal: list[str]
    engine: DefaultJoinPathMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default join path metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultJoinPathMetricStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default join path metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultJoinPathMetricStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default join path metric {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_join_path_metric_coordinator(
    store: DefaultJoinPathMetricStore,
    clock: Clock,
) -> DefaultJoinPathMetricCoordinator:
    return DefaultJoinPathMetricCoordinator(
        store=store,
        validator=default_default_join_path_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_default_join_path_metric_engine(),
    )


def normalize_default_join_path_metric_code(code: str) -> str:
    """Puts a default join path metric code in its canonical DJPM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DJPM-"):
        return clean
    return f"DJPM-{clean.replace(' ', '-')}"


def merge_default_join_path_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_default_join_path_metric(score: float) -> str:
    """Names the band a default join path metric score falls in."""
    if score < 44.3:
        return "minimal"
    if score < 71.1:
        return "ok"
    return "medium"


def default_join_path_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_regional_cache_entry_preferences_for_metric(
    items: list[RegionalCacheEntryPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_default_join_path_metrics_from_preference(
    items: list[RegionalCacheEntryPreference],
) -> list[DefaultJoinPathMetric]:
    out: list[DefaultJoinPathMetric] = []
    for item in items:
        derived = new_default_join_path_metric(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_default_join_path_metric(item: DefaultJoinPathMetric) -> str:
    return normalize_manual_cache_entry_override_code(item.code)
