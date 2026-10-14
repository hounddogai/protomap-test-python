"""Rolling parameter metrics: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.budget.global_parameter_budget import GlobalParameterBudget
from acme_data.domains.notebooks.parameter.budget.scheduled_parameter_bundle import (
    scheduled_parameter_bundle_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingParameterMetricStatus(StrEnum):
    """Where a rolling parameter metric is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingParameterMetric:
    """A rolling parameter metric as the parameter team keeps it."""

    code: str
    label: str
    expires_at: int
    attempts: int
    score: float
    bytes_scanned: int
    description: str
    starts_at: int
    sequence: int
    name: str
    currency: str
    status: RollingParameterMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingParameterMetricStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingParameterMetricStatus) -> bool:
        match self.status:
            case RollingParameterMetricStatus.CREATED:
                return next_ == RollingParameterMetricStatus.PUBLISHED
            case RollingParameterMetricStatus.VALIDATED:
                match next_:
                    case RollingParameterMetricStatus.RETIRED:
                        return True
                return False
            case RollingParameterMetricStatus.PUBLISHED:
                return next_ == RollingParameterMetricStatus.RETIRED
        return False

    def move_to(self, next_: RollingParameterMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling parameter metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_value(self) -> float:
        return round(float(self.sequence) * float(self.starts_at), 2)

    def copy(self) -> RollingParameterMetric:
        return RollingParameterMetric(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            attempts=self.attempts,
            score=self.score,
            bytes_scanned=self.bytes_scanned,
            description=self.description,
            starts_at=self.starts_at,
            sequence=self.sequence,
            name=self.name,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_parameter_metric(code: str, label: str) -> RollingParameterMetric:
    """Starts a rolling parameter metric in status created."""
    return RollingParameterMetric(
        code=code,
        label=label,
        expires_at=0,
        attempts=0,
        score=0.0,
        bytes_scanned=0,
        description="",
        starts_at=0,
        sequence=0,
        name="",
        currency="",
        status=RollingParameterMetricStatus.CREATED,
    )


class RollingParameterMetricStore(Protocol):
    """Keeps rolling parameter metrics by code."""

    def find(self, code: str) -> RollingParameterMetric | None: ...

    def save(self, item: RollingParameterMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingParameterMetric]: ...


@dataclass
class MemoryRollingParameterMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingParameterMetric]
    order: list[str]

    def find(self, code: str) -> RollingParameterMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingParameterMetric) -> None:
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

    def list(self) -> list[RollingParameterMetric]:
        out: list[RollingParameterMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_parameter_metric_store() -> RollingParameterMetricStore:
    return MemoryRollingParameterMetricStore(items={}, order=[])


@dataclass
class CachedRollingParameterMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingParameterMetricStore
    entries: dict[str, RollingParameterMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingParameterMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingParameterMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingParameterMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingParameterMetric]:
        return self.inner.list()


def new_cached_rolling_parameter_metric_store(
    inner: MemoryRollingParameterMetricStore,
    ttl: int,
    clock: Clock,
) -> RollingParameterMetricStore:
    return CachedRollingParameterMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingParameterMetricQuery:
    """Selects rolling parameter metrics. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingParameterMetric) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingParameterMetric]) -> list[RollingParameterMetric]:
        matched: list[RollingParameterMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_parameter_metrics(
    store: RollingParameterMetricStore,
    query: RollingParameterMetricQuery,
) -> list[RollingParameterMetric]:
    return query.apply(store.list())


class RollingParameterMetricAdjuster(Protocol):
    """One step of the rolling parameter metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingParameterMetric, value: float) -> float: ...


@dataclass
class TieredRollingParameterMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingParameterMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRollingParameterMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingParameterMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingParameterMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingParameterMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingParameterMetricEngine:
    """Runs the rolling parameter metric steps in order and keeps a trace of each."""

    steps: list[RollingParameterMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingParameterMetric) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingParameterMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_parameter_metric_engine() -> RollingParameterMetricEngine:
    return RollingParameterMetricEngine(
        steps=[TieredRollingParameterMetricAdjuster(bounds=[4237.0, 4687.0, 9018.0], rates=[0.83, 0.86, 0.85]), PercentRollingParameterMetricAdjuster(percent=-21.5), CapRollingParameterMetricAdjuster(cap=17497.0)],
        trace=[],
        floor=3.7,
        ceiling=43169.6,
    )


@dataclass
class RollingParameterMetricView:
    """How screens and exports show a rolling parameter metric."""

    code: str
    label_text: str
    expires_at: str
    attempts: str
    score: str
    bytes_scanned_text: str
    description: str
    starts_at: str
    sequence_text: str
    name: str
    currency: str
    status_label: str


def to_rolling_parameter_metric_view(item: RollingParameterMetric) -> RollingParameterMetricView:
    return RollingParameterMetricView(
        code=truncate(item.code, 40),
        label_text=item.label,
        expires_at=str(item.expires_at),
        attempts=str(item.attempts),
        score=format(item.score, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        description=item.description,
        starts_at=str(item.starts_at),
        sequence_text=str(item.sequence),
        name=item.name,
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_parameter_metric_views(items: list[RollingParameterMetric]) -> list[RollingParameterMetricView]:
    views: list[RollingParameterMetricView] = []
    for item in items:
        views.append(to_rolling_parameter_metric_view(item))
    return views


def sum_rolling_parameter_metric_view(view: RollingParameterMetricView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_attempts = int(view.attempts)
    parsed_score = float(view.score)
    return float(parsed_expires_at) + float(parsed_attempts) + parsed_score


@dataclass
class RollingParameterMetricReport:
    """Totals of rolling parameter metrics by label."""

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


def build_rolling_parameter_metric_report(
    title: str,
    items: list[RollingParameterMetric],
    clock: Clock,
) -> RollingParameterMetricReport:
    groups: dict[str, list[RollingParameterMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingParameterMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return RollingParameterMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_rolling_parameter_metric_code(code: str) -> str:
    """Puts a rolling parameter metric code in its canonical RPM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RPM-"):
        return clean
    return f"RPM-{clean.replace(' ', '-')}"


def rolling_parameter_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_rolling_parameter_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-parameter-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_parameter_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.42
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_global_parameter_budgets_for_metric(items: list[GlobalParameterBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_rolling_parameter_metrics_from_budget(
    items: list[GlobalParameterBudget],
) -> list[RollingParameterMetric]:
    out: list[RollingParameterMetric] = []
    for item in items:
        derived = new_rolling_parameter_metric(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_rolling_parameter_metric(item: RollingParameterMetric) -> float:
    return scheduled_parameter_bundle_weight(6, True)
