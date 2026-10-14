"""Adaptive analysis batches: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveAnalysisBatchStatus(StrEnum):
    """Where a adaptive analysis batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveAnalysisBatch:
    """A adaptive analysis batch. Its code is unique within a tenant."""

    code: str
    title: str
    pinned: bool
    ratio: float
    country: str
    status: AdaptiveAnalysisBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveAnalysisBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveAnalysisBatchStatus) -> bool:
        match self.status:
            case AdaptiveAnalysisBatchStatus.IDLE:
                match next_:
                    case AdaptiveAnalysisBatchStatus.WARMING:
                        return True
                return False
            case AdaptiveAnalysisBatchStatus.WARMING:
                match next_:
                    case AdaptiveAnalysisBatchStatus.READY:
                        return True
                return False
            case AdaptiveAnalysisBatchStatus.READY:
                return next_ == AdaptiveAnalysisBatchStatus.DRAINING
            case AdaptiveAnalysisBatchStatus.DRAINING:
                match next_:
                    case AdaptiveAnalysisBatchStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveAnalysisBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive analysis batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive analysis batch'} {self.code}"

    def measured_value(self) -> float:
        return self.ratio

    def copy(self) -> AdaptiveAnalysisBatch:
        return AdaptiveAnalysisBatch(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            ratio=self.ratio,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_analysis_batch(code: str, title: str) -> AdaptiveAnalysisBatch:
    """Starts a adaptive analysis batch in status idle."""
    return AdaptiveAnalysisBatch(
        code=code,
        title=title,
        pinned=False,
        ratio=0.0,
        country="",
        status=AdaptiveAnalysisBatchStatus.IDLE,
    )


class AdaptiveAnalysisBatchStore(Protocol):
    """Keeps adaptive analysis batches by code."""

    def find(self, code: str) -> AdaptiveAnalysisBatch | None: ...

    def save(self, item: AdaptiveAnalysisBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveAnalysisBatch]: ...


@dataclass
class MemoryAdaptiveAnalysisBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveAnalysisBatch]
    order: list[str]

    def find(self, code: str) -> AdaptiveAnalysisBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveAnalysisBatch) -> None:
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

    def list(self) -> list[AdaptiveAnalysisBatch]:
        out: list[AdaptiveAnalysisBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_analysis_batch_store() -> AdaptiveAnalysisBatchStore:
    return MemoryAdaptiveAnalysisBatchStore(items={}, order=[])


@dataclass
class CachedAdaptiveAnalysisBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveAnalysisBatchStore
    entries: dict[str, AdaptiveAnalysisBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveAnalysisBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveAnalysisBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveAnalysisBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveAnalysisBatch]:
        return self.inner.list()


def new_cached_adaptive_analysis_batch_store(
    inner: MemoryAdaptiveAnalysisBatchStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveAnalysisBatchStore:
    return CachedAdaptiveAnalysisBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveAnalysisBatchQuery:
    """Selects adaptive analysis batches. Empty fields match all."""

    country: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveAnalysisBatch) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveAnalysisBatch]) -> list[AdaptiveAnalysisBatch]:
        matched: list[AdaptiveAnalysisBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_analysis_batches(
    store: AdaptiveAnalysisBatchStore,
    query: AdaptiveAnalysisBatchQuery,
) -> list[AdaptiveAnalysisBatch]:
    return query.apply(store.list())


class AdaptiveAnalysisBatchFactor(Protocol):
    """One step of the adaptive analysis batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveAnalysisBatch, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveAnalysisBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveAnalysisBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveAnalysisBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveAnalysisBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumAdaptiveAnalysisBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveAnalysisBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveAnalysisBatchEngine:
    """Runs the adaptive analysis batch steps in order and keeps a trace of each."""

    steps: list[AdaptiveAnalysisBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveAnalysisBatch) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[AdaptiveAnalysisBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_analysis_batch_engine(flags: Registry) -> AdaptiveAnalysisBatchEngine:
    return AdaptiveAnalysisBatchEngine(
        steps=[FlaggedAdaptiveAnalysisBatchAdjuster(flags=flags, flag="adaptive-analysis-batch-lenient", percent=-5.1), RoundingAdaptiveAnalysisBatchAdjuster(step=0.05), MinimumAdaptiveAnalysisBatchAdjuster(minimum=25.2)],
        trace=[],
        floor=1.6,
        ceiling=28105.3,
    )


@dataclass
class AdaptiveAnalysisBatchView:
    """How screens and exports show a adaptive analysis batch."""

    code: str
    title: str
    pinned: str
    ratio: str
    country_text: str
    status_label: str


def to_adaptive_analysis_batch_view(item: AdaptiveAnalysisBatch) -> AdaptiveAnalysisBatchView:
    return AdaptiveAnalysisBatchView(
        code=item.code,
        title=item.title,
        pinned=f"{item.pinned}",
        ratio=format(item.ratio, ".2f"),
        country_text=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_analysis_batch_views(items: list[AdaptiveAnalysisBatch]) -> list[AdaptiveAnalysisBatchView]:
    views: list[AdaptiveAnalysisBatchView] = []
    for item in items:
        views.append(to_adaptive_analysis_batch_view(item))
    return views


def sum_adaptive_analysis_batch_view(view: AdaptiveAnalysisBatchView) -> float:
    parsed_ratio = float(view.ratio)
    return parsed_ratio


@dataclass
class AdaptiveAnalysisBatchReport:
    """Totals of adaptive analysis batches by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_adaptive_analysis_batch_report(
    title: str,
    items: list[AdaptiveAnalysisBatch],
    clock: Clock,
) -> AdaptiveAnalysisBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveAnalysisBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_adaptive_analysis_batch(score: float) -> str:
    """Names the band a adaptive analysis batch score falls in."""
    if score < 45.4:
        return "high"
    if score < 60.6:
        return "watch"
    if score < 78.3:
        return "ok"
    return "minimal"


def probe_adaptive_analysis_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-analysis-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
