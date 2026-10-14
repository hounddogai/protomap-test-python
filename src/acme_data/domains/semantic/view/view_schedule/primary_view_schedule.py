"""Primary view schedules: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class PrimaryViewScheduleStatus(StrEnum):
    """Where a primary view schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryViewSchedule:
    """A primary view schedule as the view team keeps it."""

    code: str
    name: str
    ratio: float
    cost: float
    priority: int
    weight: float
    status: PrimaryViewScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryViewScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryViewScheduleStatus) -> bool:
        match self.status:
            case PrimaryViewScheduleStatus.CREATED:
                return next_ == PrimaryViewScheduleStatus.VALIDATED or next_ == PrimaryViewScheduleStatus.PUBLISHED
            case PrimaryViewScheduleStatus.VALIDATED:
                return next_ == PrimaryViewScheduleStatus.RETIRED
            case PrimaryViewScheduleStatus.PUBLISHED:
                match next_:
                    case PrimaryViewScheduleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryViewScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary view schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.priority) * self.weight, 2)

    def copy(self) -> PrimaryViewSchedule:
        return PrimaryViewSchedule(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            cost=self.cost,
            priority=self.priority,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_view_schedule(code: str, name: str) -> PrimaryViewSchedule:
    """Starts a primary view schedule in status created."""
    return PrimaryViewSchedule(
        code=code,
        name=name,
        ratio=0.0,
        cost=0.0,
        priority=0,
        weight=0.0,
        status=PrimaryViewScheduleStatus.CREATED,
    )


class PrimaryViewScheduleAdjuster(Protocol):
    """One step of the primary view schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryViewSchedule, value: float) -> float: ...


@dataclass
class CapPrimaryViewScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryViewSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimaryViewScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryViewSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedPrimaryViewScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryViewSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryViewScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryViewSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NamePrimaryViewScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PrimaryViewSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryViewScheduleEngine:
    """Runs the primary view schedule steps in order and keeps a trace of each."""

    steps: list[PrimaryViewScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryViewSchedule) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryViewSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_view_schedule_engine(flags: Registry) -> PrimaryViewScheduleEngine:
    return PrimaryViewScheduleEngine(
        steps=[CapPrimaryViewScheduleAdjuster(cap=14546.0), MinimumPrimaryViewScheduleAdjuster(minimum=10.1), FlaggedPrimaryViewScheduleAdjuster(flags=flags, flag="primary-view-schedule-legacy", percent=-8.3), RoundingPrimaryViewScheduleAdjuster(step=0.5), NamePrimaryViewScheduleAdjuster(factors={"south": 1.39, "retail": 0.95})],
        trace=[],
        floor=4.0,
        ceiling=4851.7,
    )


@dataclass
class PrimaryViewScheduleView:
    """How screens and exports show a primary view schedule."""

    code_text: str
    name: str
    ratio: str
    cost_text: str
    priority_text: str
    weight: str
    status_label: str


def to_primary_view_schedule_view(item: PrimaryViewSchedule) -> PrimaryViewScheduleView:
    return PrimaryViewScheduleView(
        code_text=item.code,
        name=item.name,
        ratio=format(item.ratio, ".2f"),
        cost_text=format(item.cost, ".2f"),
        priority_text=str(item.priority),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_view_schedule_views(items: list[PrimaryViewSchedule]) -> list[PrimaryViewScheduleView]:
    views: list[PrimaryViewScheduleView] = []
    for item in items:
        views.append(to_primary_view_schedule_view(item))
    return views


def sum_primary_view_schedule_view(view: PrimaryViewScheduleView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_cost = float(view.cost_text)
    parsed_priority = int(view.priority_text)
    return parsed_ratio + parsed_cost + float(parsed_priority)


def merge_primary_view_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_view_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def primary_view_schedule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
