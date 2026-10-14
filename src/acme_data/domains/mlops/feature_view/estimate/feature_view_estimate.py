"""Feature view estimates: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FeatureViewEstimateStatus(StrEnum):
    """Where a feature view estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FeatureViewEstimate:
    """A feature view estimate. Its code is unique within a tenant."""

    code: str
    name: str
    feature_name: str
    freshness_hours: int
    discount: float
    category: str
    updated_at: int
    status: FeatureViewEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewEstimateStatus) -> bool:
        match self.status:
            case FeatureViewEstimateStatus.CREATED:
                return next_ == FeatureViewEstimateStatus.PUBLISHED or next_ == FeatureViewEstimateStatus.RETIRED
            case FeatureViewEstimateStatus.VALIDATED:
                return next_ == FeatureViewEstimateStatus.PUBLISHED or next_ == FeatureViewEstimateStatus.RETIRED
            case FeatureViewEstimateStatus.PUBLISHED:
                return next_ == FeatureViewEstimateStatus.RETIRED
        return False

    def move_to(self, next_: FeatureViewEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_value(self) -> float:
        return round(float(self.updated_at) - self.discount, 2)

    def copy(self) -> FeatureViewEstimate:
        return FeatureViewEstimate(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            freshness_hours=self.freshness_hours,
            discount=self.discount,
            category=self.category,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_feature_view_estimate(code: str, name: str) -> FeatureViewEstimate:
    """Starts a feature view estimate in status created."""
    return FeatureViewEstimate(
        code=code,
        name=name,
        feature_name="",
        freshness_hours=0,
        discount=0.0,
        category="",
        updated_at=0,
        status=FeatureViewEstimateStatus.CREATED,
    )


class FeatureViewEstimateStore(Protocol):
    """Keeps feature view estimates by code."""

    def find(self, code: str) -> FeatureViewEstimate | None: ...

    def save(self, item: FeatureViewEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewEstimate]: ...


@dataclass
class MemoryFeatureViewEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewEstimate]
    order: list[str]

    def find(self, code: str) -> FeatureViewEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewEstimate) -> None:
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

    def list(self) -> list[FeatureViewEstimate]:
        out: list[FeatureViewEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_estimate_store() -> FeatureViewEstimateStore:
    return MemoryFeatureViewEstimateStore(items={}, order=[])


@dataclass
class CachedFeatureViewEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewEstimateStore
    entries: dict[str, FeatureViewEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewEstimate]:
        return self.inner.list()


def new_cached_feature_view_estimate_store(
    inner: MemoryFeatureViewEstimateStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewEstimateStore:
    return CachedFeatureViewEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FeatureViewEstimateQuery:
    """Selects feature view estimates. Empty fields match all."""

    category: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewEstimate) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewEstimate]) -> list[FeatureViewEstimate]:
        matched: list[FeatureViewEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_estimates(
    store: FeatureViewEstimateStore,
    query: FeatureViewEstimateQuery,
) -> list[FeatureViewEstimate]:
    return query.apply(store.list())


class FeatureViewEstimateFactor(Protocol):
    """One step of the feature view estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewEstimate, value: float) -> float: ...


@dataclass
class RoundingFeatureViewEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedFeatureViewEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFeatureViewEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FeatureViewEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FeatureViewEstimateEngine:
    """Runs the feature view estimate steps in order and keeps a trace of each."""

    steps: list[FeatureViewEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FeatureViewEstimate) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[FeatureViewEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_feature_view_estimate_engine(flags: Registry) -> FeatureViewEstimateEngine:
    return FeatureViewEstimateEngine(
        steps=[RoundingFeatureViewEstimateAdjuster(step=5.0), FlaggedFeatureViewEstimateAdjuster(flags=flags, flag="feature-view-estimate-primary", percent=4.7), TieredFeatureViewEstimateAdjuster(bounds=[713.0, 4704.0, 9143.0, 9289.0], rates=[0.98, 1.1, 1.15, 1.1])],
        trace=[],
        floor=3.5,
        ceiling=50868.1,
    )


@dataclass
class FeatureViewEstimateView:
    """How screens and exports show a feature view estimate."""

    code_text: str
    name: str
    feature_name_text: str
    freshness_hours: str
    discount: str
    category_text: str
    updated_at: str
    status_label: str


def to_feature_view_estimate_view(item: FeatureViewEstimate) -> FeatureViewEstimateView:
    return FeatureViewEstimateView(
        code_text=item.code,
        name=item.name,
        feature_name_text=item.feature_name,
        freshness_hours=str(item.freshness_hours),
        discount=format(item.discount, ".2f"),
        category_text=item.category,
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_estimate_views(items: list[FeatureViewEstimate]) -> list[FeatureViewEstimateView]:
    views: list[FeatureViewEstimateView] = []
    for item in items:
        views.append(to_feature_view_estimate_view(item))
    return views


def sum_feature_view_estimate_view(view: FeatureViewEstimateView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_discount = float(view.discount)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_freshness_hours) + parsed_discount + float(parsed_updated_at)


@dataclass
class FeatureViewEstimateReport:
    """Totals of feature view estimates by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_feature_view_estimate_report(
    title: str,
    items: list[FeatureViewEstimate],
    clock: Clock,
) -> FeatureViewEstimateReport:
    groups: dict[str, list[FeatureViewEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FeatureViewEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return FeatureViewEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def feature_view_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def feature_view_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1014.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1014.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_feature_view_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
