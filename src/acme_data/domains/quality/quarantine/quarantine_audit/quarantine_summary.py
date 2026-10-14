"""Quarantine summaries: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QuarantineSummaryStatus(StrEnum):
    """Where a quarantine summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QuarantineSummary:
    """A quarantine summary. Its code is unique within a tenant."""

    code: str
    title: str
    currency: str
    freshness_hours: int
    tags: list[str]
    floor_value: float
    attributes: dict[str, str]
    external_ref: str
    capacity: int
    batch_size: int
    status: QuarantineSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QuarantineSummaryStatus) -> bool:
        match self.status:
            case QuarantineSummaryStatus.PLANNED:
                return next_ == QuarantineSummaryStatus.SCHEDULED
            case QuarantineSummaryStatus.SCHEDULED:
                match next_:
                    case QuarantineSummaryStatus.IN_PROGRESS | QuarantineSummaryStatus.COMPLETED:
                        return True
                return False
            case QuarantineSummaryStatus.IN_PROGRESS:
                match next_:
                    case QuarantineSummaryStatus.COMPLETED | QuarantineSummaryStatus.CANCELLED:
                        return True
                return False
            case QuarantineSummaryStatus.COMPLETED:
                match next_:
                    case QuarantineSummaryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'quarantine summary'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(float(self.capacity) * self.floor_value, 2)

    def copy(self) -> QuarantineSummary:
        return QuarantineSummary(
            code=self.code,
            title=self.title,
            currency=self.currency,
            freshness_hours=self.freshness_hours,
            tags=self.tags,
            floor_value=self.floor_value,
            attributes=self.attributes,
            external_ref=self.external_ref,
            capacity=self.capacity,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_quarantine_summary(code: str, title: str) -> QuarantineSummary:
    """Starts a quarantine summary in status planned."""
    return QuarantineSummary(
        code=code,
        title=title,
        currency="",
        freshness_hours=0,
        tags=[],
        floor_value=0.0,
        attributes={},
        external_ref="",
        capacity=0,
        batch_size=0,
        status=QuarantineSummaryStatus.PLANNED,
    )


class QuarantineSummaryStore(Protocol):
    """Keeps quarantine summaries by code."""

    def find(self, code: str) -> QuarantineSummary | None: ...

    def save(self, item: QuarantineSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineSummary]: ...


@dataclass
class MemoryQuarantineSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineSummary]
    order: list[str]

    def find(self, code: str) -> QuarantineSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineSummary) -> None:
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

    def list(self) -> list[QuarantineSummary]:
        out: list[QuarantineSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_summary_store() -> QuarantineSummaryStore:
    return MemoryQuarantineSummaryStore(items={}, order=[])


@dataclass
class CachedQuarantineSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineSummaryStore
    entries: dict[str, QuarantineSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineSummary]:
        return self.inner.list()


def new_cached_quarantine_summary_store(
    inner: MemoryQuarantineSummaryStore,
    ttl: int,
    clock: Clock,
) -> QuarantineSummaryStore:
    return CachedQuarantineSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineSummaryQuery:
    """Selects quarantine summaries. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineSummary) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineSummary]) -> list[QuarantineSummary]:
        matched: list[QuarantineSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_summaries(
    store: QuarantineSummaryStore,
    query: QuarantineSummaryQuery,
) -> list[QuarantineSummary]:
    return query.apply(store.list())


class QuarantineSummaryStep(Protocol):
    """One step of the quarantine summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineSummary, value: float) -> float: ...


@dataclass
class PercentQuarantineSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QuarantineSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedQuarantineSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QuarantineSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QuarantineSummaryCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: QuarantineSummary, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class MinimumQuarantineSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QuarantineSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapQuarantineSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleQuarantineSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: QuarantineSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class QuarantineSummaryEngine:
    """Runs the quarantine summary steps in order and keeps a trace of each."""

    steps: list[QuarantineSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QuarantineSummary) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QuarantineSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_quarantine_summary_engine(flags: Registry) -> QuarantineSummaryEngine:
    return QuarantineSummaryEngine(
        steps=[PercentQuarantineSummaryAdjuster(percent=5.3), FlaggedQuarantineSummaryAdjuster(flags=flags, flag="quarantine-summary-legacy", percent=5.4), QuarantineSummaryCapacityOffsetAdjuster(weight=0.31), MinimumQuarantineSummaryAdjuster(minimum=6.4), CapQuarantineSummaryAdjuster(cap=27118.0), TitleQuarantineSummaryAdjuster(factors={"west": 0.83})],
        trace=[],
        floor=4.3,
        ceiling=32553.6,
    )


@dataclass
class QuarantineSummaryView:
    """How screens and exports show a quarantine summary."""

    code: str
    title: str
    currency: str
    freshness_hours: str
    floor_value: str
    external_ref_text: str
    capacity_text: str
    batch_size: str
    status_label: str


def to_quarantine_summary_view(item: QuarantineSummary) -> QuarantineSummaryView:
    return QuarantineSummaryView(
        code=item.code,
        title=item.title,
        currency=item.currency,
        freshness_hours=str(item.freshness_hours),
        floor_value=format(item.floor_value, ".2f"),
        external_ref_text=truncate(item.external_ref, 64),
        capacity_text=str(item.capacity),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_summary_views(items: list[QuarantineSummary]) -> list[QuarantineSummaryView]:
    views: list[QuarantineSummaryView] = []
    for item in items:
        views.append(to_quarantine_summary_view(item))
    return views


def sum_quarantine_summary_view(view: QuarantineSummaryView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_floor_value = float(view.floor_value)
    parsed_capacity = int(view.capacity_text)
    return float(parsed_freshness_hours) + parsed_floor_value + float(parsed_capacity)


@dataclass
class QuarantineSummaryReport:
    """Totals of quarantine summaries by title."""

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


def build_quarantine_summary_report(
    title: str,
    items: list[QuarantineSummary],
    clock: Clock,
) -> QuarantineSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return QuarantineSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def quarantine_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21522.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21522.0:
            break
        spent += amount
        accepted += 1
    return accepted


def quarantine_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
