"""Weighted incident requests: the record, its calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedIncidentRequestStatus(StrEnum):
    """Where a weighted incident request is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedIncidentRequest:
    """A weighted incident request. Its code is unique within a tenant."""

    code: str
    title: str
    summary: str
    sequence: int
    budget: float
    category: str
    sample_rate: float
    dataset_id: str
    archived: bool
    window_days: int
    row_count: int
    status: WeightedIncidentRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedIncidentRequestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedIncidentRequestStatus) -> bool:
        match self.status:
            case WeightedIncidentRequestStatus.PROPOSED:
                return next_ == WeightedIncidentRequestStatus.REJECTED or next_ == WeightedIncidentRequestStatus.WITHDRAWN
            case WeightedIncidentRequestStatus.APPROVED:
                return next_ == WeightedIncidentRequestStatus.REJECTED or next_ == WeightedIncidentRequestStatus.WITHDRAWN
            case WeightedIncidentRequestStatus.REJECTED:
                return next_ == WeightedIncidentRequestStatus.WITHDRAWN
        return False

    def move_to(self, next_: WeightedIncidentRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted incident request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_value(self) -> float:
        return round(self.budget - self.sample_rate, 2)

    def copy(self) -> WeightedIncidentRequest:
        return WeightedIncidentRequest(
            code=self.code,
            title=self.title,
            summary=self.summary,
            sequence=self.sequence,
            budget=self.budget,
            category=self.category,
            sample_rate=self.sample_rate,
            dataset_id=self.dataset_id,
            archived=self.archived,
            window_days=self.window_days,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_weighted_incident_request(code: str, title: str) -> WeightedIncidentRequest:
    """Starts a weighted incident request in status proposed."""
    return WeightedIncidentRequest(
        code=code,
        title=title,
        summary="",
        sequence=0,
        budget=0.0,
        category="",
        sample_rate=0.0,
        dataset_id="",
        archived=False,
        window_days=0,
        row_count=0,
        status=WeightedIncidentRequestStatus.PROPOSED,
    )


class WeightedIncidentRequestFactor(Protocol):
    """One step of the weighted incident request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedIncidentRequest, value: float) -> float: ...


@dataclass
class PercentWeightedIncidentRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedIncidentRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWeightedIncidentRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedIncidentRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryWeightedIncidentRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: WeightedIncidentRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedWeightedIncidentRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedIncidentRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedIncidentRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedIncidentRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedIncidentRequestEngine:
    """Runs the weighted incident request steps in order and keeps a trace of each."""

    steps: list[WeightedIncidentRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedIncidentRequest) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedIncidentRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_incident_request_engine(flags: Registry) -> WeightedIncidentRequestEngine:
    return WeightedIncidentRequestEngine(
        steps=[PercentWeightedIncidentRequestAdjuster(percent=-0.4), RoundingWeightedIncidentRequestAdjuster(step=0.25), CategoryWeightedIncidentRequestAdjuster(factors={"east": 0.75, "south": 0.73}), FlaggedWeightedIncidentRequestAdjuster(flags=flags, flag="weighted-incident-request-tiered", percent=-6.3), MinimumWeightedIncidentRequestAdjuster(minimum=14.1)],
        trace=[],
        floor=2.6,
        ceiling=34177.4,
    )


@dataclass
class WeightedIncidentRequestReport:
    """Totals of weighted incident requests by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_weighted_incident_request_report(
    title: str,
    items: list[WeightedIncidentRequest],
    clock: Clock,
) -> WeightedIncidentRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedIncidentRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_weighted_incident_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_incident_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def weighted_incident_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_incident_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82145.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82145.0:
            break
        spent += amount
        accepted += 1
    return accepted
