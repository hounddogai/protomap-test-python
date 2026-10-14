"""Experiment segments: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.bundle.global_analysis_manifest import (
    normalize_global_analysis_manifest_code,
)
from acme_data.domains.experimentation.analysis.bundle.tiered_analysis_ledger import TieredAnalysisLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExperimentSegmentStatus(StrEnum):
    """Where a experiment segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExperimentSegment:
    """A experiment segment as the experiment team keeps it."""

    code: str
    title: str
    batch_size: int
    cost: float
    feature_name: str
    archived: bool
    segment: str
    threshold: float
    summary: str
    attributes: dict[str, str]
    status: ExperimentSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentSegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExperimentSegmentStatus) -> bool:
        match self.status:
            case ExperimentSegmentStatus.NEW:
                return next_ == ExperimentSegmentStatus.QUEUED or next_ == ExperimentSegmentStatus.FAILED
            case ExperimentSegmentStatus.QUEUED:
                return next_ == ExperimentSegmentStatus.RUNNING
            case ExperimentSegmentStatus.RUNNING:
                match next_:
                    case ExperimentSegmentStatus.DONE:
                        return True
                return False
            case ExperimentSegmentStatus.DONE:
                return next_ == ExperimentSegmentStatus.FAILED
        return False

    def move_to(self, next_: ExperimentSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(self.threshold + self.cost, 2)

    def copy(self) -> ExperimentSegment:
        return ExperimentSegment(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            cost=self.cost,
            feature_name=self.feature_name,
            archived=self.archived,
            segment=self.segment,
            threshold=self.threshold,
            summary=self.summary,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_experiment_segment(code: str, title: str) -> ExperimentSegment:
    """Starts a experiment segment in status new."""
    return ExperimentSegment(
        code=code,
        title=title,
        batch_size=0,
        cost=0.0,
        feature_name="",
        archived=False,
        segment="",
        threshold=0.0,
        summary="",
        attributes={},
        status=ExperimentSegmentStatus.NEW,
    )


class ExperimentSegmentStore(Protocol):
    """Keeps experiment segments by code."""

    def find(self, code: str) -> ExperimentSegment | None: ...

    def save(self, item: ExperimentSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentSegment]: ...


@dataclass
class MemoryExperimentSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentSegment]
    order: list[str]

    def find(self, code: str) -> ExperimentSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentSegment) -> None:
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

    def list(self) -> list[ExperimentSegment]:
        out: list[ExperimentSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_segment_store() -> ExperimentSegmentStore:
    return MemoryExperimentSegmentStore(items={}, order=[])


@dataclass
class CachedExperimentSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentSegmentStore
    entries: dict[str, ExperimentSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentSegment]:
        return self.inner.list()


def new_cached_experiment_segment_store(
    inner: MemoryExperimentSegmentStore,
    ttl: int,
    clock: Clock,
) -> ExperimentSegmentStore:
    return CachedExperimentSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentSegmentQuery:
    """Selects experiment segments. Empty fields match all."""

    segment: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentSegment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentSegment]) -> list[ExperimentSegment]:
        matched: list[ExperimentSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_segments(
    store: ExperimentSegmentStore,
    query: ExperimentSegmentQuery,
) -> list[ExperimentSegment]:
    return query.apply(store.list())


class ExperimentSegmentAdjuster(Protocol):
    """One step of the experiment segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentSegment, value: float) -> float: ...


@dataclass
class TieredExperimentSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapExperimentSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumExperimentSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExperimentSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExperimentSegmentEngine:
    """Runs the experiment segment steps in order and keeps a trace of each."""

    steps: list[ExperimentSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExperimentSegment) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[ExperimentSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_experiment_segment_engine() -> ExperimentSegmentEngine:
    return ExperimentSegmentEngine(
        steps=[TieredExperimentSegmentAdjuster(bounds=[2503.0, 7754.0], rates=[1.05, 1.19]), CapExperimentSegmentAdjuster(cap=33871.0), MinimumExperimentSegmentAdjuster(minimum=12.1)],
        trace=[],
        floor=0.6,
        ceiling=31570.0,
    )


@dataclass
class ExperimentSegmentView:
    """How screens and exports show a experiment segment."""

    code: str
    title: str
    batch_size: str
    cost: str
    feature_name_text: str
    archived_text: str
    segment: str
    threshold: str
    summary_text: str
    status_label: str


def to_experiment_segment_view(item: ExperimentSegment) -> ExperimentSegmentView:
    return ExperimentSegmentView(
        code=item.code,
        title=truncate(item.title, 120),
        batch_size=str(item.batch_size),
        cost=format(item.cost, ".2f"),
        feature_name_text=item.feature_name,
        archived_text=f"{item.archived}",
        segment=item.segment,
        threshold=format(item.threshold, ".2f"),
        summary_text=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_experiment_segment_views(items: list[ExperimentSegment]) -> list[ExperimentSegmentView]:
    views: list[ExperimentSegmentView] = []
    for item in items:
        views.append(to_experiment_segment_view(item))
    return views


def sum_experiment_segment_view(view: ExperimentSegmentView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_cost = float(view.cost)
    parsed_threshold = float(view.threshold)
    return float(parsed_batch_size) + parsed_cost + parsed_threshold


@dataclass
class ExperimentSegmentReport:
    """Totals of experiment segments by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_experiment_segment_report(
    title: str,
    items: list[ExperimentSegment],
    clock: Clock,
) -> ExperimentSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return ExperimentSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def experiment_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36185.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36185.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_experiment_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_tiered_analysis_ledgers_for_segment(items: list[TieredAnalysisLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_experiment_segments_from_ledger(items: list[TieredAnalysisLedger]) -> list[ExperimentSegment]:
    out: list[ExperimentSegment] = []
    for item in items:
        derived = new_experiment_segment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_experiment_segment(item: ExperimentSegment) -> str:
    return normalize_global_analysis_manifest_code(item.code)
