"""Scheduled shadow metrics: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.mapping.evaluation_audit import EvaluationAudit
from acme_data.domains.mlops.evaluation.mapping.fallback_evaluation_mapping import (
    fallback_evaluation_mapping_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledShadowMetricStatus(StrEnum):
    """Where a scheduled shadow metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledShadowMetric:
    """The record of a scheduled shadow metric and its current status."""

    code: str
    label: str
    archived: bool
    revision: int
    score: float
    duration_minutes: int
    version: int
    status: ScheduledShadowMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledShadowMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledShadowMetricStatus) -> bool:
        match self.status:
            case ScheduledShadowMetricStatus.REQUESTED:
                return next_ == ScheduledShadowMetricStatus.GRANTED or next_ == ScheduledShadowMetricStatus.REVOKED
            case ScheduledShadowMetricStatus.GRANTED:
                match next_:
                    case ScheduledShadowMetricStatus.REVOKED:
                        return True
                return False
            case ScheduledShadowMetricStatus.REVOKED:
                match next_:
                    case ScheduledShadowMetricStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledShadowMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled shadow metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_value(self) -> float:
        return round(self.score * float(self.duration_minutes), 2)

    def copy(self) -> ScheduledShadowMetric:
        return ScheduledShadowMetric(
            code=self.code,
            label=self.label,
            archived=self.archived,
            revision=self.revision,
            score=self.score,
            duration_minutes=self.duration_minutes,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_shadow_metric(code: str, label: str) -> ScheduledShadowMetric:
    """Starts a scheduled shadow metric in status requested."""
    return ScheduledShadowMetric(
        code=code,
        label=label,
        archived=False,
        revision=0,
        score=0.0,
        duration_minutes=0,
        version=0,
        status=ScheduledShadowMetricStatus.REQUESTED,
    )


class ScheduledShadowMetricStore(Protocol):
    """Keeps scheduled shadow metrics by code."""

    def find(self, code: str) -> ScheduledShadowMetric | None: ...

    def save(self, item: ScheduledShadowMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledShadowMetric]: ...


@dataclass
class MemoryScheduledShadowMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledShadowMetric]
    order: list[str]

    def find(self, code: str) -> ScheduledShadowMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledShadowMetric) -> None:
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

    def list(self) -> list[ScheduledShadowMetric]:
        out: list[ScheduledShadowMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_shadow_metric_store() -> ScheduledShadowMetricStore:
    return MemoryScheduledShadowMetricStore(items={}, order=[])


@dataclass
class CachedScheduledShadowMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledShadowMetricStore
    entries: dict[str, ScheduledShadowMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledShadowMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledShadowMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledShadowMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledShadowMetric]:
        return self.inner.list()


def new_cached_scheduled_shadow_metric_store(
    inner: MemoryScheduledShadowMetricStore,
    ttl: int,
    clock: Clock,
) -> ScheduledShadowMetricStore:
    return CachedScheduledShadowMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledShadowMetricQuery:
    """Selects scheduled shadow metrics. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledShadowMetric) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledShadowMetric]) -> list[ScheduledShadowMetric]:
        matched: list[ScheduledShadowMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_shadow_metrics(
    store: ScheduledShadowMetricStore,
    query: ScheduledShadowMetricQuery,
) -> list[ScheduledShadowMetric]:
    return query.apply(store.list())


class ScheduledShadowMetricFactor(Protocol):
    """One step of the scheduled shadow metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledShadowMetric, value: float) -> float: ...


@dataclass
class TieredScheduledShadowMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledShadowMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelScheduledShadowMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduledShadowMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledShadowMetricScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: ScheduledShadowMetric, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class CapScheduledShadowMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledShadowMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumScheduledShadowMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledShadowMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentScheduledShadowMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledShadowMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledShadowMetricEngine:
    """Runs the scheduled shadow metric steps in order and keeps a trace of each."""

    steps: list[ScheduledShadowMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledShadowMetric) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledShadowMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_shadow_metric_engine() -> ScheduledShadowMetricEngine:
    return ScheduledShadowMetricEngine(
        steps=[TieredScheduledShadowMetricAdjuster(bounds=[5567.0, 7331.0, 7527.0, 9312.0], rates=[0.92, 0.82, 1.16, 1.16]), LabelScheduledShadowMetricAdjuster(factors={"west": 0.8}), ScheduledShadowMetricScoreOffsetAdjuster(weight=0.22), CapScheduledShadowMetricAdjuster(cap=15219.0), MinimumScheduledShadowMetricAdjuster(minimum=6.2), PercentScheduledShadowMetricAdjuster(percent=23.5)],
        trace=[],
        floor=4.9,
        ceiling=73070.0,
    )


@dataclass
class ScheduledShadowMetricReport:
    """Totals of scheduled shadow metrics by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_scheduled_shadow_metric_report(
    title: str,
    items: list[ScheduledShadowMetric],
    clock: Clock,
) -> ScheduledShadowMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledShadowMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_scheduled_shadow_metric(score: float) -> str:
    """Names the band a scheduled shadow metric score falls in."""
    if score < 3.4:
        return "watch"
    if score < 18.2:
        return "minimal"
    if score < 88.2:
        return "ok"
    if score < 98.5:
        return "critical"
    return "low"


def normalize_scheduled_shadow_metric_code(code: str) -> str:
    """Puts a scheduled shadow metric code in its canonical SSM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSM-"):
        return clean
    return f"SSM-{clean.replace(' ', '-')}"


def scheduled_shadow_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54155.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54155.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_evaluation_audits_for_metric(items: list[EvaluationAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_scheduled_shadow_metrics_from_audit(items: list[EvaluationAudit]) -> list[ScheduledShadowMetric]:
    out: list[ScheduledShadowMetric] = []
    for item in items:
        derived = new_scheduled_shadow_metric(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_scheduled_shadow_metric(item: ScheduledShadowMetric) -> str:
    return fallback_evaluation_mapping_bucket(item.adjusted_value())
