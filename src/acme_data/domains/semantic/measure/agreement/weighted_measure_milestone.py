"""Weighted measure milestones: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedMeasureMilestoneStatus(StrEnum):
    """Where a weighted measure milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedMeasureMilestone:
    """A weighted measure milestone as the measure team keeps it."""

    code: str
    label: str
    quantity: int
    model_id: str
    discount: float
    expires_at: int
    channel: str
    margin: float
    window_days: int
    status: WeightedMeasureMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedMeasureMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedMeasureMilestoneStatus) -> bool:
        match self.status:
            case WeightedMeasureMilestoneStatus.PLANNED:
                return next_ == WeightedMeasureMilestoneStatus.IN_PROGRESS or next_ == WeightedMeasureMilestoneStatus.COMPLETED
            case WeightedMeasureMilestoneStatus.SCHEDULED:
                return next_ == WeightedMeasureMilestoneStatus.IN_PROGRESS
            case WeightedMeasureMilestoneStatus.IN_PROGRESS:
                match next_:
                    case WeightedMeasureMilestoneStatus.CANCELLED:
                        return True
                return False
            case WeightedMeasureMilestoneStatus.COMPLETED:
                return next_ == WeightedMeasureMilestoneStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedMeasureMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted measure milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_volume(self) -> float:
        return round(self.discount + self.margin, 2)

    def copy(self) -> WeightedMeasureMilestone:
        return WeightedMeasureMilestone(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            model_id=self.model_id,
            discount=self.discount,
            expires_at=self.expires_at,
            channel=self.channel,
            margin=self.margin,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_measure_milestone(code: str, label: str) -> WeightedMeasureMilestone:
    """Starts a weighted measure milestone in status planned."""
    return WeightedMeasureMilestone(
        code=code,
        label=label,
        quantity=0,
        model_id="",
        discount=0.0,
        expires_at=0,
        channel="",
        margin=0.0,
        window_days=0,
        status=WeightedMeasureMilestoneStatus.PLANNED,
    )


class WeightedMeasureMilestoneStore(Protocol):
    """Keeps weighted measure milestones by code."""

    def find(self, code: str) -> WeightedMeasureMilestone | None: ...

    def save(self, item: WeightedMeasureMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedMeasureMilestone]: ...


@dataclass
class MemoryWeightedMeasureMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedMeasureMilestone]
    order: list[str]

    def find(self, code: str) -> WeightedMeasureMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedMeasureMilestone) -> None:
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

    def list(self) -> list[WeightedMeasureMilestone]:
        out: list[WeightedMeasureMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_measure_milestone_store() -> WeightedMeasureMilestoneStore:
    return MemoryWeightedMeasureMilestoneStore(items={}, order=[])


@dataclass
class CachedWeightedMeasureMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedMeasureMilestoneStore
    entries: dict[str, WeightedMeasureMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedMeasureMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedMeasureMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedMeasureMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedMeasureMilestone]:
        return self.inner.list()


def new_cached_weighted_measure_milestone_store(
    inner: MemoryWeightedMeasureMilestoneStore,
    ttl: int,
    clock: Clock,
) -> WeightedMeasureMilestoneStore:
    return CachedWeightedMeasureMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedMeasureMilestoneQuery:
    """Selects weighted measure milestones. Empty fields match all."""

    channel: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedMeasureMilestone) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedMeasureMilestone]) -> list[WeightedMeasureMilestone]:
        matched: list[WeightedMeasureMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_measure_milestones(
    store: WeightedMeasureMilestoneStore,
    query: WeightedMeasureMilestoneQuery,
) -> list[WeightedMeasureMilestone]:
    return query.apply(store.list())


class WeightedMeasureMilestoneModifier(Protocol):
    """One step of the weighted measure milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedMeasureMilestone, value: float) -> float: ...


@dataclass
class ChannelWeightedMeasureMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: WeightedMeasureMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedMeasureMilestoneQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: WeightedMeasureMilestone, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class RoundingWeightedMeasureMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedMeasureMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredWeightedMeasureMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedMeasureMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWeightedMeasureMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedMeasureMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedMeasureMilestoneEngine:
    """Runs the weighted measure milestone steps in order and keeps a trace of each."""

    steps: list[WeightedMeasureMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedMeasureMilestone) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedMeasureMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_measure_milestone_engine(flags: Registry) -> WeightedMeasureMilestoneEngine:
    return WeightedMeasureMilestoneEngine(
        steps=[ChannelWeightedMeasureMilestoneAdjuster(factors={"central": 0.85, "south": 0.93, "north": 0.94}), WeightedMeasureMilestoneQuantityOffsetAdjuster(weight=0.53), RoundingWeightedMeasureMilestoneAdjuster(step=0.5), TieredWeightedMeasureMilestoneAdjuster(bounds=[1736.0, 3315.0, 4579.0, 6253.0], rates=[0.99, 1.09, 1.05, 0.87]), FlaggedWeightedMeasureMilestoneAdjuster(flags=flags, flag="weighted-measure-milestone-seasonal", percent=3.7)],
        trace=[],
        floor=3.8,
        ceiling=7294.9,
    )


@dataclass
class WeightedMeasureMilestoneView:
    """How screens and exports show a weighted measure milestone."""

    code: str
    label: str
    quantity: str
    model_id: str
    discount: str
    expires_at_text: str
    channel_text: str
    margin: str
    window_days_text: str
    status_label: str


def to_weighted_measure_milestone_view(item: WeightedMeasureMilestone) -> WeightedMeasureMilestoneView:
    return WeightedMeasureMilestoneView(
        code=item.code,
        label=item.label,
        quantity=str(item.quantity),
        model_id=truncate(item.model_id, 80),
        discount=format(item.discount, ".2f"),
        expires_at_text=str(item.expires_at),
        channel_text=item.channel,
        margin=format(item.margin, ".2f"),
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_measure_milestone_views(
    items: list[WeightedMeasureMilestone],
) -> list[WeightedMeasureMilestoneView]:
    views: list[WeightedMeasureMilestoneView] = []
    for item in items:
        views.append(to_weighted_measure_milestone_view(item))
    return views


def sum_weighted_measure_milestone_view(view: WeightedMeasureMilestoneView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_discount = float(view.discount)
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_quantity) + parsed_discount + float(parsed_expires_at)


@dataclass
class WeightedMeasureMilestoneReport:
    """Totals of weighted measure milestones by channel."""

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


def build_weighted_measure_milestone_report(
    title: str,
    items: list[WeightedMeasureMilestone],
    clock: Clock,
) -> WeightedMeasureMilestoneReport:
    groups: dict[str, list[WeightedMeasureMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedMeasureMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return WeightedMeasureMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_measure_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12676.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12676.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_weighted_measure_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
