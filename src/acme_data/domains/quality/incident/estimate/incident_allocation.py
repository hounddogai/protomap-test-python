"""Incident allocations: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IncidentAllocationStatus(StrEnum):
    """Where a incident allocation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class IncidentAllocation:
    """A incident allocation as the incident team keeps it."""

    code: str
    title: str
    discount: float
    batch_size: int
    expires_at: int
    status: IncidentAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentAllocationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: IncidentAllocationStatus) -> bool:
        match self.status:
            case IncidentAllocationStatus.IDLE:
                match next_:
                    case IncidentAllocationStatus.READY:
                        return True
                return False
            case IncidentAllocationStatus.WARMING:
                return next_ == IncidentAllocationStatus.DRAINING
            case IncidentAllocationStatus.READY:
                return next_ == IncidentAllocationStatus.DRAINING
            case IncidentAllocationStatus.DRAINING:
                return next_ == IncidentAllocationStatus.STOPPED
        return False

    def move_to(self, next_: IncidentAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_total(self) -> float:
        return round(float(self.batch_size) - float(self.expires_at), 2)

    def copy(self) -> IncidentAllocation:
        return IncidentAllocation(
            code=self.code,
            title=self.title,
            discount=self.discount,
            batch_size=self.batch_size,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_incident_allocation(code: str, title: str) -> IncidentAllocation:
    """Starts a incident allocation in status idle."""
    return IncidentAllocation(
        code=code,
        title=title,
        discount=0.0,
        batch_size=0,
        expires_at=0,
        status=IncidentAllocationStatus.IDLE,
    )


class IncidentAllocationFactor(Protocol):
    """One step of the incident allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentAllocation, value: float) -> float: ...


@dataclass
class TieredIncidentAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IncidentAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentIncidentAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleIncidentAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: IncidentAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedIncidentAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumIncidentAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class IncidentAllocationEngine:
    """Runs the incident allocation steps in order and keeps a trace of each."""

    steps: list[IncidentAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IncidentAllocation) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_incident_allocation_engine(flags: Registry) -> IncidentAllocationEngine:
    return IncidentAllocationEngine(
        steps=[TieredIncidentAllocationAdjuster(bounds=[1550.0, 1985.0, 3045.0, 7541.0], rates=[0.81, 0.88, 0.94, 0.87]), PercentIncidentAllocationAdjuster(percent=-21.2), TitleIncidentAllocationAdjuster(factors={"retail": 1.14}), FlaggedIncidentAllocationAdjuster(flags=flags, flag="incident-allocation-manual", percent=8.4), MinimumIncidentAllocationAdjuster(minimum=48.4)],
        trace=[],
        floor=3.0,
        ceiling=94741.4,
    )


@dataclass
class IncidentAllocationView:
    """How screens and exports show a incident allocation."""

    code: str
    title_text: str
    discount: str
    batch_size_text: str
    expires_at_text: str
    status_label: str


def to_incident_allocation_view(item: IncidentAllocation) -> IncidentAllocationView:
    return IncidentAllocationView(
        code=truncate(item.code, 64),
        title_text=item.title,
        discount=format(item.discount, ".2f"),
        batch_size_text=str(item.batch_size),
        expires_at_text=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_incident_allocation_views(items: list[IncidentAllocation]) -> list[IncidentAllocationView]:
    views: list[IncidentAllocationView] = []
    for item in items:
        views.append(to_incident_allocation_view(item))
    return views


def sum_incident_allocation_view(view: IncidentAllocationView) -> float:
    parsed_discount = float(view.discount)
    parsed_batch_size = int(view.batch_size_text)
    parsed_expires_at = int(view.expires_at_text)
    return parsed_discount + float(parsed_batch_size) + float(parsed_expires_at)


@dataclass
class IncidentAllocationReport:
    """Totals of incident allocations by title."""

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


def build_incident_allocation_report(
    title: str,
    items: list[IncidentAllocation],
    clock: Clock,
) -> IncidentAllocationReport:
    groups: dict[str, list[IncidentAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return IncidentAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def incident_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47058.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47058.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_incident_allocation_code(code: str) -> str:
    """Puts a incident allocation code in its canonical IA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IA-"):
        return clean
    return f"IA-{clean.replace(' ', '-')}"


def incident_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_incident_allocation(score: float) -> str:
    """Names the band a incident allocation score falls in."""
    if score < 25.5:
        return "watch"
    if score < 73.3:
        return "low"
    if score < 85.1:
        return "minimal"
    return "ok"
