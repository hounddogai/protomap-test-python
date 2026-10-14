"""Metric digests: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.mapping.adaptive_experiment_mapping import (
    adaptive_experiment_mapping_weight,
)
from acme_data.domains.experimentation.experiment.mapping.capped_experiment_manifest import CappedExperimentManifest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MetricDigestStatus(StrEnum):
    """Where a metric digest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MetricDigest:
    """The record of a metric digest and its current status."""

    code: str
    name: str
    batch_size: int
    expires_at: int
    revision: int
    ceiling: float
    status: MetricDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricDigestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MetricDigestStatus) -> bool:
        match self.status:
            case MetricDigestStatus.PLANNED:
                match next_:
                    case MetricDigestStatus.SCHEDULED:
                        return True
                return False
            case MetricDigestStatus.SCHEDULED:
                return next_ == MetricDigestStatus.CANCELLED
            case MetricDigestStatus.IN_PROGRESS:
                match next_:
                    case MetricDigestStatus.CANCELLED:
                        return True
                return False
            case MetricDigestStatus.COMPLETED:
                match next_:
                    case MetricDigestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'metric digest'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.ceiling * float(self.expires_at), 2)

    def copy(self) -> MetricDigest:
        return MetricDigest(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            expires_at=self.expires_at,
            revision=self.revision,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_metric_digest(code: str, name: str) -> MetricDigest:
    """Starts a metric digest in status planned."""
    return MetricDigest(
        code=code,
        name=name,
        batch_size=0,
        expires_at=0,
        revision=0,
        ceiling=0.0,
        status=MetricDigestStatus.PLANNED,
    )


class MetricDigestStore(Protocol):
    """Keeps metric digests by code."""

    def find(self, code: str) -> MetricDigest | None: ...

    def save(self, item: MetricDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricDigest]: ...


@dataclass
class MemoryMetricDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricDigest]
    order: list[str]

    def find(self, code: str) -> MetricDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricDigest) -> None:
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

    def list(self) -> list[MetricDigest]:
        out: list[MetricDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_digest_store() -> MetricDigestStore:
    return MemoryMetricDigestStore(items={}, order=[])


@dataclass
class CachedMetricDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricDigestStore
    entries: dict[str, MetricDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricDigest]:
        return self.inner.list()


def new_cached_metric_digest_store(inner: MemoryMetricDigestStore, ttl: int, clock: Clock) -> MetricDigestStore:
    return CachedMetricDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricDigestQuery:
    """Selects metric digests. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricDigest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricDigest]) -> list[MetricDigest]:
        matched: list[MetricDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_digests(store: MetricDigestStore, query: MetricDigestQuery) -> list[MetricDigest]:
    return query.apply(store.list())


class MetricDigestFactor(Protocol):
    """One step of the metric digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricDigest, value: float) -> float: ...


@dataclass
class TieredMetricDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingMetricDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumMetricDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MetricDigestRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: MetricDigest, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class FlaggedMetricDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MetricDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MetricDigestEngine:
    """Runs the metric digest steps in order and keeps a trace of each."""

    steps: list[MetricDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MetricDigest) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_metric_digest_engine(flags: Registry) -> MetricDigestEngine:
    return MetricDigestEngine(
        steps=[TieredMetricDigestAdjuster(bounds=[1315.0, 8398.0], rates=[0.87, 1.07]), RoundingMetricDigestAdjuster(step=0.5), MinimumMetricDigestAdjuster(minimum=8.1), MetricDigestRevisionOffsetAdjuster(weight=0.9), FlaggedMetricDigestAdjuster(flags=flags, flag="metric-digest-lenient", percent=6.6)],
        trace=[],
        floor=2.4,
        ceiling=39808.8,
    )


@dataclass
class MetricDigestView:
    """How screens and exports show a metric digest."""

    code: str
    name: str
    batch_size: str
    expires_at_text: str
    revision_text: str
    ceiling_text: str
    status_label: str


def to_metric_digest_view(item: MetricDigest) -> MetricDigestView:
    return MetricDigestView(
        code=truncate(item.code, 80),
        name=item.name,
        batch_size=str(item.batch_size),
        expires_at_text=str(item.expires_at),
        revision_text=str(item.revision),
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_metric_digest_views(items: list[MetricDigest]) -> list[MetricDigestView]:
    views: list[MetricDigestView] = []
    for item in items:
        views.append(to_metric_digest_view(item))
    return views


def sum_metric_digest_view(view: MetricDigestView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_expires_at = int(view.expires_at_text)
    parsed_revision = int(view.revision_text)
    return float(parsed_batch_size) + float(parsed_expires_at) + float(parsed_revision)


@dataclass
class MetricDigestReport:
    """Totals of metric digests by name."""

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


def build_metric_digest_report(title: str, items: list[MetricDigest], clock: Clock) -> MetricDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return MetricDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_metric_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_metric_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_metric_digest(score: float) -> str:
    """Names the band a metric digest score falls in."""
    if score < 31.3:
        return "minimal"
    if score < 77.4:
        return "low"
    return "critical"


def metric_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34442.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34442.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_capped_experiment_manifests_for_digest(items: list[CappedExperimentManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_metric_digests_from_manifest(items: list[CappedExperimentManifest]) -> list[MetricDigest]:
    out: list[MetricDigest] = []
    for item in items:
        derived = new_metric_digest(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_metric_digest(item: MetricDigest) -> float:
    return adaptive_experiment_mapping_weight(4, True)
