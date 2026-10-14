"""Dimension scores: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.notice.lenient_view_adjustment import LenientViewAdjustment
from acme_data.domains.semantic.view.notice.view_notice import view_notice_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DimensionScoreStatus(StrEnum):
    """Where a dimension score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DimensionScore:
    """A dimension score as the dimension team keeps it."""

    code: str
    label: str
    threshold: float
    description: str
    capacity: int
    channel: str
    status: DimensionScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DimensionScoreStatus) -> bool:
        match self.status:
            case DimensionScoreStatus.PLANNED:
                return next_ == DimensionScoreStatus.SCHEDULED or next_ == DimensionScoreStatus.COMPLETED
            case DimensionScoreStatus.SCHEDULED:
                match next_:
                    case DimensionScoreStatus.IN_PROGRESS | DimensionScoreStatus.COMPLETED:
                        return True
                return False
            case DimensionScoreStatus.IN_PROGRESS:
                match next_:
                    case DimensionScoreStatus.COMPLETED:
                        return True
                return False
            case DimensionScoreStatus.COMPLETED:
                return next_ == DimensionScoreStatus.CANCELLED
        return False

    def move_to(self, next_: DimensionScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_load(self) -> float:
        return round(float(self.capacity) + self.threshold, 2)

    def copy(self) -> DimensionScore:
        return DimensionScore(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            description=self.description,
            capacity=self.capacity,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_dimension_score(code: str, label: str) -> DimensionScore:
    """Starts a dimension score in status planned."""
    return DimensionScore(
        code=code,
        label=label,
        threshold=0.0,
        description="",
        capacity=0,
        channel="",
        status=DimensionScoreStatus.PLANNED,
    )


class DimensionScoreStore(Protocol):
    """Keeps dimension scores by code."""

    def find(self, code: str) -> DimensionScore | None: ...

    def save(self, item: DimensionScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionScore]: ...


@dataclass
class MemoryDimensionScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionScore]
    order: list[str]

    def find(self, code: str) -> DimensionScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionScore) -> None:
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

    def list(self) -> list[DimensionScore]:
        out: list[DimensionScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_score_store() -> DimensionScoreStore:
    return MemoryDimensionScoreStore(items={}, order=[])


@dataclass
class CachedDimensionScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionScoreStore
    entries: dict[str, DimensionScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionScore]:
        return self.inner.list()


def new_cached_dimension_score_store(
    inner: MemoryDimensionScoreStore,
    ttl: int,
    clock: Clock,
) -> DimensionScoreStore:
    return CachedDimensionScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionScoreQuery:
    """Selects dimension scores. Empty fields match all."""

    channel: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionScore) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionScore]) -> list[DimensionScore]:
        matched: list[DimensionScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_scores(store: DimensionScoreStore, query: DimensionScoreQuery) -> list[DimensionScore]:
    return query.apply(store.list())


class DimensionScoreAdjuster(Protocol):
    """One step of the dimension score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionScore, value: float) -> float: ...


@dataclass
class MinimumDimensionScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DimensionScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDimensionScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DimensionScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingDimensionScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DimensionScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DimensionScoreEngine:
    """Runs the dimension score steps in order and keeps a trace of each."""

    steps: list[DimensionScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DimensionScore) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[DimensionScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_dimension_score_engine() -> DimensionScoreEngine:
    return DimensionScoreEngine(
        steps=[MinimumDimensionScoreAdjuster(minimum=14.6), TieredDimensionScoreAdjuster(bounds=[1663.0, 2800.0, 8878.0, 9682.0], rates=[1.18, 1.16, 0.8, 0.84]), RoundingDimensionScoreAdjuster(step=0.1)],
        trace=[],
        floor=1.9,
        ceiling=49364.7,
    )


@dataclass
class DimensionScoreView:
    """How screens and exports show a dimension score."""

    code: str
    label: str
    threshold_text: str
    description: str
    capacity: str
    channel: str
    status_label: str


def to_dimension_score_view(item: DimensionScore) -> DimensionScoreView:
    return DimensionScoreView(
        code=truncate(item.code, 120),
        label=item.label,
        threshold_text=format(item.threshold, ".2f"),
        description=truncate(item.description, 80),
        capacity=str(item.capacity),
        channel=truncate(item.channel, 40),
        status_label=f"{item.status}".upper(),
    )


def to_dimension_score_views(items: list[DimensionScore]) -> list[DimensionScoreView]:
    views: list[DimensionScoreView] = []
    for item in items:
        views.append(to_dimension_score_view(item))
    return views


def sum_dimension_score_view(view: DimensionScoreView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_capacity = int(view.capacity)
    return parsed_threshold + float(parsed_capacity)


@dataclass
class DimensionScoreReport:
    """Totals of dimension scores by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_dimension_score_report(title: str, items: list[DimensionScore], clock: Clock) -> DimensionScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return DimensionScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_dimension_score(score: float) -> str:
    """Names the band a dimension score score falls in."""
    if score < 21.5:
        return "critical"
    if score < 62.0:
        return "high"
    return "medium"


def dimension_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16996.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16996.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_lenient_view_adjustments_for_score(items: list[LenientViewAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_dimension_scores_from_adjustment(items: list[LenientViewAdjustment]) -> list[DimensionScore]:
    out: list[DimensionScore] = []
    for item in items:
        derived = new_dimension_score(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_dimension_score(item: DimensionScore) -> str:
    return view_notice_bucket(item.projected_load())
