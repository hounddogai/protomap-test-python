"""Experiment metrics: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExperimentMetricStatus(StrEnum):
    """Where a experiment metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExperimentMetric:
    """One experiment metric, with what the planners need to act on it."""

    code: str
    label: str
    quantity: int
    category: str
    reviewer: str
    accuracy: float
    maximum: float
    version: int
    status: ExperimentMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExperimentMetricStatus) -> bool:
        match self.status:
            case ExperimentMetricStatus.REQUESTED:
                match next_:
                    case ExperimentMetricStatus.GRANTED:
                        return True
                return False
            case ExperimentMetricStatus.GRANTED:
                match next_:
                    case ExperimentMetricStatus.REVOKED:
                        return True
                return False
            case ExperimentMetricStatus.REVOKED:
                return next_ == ExperimentMetricStatus.EXPIRED
        return False

    def move_to(self, next_: ExperimentMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_total(self) -> float:
        return round(self.maximum - float(self.quantity), 2)

    def copy(self) -> ExperimentMetric:
        return ExperimentMetric(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            category=self.category,
            reviewer=self.reviewer,
            accuracy=self.accuracy,
            maximum=self.maximum,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_experiment_metric(code: str, label: str) -> ExperimentMetric:
    """Starts a experiment metric in status requested."""
    return ExperimentMetric(
        code=code,
        label=label,
        quantity=0,
        category="",
        reviewer="",
        accuracy=0.0,
        maximum=0.0,
        version=0,
        status=ExperimentMetricStatus.REQUESTED,
    )


class ExperimentMetricStore(Protocol):
    """Keeps experiment metrics by code."""

    def find(self, code: str) -> ExperimentMetric | None: ...

    def save(self, item: ExperimentMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentMetric]: ...


@dataclass
class MemoryExperimentMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentMetric]
    order: list[str]

    def find(self, code: str) -> ExperimentMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentMetric) -> None:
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

    def list(self) -> list[ExperimentMetric]:
        out: list[ExperimentMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_metric_store() -> ExperimentMetricStore:
    return MemoryExperimentMetricStore(items={}, order=[])


@dataclass
class CachedExperimentMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentMetricStore
    entries: dict[str, ExperimentMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentMetric]:
        return self.inner.list()


def new_cached_experiment_metric_store(
    inner: MemoryExperimentMetricStore,
    ttl: int,
    clock: Clock,
) -> ExperimentMetricStore:
    return CachedExperimentMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentMetricQuery:
    """Selects experiment metrics. Empty fields match all."""

    category: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentMetric) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentMetric]) -> list[ExperimentMetric]:
        matched: list[ExperimentMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_metrics(store: ExperimentMetricStore, query: ExperimentMetricQuery) -> list[ExperimentMetric]:
    return query.apply(store.list())


class ExperimentMetricAdjuster(Protocol):
    """One step of the experiment metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentMetric, value: float) -> float: ...


@dataclass
class CategoryExperimentMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ExperimentMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumExperimentMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExperimentMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapExperimentMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredExperimentMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentExperimentMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExperimentMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingExperimentMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExperimentMetricEngine:
    """Runs the experiment metric steps in order and keeps a trace of each."""

    steps: list[ExperimentMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExperimentMetric) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[ExperimentMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_experiment_metric_engine() -> ExperimentMetricEngine:
    return ExperimentMetricEngine(
        steps=[CategoryExperimentMetricAdjuster(factors={"south": 0.75, "north": 1.14}), MinimumExperimentMetricAdjuster(minimum=19.0), CapExperimentMetricAdjuster(cap=2470.0), TieredExperimentMetricAdjuster(bounds=[135.0, 5640.0], rates=[0.96, 0.9]), PercentExperimentMetricAdjuster(percent=-9.7), RoundingExperimentMetricAdjuster(step=1.0)],
        trace=[],
        floor=4.0,
        ceiling=23199.5,
    )


@dataclass
class ExperimentMetricReport:
    """Totals of experiment metrics by category."""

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


def build_experiment_metric_report(
    title: str,
    items: list[ExperimentMetric],
    clock: Clock,
) -> ExperimentMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return ExperimentMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_experiment_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def experiment_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43115.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43115.0:
            break
        spent += amount
        accepted += 1
    return accepted


def experiment_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def normalize_experiment_metric_code(code: str) -> str:
    """Puts a experiment metric code in its canonical EM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EM-"):
        return clean
    return f"EM-{clean.replace(' ', '-')}"
