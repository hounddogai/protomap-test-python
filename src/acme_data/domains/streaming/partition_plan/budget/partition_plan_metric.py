"""Partition plan metrics: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.ledger.topic_plan import TopicPlan
from acme_data.domains.streaming.topic.ledger.topic_record import classify_topic_record
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PartitionPlanMetricStatus(StrEnum):
    """Where a partition plan metric is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PartitionPlanMetric:
    """A partition plan metric. Its code is unique within a tenant."""

    code: str
    title: str
    drift: float
    label: str
    sequence: int
    attributes: dict[str, str]
    sample_rate: float
    status: PartitionPlanMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanMetricStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanMetricStatus) -> bool:
        match self.status:
            case PartitionPlanMetricStatus.PLANNED:
                match next_:
                    case PartitionPlanMetricStatus.SCHEDULED | PartitionPlanMetricStatus.CANCELLED:
                        return True
                return False
            case PartitionPlanMetricStatus.SCHEDULED:
                return next_ == PartitionPlanMetricStatus.COMPLETED or next_ == PartitionPlanMetricStatus.CANCELLED
            case PartitionPlanMetricStatus.IN_PROGRESS:
                return next_ == PartitionPlanMetricStatus.CANCELLED
            case PartitionPlanMetricStatus.COMPLETED:
                match next_:
                    case PartitionPlanMetricStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_value(self) -> float:
        return round(float(self.sequence) + self.drift, 2)

    def copy(self) -> PartitionPlanMetric:
        return PartitionPlanMetric(
            code=self.code,
            title=self.title,
            drift=self.drift,
            label=self.label,
            sequence=self.sequence,
            attributes=self.attributes,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_partition_plan_metric(code: str, title: str) -> PartitionPlanMetric:
    """Starts a partition plan metric in status planned."""
    return PartitionPlanMetric(
        code=code,
        title=title,
        drift=0.0,
        label="",
        sequence=0,
        attributes={},
        sample_rate=0.0,
        status=PartitionPlanMetricStatus.PLANNED,
    )


class PartitionPlanMetricStore(Protocol):
    """Keeps partition plan metrics by code."""

    def find(self, code: str) -> PartitionPlanMetric | None: ...

    def save(self, item: PartitionPlanMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanMetric]: ...


@dataclass
class MemoryPartitionPlanMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanMetric]
    order: list[str]

    def find(self, code: str) -> PartitionPlanMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanMetric) -> None:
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

    def list(self) -> list[PartitionPlanMetric]:
        out: list[PartitionPlanMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_metric_store() -> PartitionPlanMetricStore:
    return MemoryPartitionPlanMetricStore(items={}, order=[])


@dataclass
class CachedPartitionPlanMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanMetricStore
    entries: dict[str, PartitionPlanMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanMetric]:
        return self.inner.list()


def new_cached_partition_plan_metric_store(
    inner: MemoryPartitionPlanMetricStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanMetricStore:
    return CachedPartitionPlanMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanMetricQuery:
    """Selects partition plan metrics. Empty fields match all."""

    title: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanMetric]) -> list[PartitionPlanMetric]:
        matched: list[PartitionPlanMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_metrics(
    store: PartitionPlanMetricStore,
    query: PartitionPlanMetricQuery,
) -> list[PartitionPlanMetric]:
    return query.apply(store.list())


class PartitionPlanMetricModifier(Protocol):
    """One step of the partition plan metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanMetric, value: float) -> float: ...


@dataclass
class CapPartitionPlanMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPartitionPlanMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitlePartitionPlanMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PartitionPlanMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPartitionPlanMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPartitionPlanMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPartitionPlanMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PartitionPlanMetricEngine:
    """Runs the partition plan metric steps in order and keeps a trace of each."""

    steps: list[PartitionPlanMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PartitionPlanMetric) -> float:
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

    def evaluate_all(self, items: list[PartitionPlanMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_partition_plan_metric_engine(flags: Registry) -> PartitionPlanMetricEngine:
    return PartitionPlanMetricEngine(
        steps=[CapPartitionPlanMetricAdjuster(cap=29973.0), PercentPartitionPlanMetricAdjuster(percent=-2.2), TitlePartitionPlanMetricAdjuster(factors={"west": 1.16}), RoundingPartitionPlanMetricAdjuster(step=0.05), FlaggedPartitionPlanMetricAdjuster(flags=flags, flag="partition-plan-metric-strict", percent=-3.2), MinimumPartitionPlanMetricAdjuster(minimum=46.3)],
        trace=[],
        floor=2.5,
        ceiling=32789.5,
    )


@dataclass
class PartitionPlanMetricReport:
    """Totals of partition plan metrics by title."""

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


def build_partition_plan_metric_report(
    title: str,
    items: list[PartitionPlanMetric],
    clock: Clock,
) -> PartitionPlanMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return PartitionPlanMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def partition_plan_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_partition_plan_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def partition_plan_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61942.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61942.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_topic_plans_for_metric(items: list[TopicPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_partition_plan_metrics_from_plan(items: list[TopicPlan]) -> list[PartitionPlanMetric]:
    out: list[PartitionPlanMetric] = []
    for item in items:
        derived = new_partition_plan_metric(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def score_partition_plan_metric(item: PartitionPlanMetric) -> str:
    return classify_topic_record(item.effective_value())
