"""Weighted expectation assignments: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedExpectationAssignmentStatus(StrEnum):
    """Where a weighted expectation assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedExpectationAssignment:
    """A weighted expectation assignment as the expectation team keeps it."""

    code: str
    name: str
    phone: str
    minimum: float
    approved: bool
    watermark: int
    cost: float
    contact_email: str
    source: str
    limit: int
    reviewer: str
    status: WeightedExpectationAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExpectationAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedExpectationAssignmentStatus) -> bool:
        match self.status:
            case WeightedExpectationAssignmentStatus.PROPOSED:
                match next_:
                    case WeightedExpectationAssignmentStatus.APPROVED:
                        return True
                return False
            case WeightedExpectationAssignmentStatus.APPROVED:
                match next_:
                    case WeightedExpectationAssignmentStatus.WITHDRAWN:
                        return True
                return False
            case WeightedExpectationAssignmentStatus.REJECTED:
                return next_ == WeightedExpectationAssignmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: WeightedExpectationAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted expectation assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted expectation assignment'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.watermark) * float(self.limit), 2)

    def copy(self) -> WeightedExpectationAssignment:
        return WeightedExpectationAssignment(
            code=self.code,
            name=self.name,
            phone=self.phone,
            minimum=self.minimum,
            approved=self.approved,
            watermark=self.watermark,
            cost=self.cost,
            contact_email=self.contact_email,
            source=self.source,
            limit=self.limit,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_expectation_assignment(code: str, name: str) -> WeightedExpectationAssignment:
    """Starts a weighted expectation assignment in status proposed."""
    return WeightedExpectationAssignment(
        code=code,
        name=name,
        phone="",
        minimum=0.0,
        approved=False,
        watermark=0,
        cost=0.0,
        contact_email="",
        source="",
        limit=0,
        reviewer="",
        status=WeightedExpectationAssignmentStatus.PROPOSED,
    )


class WeightedExpectationAssignmentStore(Protocol):
    """Keeps weighted expectation assignments by code."""

    def find(self, code: str) -> WeightedExpectationAssignment | None: ...

    def save(self, item: WeightedExpectationAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedExpectationAssignment]: ...


@dataclass
class MemoryWeightedExpectationAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedExpectationAssignment]
    order: list[str]

    def find(self, code: str) -> WeightedExpectationAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedExpectationAssignment) -> None:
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

    def list(self) -> list[WeightedExpectationAssignment]:
        out: list[WeightedExpectationAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_expectation_assignment_store() -> WeightedExpectationAssignmentStore:
    return MemoryWeightedExpectationAssignmentStore(items={}, order=[])


@dataclass
class CachedWeightedExpectationAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedExpectationAssignmentStore
    entries: dict[str, WeightedExpectationAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedExpectationAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedExpectationAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedExpectationAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedExpectationAssignment]:
        return self.inner.list()


def new_cached_weighted_expectation_assignment_store(
    inner: MemoryWeightedExpectationAssignmentStore,
    ttl: int,
    clock: Clock,
) -> WeightedExpectationAssignmentStore:
    return CachedWeightedExpectationAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedExpectationAssignmentQuery:
    """Selects weighted expectation assignments. Empty fields match all."""

    source: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedExpectationAssignment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedExpectationAssignment]) -> list[WeightedExpectationAssignment]:
        matched: list[WeightedExpectationAssignment] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_expectation_assignments(
    store: WeightedExpectationAssignmentStore,
    query: WeightedExpectationAssignmentQuery,
) -> list[WeightedExpectationAssignment]:
    return query.apply(store.list())


class WeightedExpectationAssignmentModifier(Protocol):
    """One step of the weighted expectation assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedExpectationAssignment, value: float) -> float: ...


@dataclass
class FlaggedWeightedExpectationAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedExpectationAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWeightedExpectationAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedExpectationAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentWeightedExpectationAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedExpectationAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedExpectationAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedExpectationAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedExpectationAssignmentLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: WeightedExpectationAssignment, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class WeightedExpectationAssignmentEngine:
    """Runs the weighted expectation assignment steps in order and keeps a trace of each."""

    steps: list[WeightedExpectationAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedExpectationAssignment) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedExpectationAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_expectation_assignment_engine(flags: Registry) -> WeightedExpectationAssignmentEngine:
    return WeightedExpectationAssignmentEngine(
        steps=[FlaggedWeightedExpectationAssignmentAdjuster(flags=flags, flag="weighted-expectation-assignment-seasonal", percent=6.1), TieredWeightedExpectationAssignmentAdjuster(bounds=[2274.0, 8110.0], rates=[1.13, 1.17]), PercentWeightedExpectationAssignmentAdjuster(percent=22.1), MinimumWeightedExpectationAssignmentAdjuster(minimum=18.7), WeightedExpectationAssignmentLimitOffsetAdjuster(weight=0.7)],
        trace=[],
        floor=1.3,
        ceiling=25955.5,
    )


@dataclass
class WeightedExpectationAssignmentView:
    """How screens and exports show a weighted expectation assignment."""

    code: str
    name: str
    phone: str
    minimum: str
    approved: str
    watermark_text: str
    cost: str
    contact_email: str
    source: str
    limit: str
    reviewer_text: str
    status_label: str


def to_weighted_expectation_assignment_view(
    item: WeightedExpectationAssignment,
) -> WeightedExpectationAssignmentView:
    return WeightedExpectationAssignmentView(
        code=item.code,
        name=item.name,
        phone=truncate(item.phone, 120),
        minimum=format(item.minimum, ".2f"),
        approved=f"{item.approved}",
        watermark_text=str(item.watermark),
        cost=format(item.cost, ".2f"),
        contact_email=item.contact_email,
        source=item.source,
        limit=str(item.limit),
        reviewer_text=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_expectation_assignment_views(
    items: list[WeightedExpectationAssignment],
) -> list[WeightedExpectationAssignmentView]:
    views: list[WeightedExpectationAssignmentView] = []
    for item in items:
        views.append(to_weighted_expectation_assignment_view(item))
    return views


def sum_weighted_expectation_assignment_view(view: WeightedExpectationAssignmentView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_watermark = int(view.watermark_text)
    parsed_cost = float(view.cost)
    return parsed_minimum + float(parsed_watermark) + parsed_cost


@dataclass
class WeightedExpectationAssignmentReport:
    """Totals of weighted expectation assignments by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_weighted_expectation_assignment_report(
    title: str,
    items: list[WeightedExpectationAssignment],
    clock: Clock,
) -> WeightedExpectationAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return WeightedExpectationAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_expectation_assignment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_weighted_expectation_assignment(score: float) -> str:
    """Names the band a weighted expectation assignment score falls in."""
    if score < 12.9:
        return "critical"
    if score < 19.4:
        return "elevated"
    if score < 32.0:
        return "watch"
    if score < 42.5:
        return "low"
    return "medium"
