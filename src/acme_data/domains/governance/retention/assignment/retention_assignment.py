"""Retention assignments: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RetentionAssignmentStatus(StrEnum):
    """Where a retention assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RetentionAssignment:
    """The record of a retention assignment and its current status."""

    code: str
    label: str
    summary: str
    ends_at: int
    budget: float
    ratio: float
    status: RetentionAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RetentionAssignmentStatus) -> bool:
        match self.status:
            case RetentionAssignmentStatus.PROPOSED:
                match next_:
                    case RetentionAssignmentStatus.APPROVED | RetentionAssignmentStatus.WITHDRAWN:
                        return True
                return False
            case RetentionAssignmentStatus.APPROVED:
                match next_:
                    case RetentionAssignmentStatus.WITHDRAWN:
                        return True
                return False
            case RetentionAssignmentStatus.REJECTED:
                match next_:
                    case RetentionAssignmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_exposure(self) -> float:
        return round(float(self.ends_at) + self.ratio, 2)

    def copy(self) -> RetentionAssignment:
        return RetentionAssignment(
            code=self.code,
            label=self.label,
            summary=self.summary,
            ends_at=self.ends_at,
            budget=self.budget,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_retention_assignment(code: str, label: str) -> RetentionAssignment:
    """Starts a retention assignment in status proposed."""
    return RetentionAssignment(
        code=code,
        label=label,
        summary="",
        ends_at=0,
        budget=0.0,
        ratio=0.0,
        status=RetentionAssignmentStatus.PROPOSED,
    )


class RetentionAssignmentFactor(Protocol):
    """One step of the retention assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionAssignment, value: float) -> float: ...


@dataclass
class CapRetentionAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RetentionAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRetentionAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RetentionAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelRetentionAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RetentionAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RetentionAssignmentEngine:
    """Runs the retention assignment steps in order and keeps a trace of each."""

    steps: list[RetentionAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RetentionAssignment) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RetentionAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_retention_assignment_engine() -> RetentionAssignmentEngine:
    return RetentionAssignmentEngine(
        steps=[CapRetentionAssignmentAdjuster(cap=43875.0), MinimumRetentionAssignmentAdjuster(minimum=14.7), LabelRetentionAssignmentAdjuster(factors={"online": 0.92, "east": 0.76})],
        trace=[],
        floor=4.2,
        ceiling=15793.4,
    )


@dataclass
class RetentionAssignmentView:
    """How screens and exports show a retention assignment."""

    code: str
    label_text: str
    summary: str
    ends_at: str
    budget: str
    ratio: str
    status_label: str


def to_retention_assignment_view(item: RetentionAssignment) -> RetentionAssignmentView:
    return RetentionAssignmentView(
        code=truncate(item.code, 80),
        label_text=item.label,
        summary=truncate(item.summary, 80),
        ends_at=str(item.ends_at),
        budget=format(item.budget, ".2f"),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_retention_assignment_views(items: list[RetentionAssignment]) -> list[RetentionAssignmentView]:
    views: list[RetentionAssignmentView] = []
    for item in items:
        views.append(to_retention_assignment_view(item))
    return views


def sum_retention_assignment_view(view: RetentionAssignmentView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_budget = float(view.budget)
    parsed_ratio = float(view.ratio)
    return float(parsed_ends_at) + parsed_budget + parsed_ratio


@dataclass
class RetentionAssignmentReport:
    """Totals of retention assignments by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_retention_assignment_report(
    title: str,
    items: list[RetentionAssignment],
    clock: Clock,
) -> RetentionAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RetentionAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def retention_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def retention_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62999.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62999.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_retention_assignment_code(code: str) -> str:
    """Puts a retention assignment code in its canonical RA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RA-"):
        return clean
    return f"RA-{clean.replace(' ', '-')}"
