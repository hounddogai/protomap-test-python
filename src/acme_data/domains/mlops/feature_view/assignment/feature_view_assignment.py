"""Feature view assignments: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FeatureViewAssignmentStatus(StrEnum):
    """Where a feature view assignment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FeatureViewAssignment:
    """One feature view assignment, with what the planners need to act on it."""

    code: str
    name: str
    freshness_hours: int
    contact_email: str
    quantity: int
    priority: int
    limit: int
    ratio: float
    row_count: int
    updated_at: int
    status: FeatureViewAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewAssignmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewAssignmentStatus) -> bool:
        match self.status:
            case FeatureViewAssignmentStatus.REQUESTED:
                match next_:
                    case FeatureViewAssignmentStatus.REVOKED | FeatureViewAssignmentStatus.EXPIRED:
                        return True
                return False
            case FeatureViewAssignmentStatus.GRANTED:
                match next_:
                    case FeatureViewAssignmentStatus.EXPIRED:
                        return True
                return False
            case FeatureViewAssignmentStatus.REVOKED:
                match next_:
                    case FeatureViewAssignmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_exposure(self) -> float:
        return round(float(self.limit) * float(self.freshness_hours), 2)

    def copy(self) -> FeatureViewAssignment:
        return FeatureViewAssignment(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            contact_email=self.contact_email,
            quantity=self.quantity,
            priority=self.priority,
            limit=self.limit,
            ratio=self.ratio,
            row_count=self.row_count,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_feature_view_assignment(code: str, name: str) -> FeatureViewAssignment:
    """Starts a feature view assignment in status requested."""
    return FeatureViewAssignment(
        code=code,
        name=name,
        freshness_hours=0,
        contact_email="",
        quantity=0,
        priority=0,
        limit=0,
        ratio=0.0,
        row_count=0,
        updated_at=0,
        status=FeatureViewAssignmentStatus.REQUESTED,
    )


class FeatureViewAssignmentStep(Protocol):
    """One step of the feature view assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewAssignment, value: float) -> float: ...


@dataclass
class RoundingFeatureViewAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedFeatureViewAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameFeatureViewAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FeatureViewAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapFeatureViewAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FeatureViewAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FeatureViewAssignmentEngine:
    """Runs the feature view assignment steps in order and keeps a trace of each."""

    steps: list[FeatureViewAssignmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FeatureViewAssignment) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[FeatureViewAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_feature_view_assignment_engine(flags: Registry) -> FeatureViewAssignmentEngine:
    return FeatureViewAssignmentEngine(
        steps=[RoundingFeatureViewAssignmentAdjuster(step=5.0), FlaggedFeatureViewAssignmentAdjuster(flags=flags, flag="feature-view-assignment-global", percent=2.1), NameFeatureViewAssignmentAdjuster(factors={"north": 1.09}), CapFeatureViewAssignmentAdjuster(cap=14171.0)],
        trace=[],
        floor=4.8,
        ceiling=69316.0,
    )


@dataclass
class FeatureViewAssignmentView:
    """How screens and exports show a feature view assignment."""

    code_text: str
    name: str
    freshness_hours: str
    contact_email_text: str
    quantity: str
    priority: str
    limit_text: str
    ratio: str
    row_count: str
    updated_at: str
    status_label: str


def to_feature_view_assignment_view(item: FeatureViewAssignment) -> FeatureViewAssignmentView:
    return FeatureViewAssignmentView(
        code_text=item.code,
        name=item.name,
        freshness_hours=str(item.freshness_hours),
        contact_email_text=item.contact_email,
        quantity=str(item.quantity),
        priority=str(item.priority),
        limit_text=str(item.limit),
        ratio=format(item.ratio, ".2f"),
        row_count=str(item.row_count),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_assignment_views(items: list[FeatureViewAssignment]) -> list[FeatureViewAssignmentView]:
    views: list[FeatureViewAssignmentView] = []
    for item in items:
        views.append(to_feature_view_assignment_view(item))
    return views


def sum_feature_view_assignment_view(view: FeatureViewAssignmentView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_quantity = int(view.quantity)
    parsed_priority = int(view.priority)
    return float(parsed_freshness_hours) + float(parsed_quantity) + float(parsed_priority)


@dataclass
class FeatureViewAssignmentReport:
    """Totals of feature view assignments by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_feature_view_assignment_report(
    title: str,
    items: list[FeatureViewAssignment],
    clock: Clock,
) -> FeatureViewAssignmentReport:
    groups: dict[str, list[FeatureViewAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FeatureViewAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return FeatureViewAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def feature_view_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def feature_view_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def feature_view_assignment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def feature_view_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1981.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1981.0:
            break
        spent += amount
        accepted += 1
    return accepted
