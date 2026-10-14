"""Strict analysis milestones: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictAnalysisMilestoneStatus(StrEnum):
    """Where a strict analysis milestone is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictAnalysisMilestone:
    """A strict analysis milestone. Its code is unique within a tenant."""

    code: str
    title: str
    starts_at: int
    owner_team: str
    approved: bool
    description: str
    floor_value: float
    status: StrictAnalysisMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictAnalysisMilestoneStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictAnalysisMilestoneStatus) -> bool:
        match self.status:
            case StrictAnalysisMilestoneStatus.IDLE:
                return next_ == StrictAnalysisMilestoneStatus.READY or next_ == StrictAnalysisMilestoneStatus.STOPPED
            case StrictAnalysisMilestoneStatus.WARMING:
                match next_:
                    case StrictAnalysisMilestoneStatus.STOPPED:
                        return True
                return False
            case StrictAnalysisMilestoneStatus.READY:
                match next_:
                    case StrictAnalysisMilestoneStatus.DRAINING | StrictAnalysisMilestoneStatus.STOPPED:
                        return True
                return False
            case StrictAnalysisMilestoneStatus.DRAINING:
                return next_ == StrictAnalysisMilestoneStatus.STOPPED
        return False

    def move_to(self, next_: StrictAnalysisMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict analysis milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'strict analysis milestone'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.starts_at) + self.floor_value, 2)

    def copy(self) -> StrictAnalysisMilestone:
        return StrictAnalysisMilestone(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            owner_team=self.owner_team,
            approved=self.approved,
            description=self.description,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_strict_analysis_milestone(code: str, title: str) -> StrictAnalysisMilestone:
    """Starts a strict analysis milestone in status idle."""
    return StrictAnalysisMilestone(
        code=code,
        title=title,
        starts_at=0,
        owner_team="",
        approved=False,
        description="",
        floor_value=0.0,
        status=StrictAnalysisMilestoneStatus.IDLE,
    )


class StrictAnalysisMilestoneStore(Protocol):
    """Keeps strict analysis milestones by code."""

    def find(self, code: str) -> StrictAnalysisMilestone | None: ...

    def save(self, item: StrictAnalysisMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictAnalysisMilestone]: ...


@dataclass
class MemoryStrictAnalysisMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictAnalysisMilestone]
    order: list[str]

    def find(self, code: str) -> StrictAnalysisMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictAnalysisMilestone) -> None:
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

    def list(self) -> list[StrictAnalysisMilestone]:
        out: list[StrictAnalysisMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_analysis_milestone_store() -> StrictAnalysisMilestoneStore:
    return MemoryStrictAnalysisMilestoneStore(items={}, order=[])


@dataclass
class CachedStrictAnalysisMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictAnalysisMilestoneStore
    entries: dict[str, StrictAnalysisMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictAnalysisMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictAnalysisMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictAnalysisMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictAnalysisMilestone]:
        return self.inner.list()


def new_cached_strict_analysis_milestone_store(
    inner: MemoryStrictAnalysisMilestoneStore,
    ttl: int,
    clock: Clock,
) -> StrictAnalysisMilestoneStore:
    return CachedStrictAnalysisMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictAnalysisMilestoneQuery:
    """Selects strict analysis milestones. Empty fields match all."""

    owner_team: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictAnalysisMilestone) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictAnalysisMilestone]) -> list[StrictAnalysisMilestone]:
        matched: list[StrictAnalysisMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_analysis_milestones(
    store: StrictAnalysisMilestoneStore,
    query: StrictAnalysisMilestoneQuery,
) -> list[StrictAnalysisMilestone]:
    return query.apply(store.list())


class StrictAnalysisMilestoneModifier(Protocol):
    """One step of the strict analysis milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictAnalysisMilestone, value: float) -> float: ...


@dataclass
class MinimumStrictAnalysisMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictAnalysisMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapStrictAnalysisMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictAnalysisMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictAnalysisMilestoneStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: StrictAnalysisMilestone, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class StrictAnalysisMilestoneEngine:
    """Runs the strict analysis milestone steps in order and keeps a trace of each."""

    steps: list[StrictAnalysisMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictAnalysisMilestone) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictAnalysisMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_analysis_milestone_engine() -> StrictAnalysisMilestoneEngine:
    return StrictAnalysisMilestoneEngine(
        steps=[MinimumStrictAnalysisMilestoneAdjuster(minimum=23.5), CapStrictAnalysisMilestoneAdjuster(cap=31524.0), StrictAnalysisMilestoneStartsAtOffsetAdjuster(weight=0.92)],
        trace=[],
        floor=3.0,
        ceiling=6106.0,
    )


@dataclass
class StrictAnalysisMilestoneView:
    """How screens and exports show a strict analysis milestone."""

    code: str
    title: str
    starts_at_text: str
    owner_team: str
    approved: str
    description: str
    floor_value: str
    status_label: str


def to_strict_analysis_milestone_view(item: StrictAnalysisMilestone) -> StrictAnalysisMilestoneView:
    return StrictAnalysisMilestoneView(
        code=item.code,
        title=truncate(item.title, 80),
        starts_at_text=str(item.starts_at),
        owner_team=item.owner_team,
        approved=f"{item.approved}",
        description=item.description,
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_analysis_milestone_views(items: list[StrictAnalysisMilestone]) -> list[StrictAnalysisMilestoneView]:
    views: list[StrictAnalysisMilestoneView] = []
    for item in items:
        views.append(to_strict_analysis_milestone_view(item))
    return views


def sum_strict_analysis_milestone_view(view: StrictAnalysisMilestoneView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_starts_at) + parsed_floor_value


@dataclass
class StrictAnalysisMilestoneReport:
    """Totals of strict analysis milestones by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_strict_analysis_milestone_report(
    title: str,
    items: list[StrictAnalysisMilestone],
    clock: Clock,
) -> StrictAnalysisMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return StrictAnalysisMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_analysis_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 45264.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 45264.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_strict_analysis_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_strict_analysis_milestone(score: float) -> str:
    """Names the band a strict analysis milestone score falls in."""
    if score < 12.5:
        return "minimal"
    if score < 38.6:
        return "low"
    if score < 42.2:
        return "high"
    if score < 60.2:
        return "ok"
    return "medium"
