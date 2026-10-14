"""Rolling profile adjustments: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingProfileAdjustmentStatus(StrEnum):
    """Where a rolling profile adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingProfileAdjustment:
    """A rolling profile adjustment as the profile team keeps it."""

    code: str
    title: str
    bytes_scanned: int
    updated_at: int
    timezone: str
    status: RollingProfileAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingProfileAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingProfileAdjustmentStatus) -> bool:
        match self.status:
            case RollingProfileAdjustmentStatus.PLANNED:
                return next_ == RollingProfileAdjustmentStatus.IN_PROGRESS or next_ == RollingProfileAdjustmentStatus.CANCELLED
            case RollingProfileAdjustmentStatus.SCHEDULED:
                return next_ == RollingProfileAdjustmentStatus.COMPLETED or next_ == RollingProfileAdjustmentStatus.CANCELLED
            case RollingProfileAdjustmentStatus.IN_PROGRESS:
                return next_ == RollingProfileAdjustmentStatus.COMPLETED
            case RollingProfileAdjustmentStatus.COMPLETED:
                return next_ == RollingProfileAdjustmentStatus.CANCELLED
        return False

    def move_to(self, next_: RollingProfileAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling profile adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_load(self) -> float:
        return round(float(self.bytes_scanned) - float(self.updated_at), 2)

    def copy(self) -> RollingProfileAdjustment:
        return RollingProfileAdjustment(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            updated_at=self.updated_at,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_profile_adjustment(code: str, title: str) -> RollingProfileAdjustment:
    """Starts a rolling profile adjustment in status planned."""
    return RollingProfileAdjustment(
        code=code,
        title=title,
        bytes_scanned=0,
        updated_at=0,
        timezone="",
        status=RollingProfileAdjustmentStatus.PLANNED,
    )


class RollingProfileAdjustmentFactor(Protocol):
    """One step of the rolling profile adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingProfileAdjustment, value: float) -> float: ...


@dataclass
class PercentRollingProfileAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingProfileAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingProfileAdjustmentBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: RollingProfileAdjustment, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class RoundingRollingProfileAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingProfileAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRollingProfileAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingProfileAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRollingProfileAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingProfileAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleRollingProfileAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollingProfileAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingProfileAdjustmentEngine:
    """Runs the rolling profile adjustment steps in order and keeps a trace of each."""

    steps: list[RollingProfileAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingProfileAdjustment) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingProfileAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_profile_adjustment_engine(flags: Registry) -> RollingProfileAdjustmentEngine:
    return RollingProfileAdjustmentEngine(
        steps=[PercentRollingProfileAdjustmentAdjuster(percent=-21.7), RollingProfileAdjustmentBytesScannedOffsetAdjuster(weight=1.2), RoundingRollingProfileAdjustmentAdjuster(step=0.25), CapRollingProfileAdjustmentAdjuster(cap=29832.0), FlaggedRollingProfileAdjustmentAdjuster(flags=flags, flag="rolling-profile-adjustment-pending", percent=-1.8), TitleRollingProfileAdjustmentAdjuster(factors={"central": 0.87, "west": 1.36, "east": 0.94})],
        trace=[],
        floor=3.1,
        ceiling=20157.9,
    )


@dataclass
class RollingProfileAdjustmentView:
    """How screens and exports show a rolling profile adjustment."""

    code: str
    title_text: str
    bytes_scanned: str
    updated_at_text: str
    timezone: str
    status_label: str


def to_rolling_profile_adjustment_view(item: RollingProfileAdjustment) -> RollingProfileAdjustmentView:
    return RollingProfileAdjustmentView(
        code=truncate(item.code, 40),
        title_text=truncate(item.title, 120),
        bytes_scanned=str(item.bytes_scanned),
        updated_at_text=str(item.updated_at),
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_profile_adjustment_views(
    items: list[RollingProfileAdjustment],
) -> list[RollingProfileAdjustmentView]:
    views: list[RollingProfileAdjustmentView] = []
    for item in items:
        views.append(to_rolling_profile_adjustment_view(item))
    return views


def sum_rolling_profile_adjustment_view(view: RollingProfileAdjustmentView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_bytes_scanned) + float(parsed_updated_at)


@dataclass
class RollingProfileAdjustmentReport:
    """Totals of rolling profile adjustments by title."""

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


def build_rolling_profile_adjustment_report(
    title: str,
    items: list[RollingProfileAdjustment],
    clock: Clock,
) -> RollingProfileAdjustmentReport:
    groups: dict[str, list[RollingProfileAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingProfileAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return RollingProfileAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_profile_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66480.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66480.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_rolling_profile_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_profile_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
