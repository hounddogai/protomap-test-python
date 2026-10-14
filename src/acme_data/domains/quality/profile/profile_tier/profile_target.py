"""Profile targets: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ProfileTargetStatus(StrEnum):
    """Where a profile target is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ProfileTarget:
    """A profile target as the profile team keeps it."""

    code: str
    label: str
    accuracy: float
    attempts: int
    version: int
    capacity: int
    summary: str
    pinned: bool
    status: ProfileTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileTargetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ProfileTargetStatus) -> bool:
        match self.status:
            case ProfileTargetStatus.PLANNED:
                match next_:
                    case ProfileTargetStatus.COMPLETED | ProfileTargetStatus.CANCELLED:
                        return True
                return False
            case ProfileTargetStatus.SCHEDULED:
                match next_:
                    case ProfileTargetStatus.COMPLETED:
                        return True
                return False
            case ProfileTargetStatus.IN_PROGRESS:
                return next_ == ProfileTargetStatus.COMPLETED or next_ == ProfileTargetStatus.CANCELLED
            case ProfileTargetStatus.COMPLETED:
                return next_ == ProfileTargetStatus.CANCELLED
        return False

    def move_to(self, next_: ProfileTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_exposure(self) -> float:
        return round(float(self.version) + float(self.capacity), 2)

    def copy(self) -> ProfileTarget:
        return ProfileTarget(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            attempts=self.attempts,
            version=self.version,
            capacity=self.capacity,
            summary=self.summary,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_profile_target(code: str, label: str) -> ProfileTarget:
    """Starts a profile target in status planned."""
    return ProfileTarget(
        code=code,
        label=label,
        accuracy=0.0,
        attempts=0,
        version=0,
        capacity=0,
        summary="",
        pinned=False,
        status=ProfileTargetStatus.PLANNED,
    )


class ProfileTargetFactor(Protocol):
    """One step of the profile target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileTarget, value: float) -> float: ...


@dataclass
class PercentProfileTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ProfileTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelProfileTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ProfileTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumProfileTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredProfileTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ProfileTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ProfileTargetEngine:
    """Runs the profile target steps in order and keeps a trace of each."""

    steps: list[ProfileTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ProfileTarget) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ProfileTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_profile_target_engine() -> ProfileTargetEngine:
    return ProfileTargetEngine(
        steps=[PercentProfileTargetAdjuster(percent=6.8), LabelProfileTargetAdjuster(factors={"south": 0.8, "retail": 1.01, "east": 0.73}), MinimumProfileTargetAdjuster(minimum=46.4), TieredProfileTargetAdjuster(bounds=[5253.0, 5582.0, 6222.0, 7034.0], rates=[1.04, 0.85, 0.94, 1.16])],
        trace=[],
        floor=4.5,
        ceiling=63493.0,
    )


@dataclass
class ProfileTargetView:
    """How screens and exports show a profile target."""

    code: str
    label: str
    accuracy: str
    attempts: str
    version: str
    capacity: str
    summary: str
    pinned: str
    status_label: str


def to_profile_target_view(item: ProfileTarget) -> ProfileTargetView:
    return ProfileTargetView(
        code=truncate(item.code, 120),
        label=item.label,
        accuracy=format(item.accuracy, ".2f"),
        attempts=str(item.attempts),
        version=str(item.version),
        capacity=str(item.capacity),
        summary=item.summary,
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_profile_target_views(items: list[ProfileTarget]) -> list[ProfileTargetView]:
    views: list[ProfileTargetView] = []
    for item in items:
        views.append(to_profile_target_view(item))
    return views


def sum_profile_target_view(view: ProfileTargetView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_attempts = int(view.attempts)
    parsed_version = int(view.version)
    return parsed_accuracy + float(parsed_attempts) + float(parsed_version)


@dataclass
class ProfileTargetReport:
    """Totals of profile targets by label."""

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


def build_profile_target_report(title: str, items: list[ProfileTarget], clock: Clock) -> ProfileTargetReport:
    groups: dict[str, list[ProfileTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ProfileTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return ProfileTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def profile_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_profile_target(score: float) -> str:
    """Names the band a profile target score falls in."""
    if score < 43.4:
        return "critical"
    if score < 66.9:
        return "low"
    return "watch"
