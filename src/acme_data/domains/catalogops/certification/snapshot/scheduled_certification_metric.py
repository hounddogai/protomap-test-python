"""Scheduled certification metrics: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledCertificationMetricStatus(StrEnum):
    """Where a scheduled certification metric is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledCertificationMetric:
    """The record of a scheduled certification metric and its current status."""

    code: str
    title: str
    cost: float
    ends_at: int
    owner_team: str
    capacity: int
    quantity: int
    freshness_hours: int
    sequence: int
    threshold: float
    status: ScheduledCertificationMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCertificationMetricStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCertificationMetricStatus) -> bool:
        match self.status:
            case ScheduledCertificationMetricStatus.PLANNED:
                match next_:
                    case ScheduledCertificationMetricStatus.SCHEDULED | ScheduledCertificationMetricStatus.IN_PROGRESS:
                        return True
                return False
            case ScheduledCertificationMetricStatus.SCHEDULED:
                return next_ == ScheduledCertificationMetricStatus.COMPLETED
            case ScheduledCertificationMetricStatus.IN_PROGRESS:
                match next_:
                    case ScheduledCertificationMetricStatus.COMPLETED:
                        return True
                return False
            case ScheduledCertificationMetricStatus.COMPLETED:
                return next_ == ScheduledCertificationMetricStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduledCertificationMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled certification metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled certification metric'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.freshness_hours) * self.cost, 2)

    def copy(self) -> ScheduledCertificationMetric:
        return ScheduledCertificationMetric(
            code=self.code,
            title=self.title,
            cost=self.cost,
            ends_at=self.ends_at,
            owner_team=self.owner_team,
            capacity=self.capacity,
            quantity=self.quantity,
            freshness_hours=self.freshness_hours,
            sequence=self.sequence,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_scheduled_certification_metric(code: str, title: str) -> ScheduledCertificationMetric:
    """Starts a scheduled certification metric in status planned."""
    return ScheduledCertificationMetric(
        code=code,
        title=title,
        cost=0.0,
        ends_at=0,
        owner_team="",
        capacity=0,
        quantity=0,
        freshness_hours=0,
        sequence=0,
        threshold=0.0,
        status=ScheduledCertificationMetricStatus.PLANNED,
    )


class ScheduledCertificationMetricFactor(Protocol):
    """One step of the scheduled certification metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledCertificationMetric, value: float) -> float: ...


@dataclass
class RoundingScheduledCertificationMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledCertificationMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamScheduledCertificationMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ScheduledCertificationMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredScheduledCertificationMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledCertificationMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedScheduledCertificationMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledCertificationMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledCertificationMetricEngine:
    """Runs the scheduled certification metric steps in order and keeps a trace of each."""

    steps: list[ScheduledCertificationMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledCertificationMetric) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledCertificationMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_certification_metric_engine(flags: Registry) -> ScheduledCertificationMetricEngine:
    return ScheduledCertificationMetricEngine(
        steps=[RoundingScheduledCertificationMetricAdjuster(step=0.1), OwnerTeamScheduledCertificationMetricAdjuster(factors={"north": 1.14}), TieredScheduledCertificationMetricAdjuster(bounds=[300.0, 1870.0], rates=[1.14, 0.88]), FlaggedScheduledCertificationMetricAdjuster(flags=flags, flag="scheduled-certification-metric-global", percent=6.3)],
        trace=[],
        floor=3.2,
        ceiling=89407.0,
    )


@dataclass
class ScheduledCertificationMetricView:
    """How screens and exports show a scheduled certification metric."""

    code_text: str
    title: str
    cost: str
    ends_at_text: str
    owner_team_text: str
    capacity: str
    quantity_text: str
    freshness_hours: str
    sequence: str
    threshold: str
    status_label: str


def to_scheduled_certification_metric_view(item: ScheduledCertificationMetric) -> ScheduledCertificationMetricView:
    return ScheduledCertificationMetricView(
        code_text=item.code,
        title=truncate(item.title, 120),
        cost=format(item.cost, ".2f"),
        ends_at_text=str(item.ends_at),
        owner_team_text=truncate(item.owner_team, 120),
        capacity=str(item.capacity),
        quantity_text=str(item.quantity),
        freshness_hours=str(item.freshness_hours),
        sequence=str(item.sequence),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_certification_metric_views(
    items: list[ScheduledCertificationMetric],
) -> list[ScheduledCertificationMetricView]:
    views: list[ScheduledCertificationMetricView] = []
    for item in items:
        views.append(to_scheduled_certification_metric_view(item))
    return views


def sum_scheduled_certification_metric_view(view: ScheduledCertificationMetricView) -> float:
    parsed_cost = float(view.cost)
    parsed_ends_at = int(view.ends_at_text)
    parsed_capacity = int(view.capacity)
    return parsed_cost + float(parsed_ends_at) + float(parsed_capacity)


@dataclass
class ScheduledCertificationMetricReport:
    """Totals of scheduled certification metrics by owner team."""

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


def build_scheduled_certification_metric_report(
    title: str,
    items: list[ScheduledCertificationMetric],
    clock: Clock,
) -> ScheduledCertificationMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledCertificationMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_certification_metric_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def scheduled_certification_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18554.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18554.0:
            break
        spent += amount
        accepted += 1
    return accepted
