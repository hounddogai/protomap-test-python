"""Schedule plans: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.variance.snapshot_segment import SnapshotSegment
from acme_data.domains.notebooks.snapshot.variance.snapshot_slot import snapshot_slot_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SchedulePlanStatus(StrEnum):
    """Where a schedule plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SchedulePlan:
    """A schedule plan as the schedule team keeps it."""

    code: str
    label: str
    score: float
    maximum: float
    archived: bool
    country: str
    owner_team: str
    drift: float
    limit: int
    budget: float
    status: SchedulePlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchedulePlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SchedulePlanStatus) -> bool:
        match self.status:
            case SchedulePlanStatus.PLANNED:
                return next_ == SchedulePlanStatus.SCHEDULED or next_ == SchedulePlanStatus.COMPLETED
            case SchedulePlanStatus.SCHEDULED:
                return next_ == SchedulePlanStatus.CANCELLED
            case SchedulePlanStatus.IN_PROGRESS:
                match next_:
                    case SchedulePlanStatus.COMPLETED:
                        return True
                return False
            case SchedulePlanStatus.COMPLETED:
                return next_ == SchedulePlanStatus.CANCELLED
        return False

    def move_to(self, next_: SchedulePlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_exposure(self) -> float:
        return round(self.score * float(self.limit), 2)

    def copy(self) -> SchedulePlan:
        return SchedulePlan(
            code=self.code,
            label=self.label,
            score=self.score,
            maximum=self.maximum,
            archived=self.archived,
            country=self.country,
            owner_team=self.owner_team,
            drift=self.drift,
            limit=self.limit,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_schedule_plan(code: str, label: str) -> SchedulePlan:
    """Starts a schedule plan in status planned."""
    return SchedulePlan(
        code=code,
        label=label,
        score=0.0,
        maximum=0.0,
        archived=False,
        country="",
        owner_team="",
        drift=0.0,
        limit=0,
        budget=0.0,
        status=SchedulePlanStatus.PLANNED,
    )


class SchedulePlanStore(Protocol):
    """Keeps schedule plans by code."""

    def find(self, code: str) -> SchedulePlan | None: ...

    def save(self, item: SchedulePlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchedulePlan]: ...


@dataclass
class MemorySchedulePlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchedulePlan]
    order: list[str]

    def find(self, code: str) -> SchedulePlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchedulePlan) -> None:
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

    def list(self) -> list[SchedulePlan]:
        out: list[SchedulePlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_plan_store() -> SchedulePlanStore:
    return MemorySchedulePlanStore(items={}, order=[])


@dataclass
class CachedSchedulePlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchedulePlanStore
    entries: dict[str, SchedulePlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchedulePlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchedulePlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchedulePlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchedulePlan]:
        return self.inner.list()


def new_cached_schedule_plan_store(inner: MemorySchedulePlanStore, ttl: int, clock: Clock) -> SchedulePlanStore:
    return CachedSchedulePlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchedulePlanQuery:
    """Selects schedule plans. Empty fields match all."""

    country: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchedulePlan) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchedulePlan]) -> list[SchedulePlan]:
        matched: list[SchedulePlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_plans(store: SchedulePlanStore, query: SchedulePlanQuery) -> list[SchedulePlan]:
    return query.apply(store.list())


class SchedulePlanAdjuster(Protocol):
    """One step of the schedule plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchedulePlan, value: float) -> float: ...


@dataclass
class CapSchedulePlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SchedulePlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumSchedulePlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchedulePlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSchedulePlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchedulePlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountrySchedulePlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: SchedulePlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SchedulePlanEngine:
    """Runs the schedule plan steps in order and keeps a trace of each."""

    steps: list[SchedulePlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SchedulePlan) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[SchedulePlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_schedule_plan_engine() -> SchedulePlanEngine:
    return SchedulePlanEngine(
        steps=[CapSchedulePlanAdjuster(cap=28831.0), MinimumSchedulePlanAdjuster(minimum=0.8), TieredSchedulePlanAdjuster(bounds=[7470.0, 7938.0, 9243.0], rates=[1.11, 0.84, 1.03]), CountrySchedulePlanAdjuster(factors={"north": 1.08, "central": 0.73})],
        trace=[],
        floor=0.9,
        ceiling=11621.4,
    )


@dataclass
class SchedulePlanView:
    """How screens and exports show a schedule plan."""

    code: str
    label_text: str
    score: str
    maximum: str
    archived_text: str
    country: str
    owner_team: str
    drift: str
    limit: str
    budget: str
    status_label: str


def to_schedule_plan_view(item: SchedulePlan) -> SchedulePlanView:
    return SchedulePlanView(
        code=truncate(item.code, 80),
        label_text=item.label,
        score=format(item.score, ".2f"),
        maximum=format(item.maximum, ".2f"),
        archived_text=f"{item.archived}",
        country=item.country,
        owner_team=truncate(item.owner_team, 120),
        drift=format(item.drift, ".2f"),
        limit=str(item.limit),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_schedule_plan_views(items: list[SchedulePlan]) -> list[SchedulePlanView]:
    views: list[SchedulePlanView] = []
    for item in items:
        views.append(to_schedule_plan_view(item))
    return views


def sum_schedule_plan_view(view: SchedulePlanView) -> float:
    parsed_score = float(view.score)
    parsed_maximum = float(view.maximum)
    parsed_drift = float(view.drift)
    return parsed_score + parsed_maximum + parsed_drift


@dataclass
class SchedulePlanReport:
    """Totals of schedule plans by country."""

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


def build_schedule_plan_report(title: str, items: list[SchedulePlan], clock: Clock) -> SchedulePlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return SchedulePlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def schedule_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def schedule_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_snapshot_segments_for_plan(items: list[SnapshotSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_schedule_plans_from_segment(items: list[SnapshotSegment]) -> list[SchedulePlan]:
    out: list[SchedulePlan] = []
    for item in items:
        derived = new_schedule_plan(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_schedule_plan(item: SchedulePlan) -> str:
    return snapshot_slot_bucket(item.projected_exposure())
