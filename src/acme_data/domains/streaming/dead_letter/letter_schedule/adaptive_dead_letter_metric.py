"""Adaptive dead letter metrics: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveDeadLetterMetricStatus(StrEnum):
    """Where a adaptive dead letter metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveDeadLetterMetric:
    """A adaptive dead letter metric. Its code is unique within a tenant."""

    code: str
    title: str
    budget: float
    category: str
    currency: str
    feature_name: str
    null_ratio: float
    status: AdaptiveDeadLetterMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDeadLetterMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDeadLetterMetricStatus) -> bool:
        match self.status:
            case AdaptiveDeadLetterMetricStatus.IDLE:
                return next_ == AdaptiveDeadLetterMetricStatus.WARMING or next_ == AdaptiveDeadLetterMetricStatus.DRAINING
            case AdaptiveDeadLetterMetricStatus.WARMING:
                match next_:
                    case AdaptiveDeadLetterMetricStatus.DRAINING | AdaptiveDeadLetterMetricStatus.STOPPED:
                        return True
                return False
            case AdaptiveDeadLetterMetricStatus.READY:
                return next_ == AdaptiveDeadLetterMetricStatus.DRAINING or next_ == AdaptiveDeadLetterMetricStatus.STOPPED
            case AdaptiveDeadLetterMetricStatus.DRAINING:
                match next_:
                    case AdaptiveDeadLetterMetricStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveDeadLetterMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive dead letter metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive dead letter metric'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.null_ratio * self.budget, 2)

    def copy(self) -> AdaptiveDeadLetterMetric:
        return AdaptiveDeadLetterMetric(
            code=self.code,
            title=self.title,
            budget=self.budget,
            category=self.category,
            currency=self.currency,
            feature_name=self.feature_name,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_adaptive_dead_letter_metric(code: str, title: str) -> AdaptiveDeadLetterMetric:
    """Starts a adaptive dead letter metric in status idle."""
    return AdaptiveDeadLetterMetric(
        code=code,
        title=title,
        budget=0.0,
        category="",
        currency="",
        feature_name="",
        null_ratio=0.0,
        status=AdaptiveDeadLetterMetricStatus.IDLE,
    )


class AdaptiveDeadLetterMetricStore(Protocol):
    """Keeps adaptive dead letter metrics by code."""

    def find(self, code: str) -> AdaptiveDeadLetterMetric | None: ...

    def save(self, item: AdaptiveDeadLetterMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveDeadLetterMetric]: ...


@dataclass
class MemoryAdaptiveDeadLetterMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveDeadLetterMetric]
    order: list[str]

    def find(self, code: str) -> AdaptiveDeadLetterMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveDeadLetterMetric) -> None:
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

    def list(self) -> list[AdaptiveDeadLetterMetric]:
        out: list[AdaptiveDeadLetterMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_dead_letter_metric_store() -> AdaptiveDeadLetterMetricStore:
    return MemoryAdaptiveDeadLetterMetricStore(items={}, order=[])


@dataclass
class CachedAdaptiveDeadLetterMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveDeadLetterMetricStore
    entries: dict[str, AdaptiveDeadLetterMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveDeadLetterMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveDeadLetterMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveDeadLetterMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveDeadLetterMetric]:
        return self.inner.list()


def new_cached_adaptive_dead_letter_metric_store(
    inner: MemoryAdaptiveDeadLetterMetricStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveDeadLetterMetricStore:
    return CachedAdaptiveDeadLetterMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveDeadLetterMetricQuery:
    """Selects adaptive dead letter metrics. Empty fields match all."""

    category: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveDeadLetterMetric) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveDeadLetterMetric]) -> list[AdaptiveDeadLetterMetric]:
        matched: list[AdaptiveDeadLetterMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_dead_letter_metrics(
    store: AdaptiveDeadLetterMetricStore,
    query: AdaptiveDeadLetterMetricQuery,
) -> list[AdaptiveDeadLetterMetric]:
    return query.apply(store.list())


@dataclass
class AdaptiveDeadLetterMetricView:
    """How screens and exports show a adaptive dead letter metric."""

    code: str
    title: str
    budget: str
    category: str
    currency: str
    feature_name: str
    null_ratio: str
    status_label: str


def to_adaptive_dead_letter_metric_view(item: AdaptiveDeadLetterMetric) -> AdaptiveDeadLetterMetricView:
    return AdaptiveDeadLetterMetricView(
        code=truncate(item.code, 64),
        title=item.title,
        budget=format(item.budget, ".2f"),
        category=item.category,
        currency=truncate(item.currency, 64),
        feature_name=item.feature_name,
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_dead_letter_metric_views(
    items: list[AdaptiveDeadLetterMetric],
) -> list[AdaptiveDeadLetterMetricView]:
    views: list[AdaptiveDeadLetterMetricView] = []
    for item in items:
        views.append(to_adaptive_dead_letter_metric_view(item))
    return views


def sum_adaptive_dead_letter_metric_view(view: AdaptiveDeadLetterMetricView) -> float:
    parsed_budget = float(view.budget)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_budget + parsed_null_ratio


@dataclass
class AdaptiveDeadLetterMetricReport:
    """Totals of adaptive dead letter metrics by category."""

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


def build_adaptive_dead_letter_metric_report(
    title: str,
    items: list[AdaptiveDeadLetterMetric],
    clock: Clock,
) -> AdaptiveDeadLetterMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveDeadLetterMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_adaptive_dead_letter_metric(score: float) -> str:
    """Names the band a adaptive dead letter metric score falls in."""
    if score < 10.4:
        return "ok"
    if score < 11.8:
        return "watch"
    if score < 40.3:
        return "low"
    if score < 54.5:
        return "critical"
    return "high"


def probe_adaptive_dead_letter_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-dead-letter-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_adaptive_dead_letter_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_dead_letter_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
