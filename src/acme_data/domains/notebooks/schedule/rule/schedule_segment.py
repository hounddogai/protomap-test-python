"""Schedule segments: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduleSegmentStatus(StrEnum):
    """Where a schedule segment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduleSegment:
    """A schedule segment as the schedule team keeps it."""

    code: str
    name: str
    expires_at: int
    unit: str
    rate: float
    row_count: int
    approved: bool
    priority: int
    contact_email: str
    cost: float
    currency: str
    status: ScheduleSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleSegmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduleSegmentStatus) -> bool:
        match self.status:
            case ScheduleSegmentStatus.DRAFT:
                match next_:
                    case ScheduleSegmentStatus.CLOSED:
                        return True
                return False
            case ScheduleSegmentStatus.PENDING:
                return next_ == ScheduleSegmentStatus.SUSPENDED or next_ == ScheduleSegmentStatus.CLOSED
            case ScheduleSegmentStatus.ACTIVE:
                match next_:
                    case ScheduleSegmentStatus.SUSPENDED | ScheduleSegmentStatus.CLOSED:
                        return True
                return False
            case ScheduleSegmentStatus.SUSPENDED:
                return next_ == ScheduleSegmentStatus.CLOSED
        return False

    def move_to(self, next_: ScheduleSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_volume(self) -> float:
        return round(self.rate - float(self.priority), 2)

    def copy(self) -> ScheduleSegment:
        return ScheduleSegment(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            unit=self.unit,
            rate=self.rate,
            row_count=self.row_count,
            approved=self.approved,
            priority=self.priority,
            contact_email=self.contact_email,
            cost=self.cost,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_schedule_segment(code: str, name: str) -> ScheduleSegment:
    """Starts a schedule segment in status draft."""
    return ScheduleSegment(
        code=code,
        name=name,
        expires_at=0,
        unit="",
        rate=0.0,
        row_count=0,
        approved=False,
        priority=0,
        contact_email="",
        cost=0.0,
        currency="",
        status=ScheduleSegmentStatus.DRAFT,
    )


class ScheduleSegmentRule(Protocol):
    """A rule a schedule segment must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleSegment) -> list[str]: ...


@dataclass
class ScheduleSegmentExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduleSegment) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class ScheduleSegmentApprovedGuardRule:
    limit: int

    def check(self, item: ScheduleSegment) -> list[str]:
        if item.approved and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while approved"]
        return []


@dataclass
class ScheduleSegmentPriorityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduleSegment) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class ScheduleSegmentCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleSegmentValidator:
    """Runs every rule of a schedule segment."""

    rules: list[ScheduleSegmentRule]

    def validate(self, item: ScheduleSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduleSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_segment_validator() -> ScheduleSegmentValidator:
    return ScheduleSegmentValidator(
        rules=[ScheduleSegmentExpiresAtRangeRule(min=32, max=3600), ScheduleSegmentApprovedGuardRule(limit=64), ScheduleSegmentPriorityRangeRule(min=80, max=255), ScheduleSegmentCodeLengthRule(max_length=32)],
    )


class ScheduleSegmentModifier(Protocol):
    """One step of the schedule segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleSegment, value: float) -> float: ...


@dataclass
class TieredScheduleSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduleSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class UnitScheduleSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ScheduleSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentScheduleSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduleSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduleSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduleSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedScheduleSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduleSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduleSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduleSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduleSegmentEngine:
    """Runs the schedule segment steps in order and keeps a trace of each."""

    steps: list[ScheduleSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduleSegment) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduleSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_schedule_segment_engine(flags: Registry) -> ScheduleSegmentEngine:
    return ScheduleSegmentEngine(
        steps=[TieredScheduleSegmentAdjuster(bounds=[3728.0, 4357.0], rates=[0.84, 0.93]), UnitScheduleSegmentAdjuster(factors={"east": 0.7, "retail": 1.14, "central": 0.91}), PercentScheduleSegmentAdjuster(percent=7.8), MinimumScheduleSegmentAdjuster(minimum=37.0), FlaggedScheduleSegmentAdjuster(flags=flags, flag="schedule-segment-lenient", percent=-5.3), CapScheduleSegmentAdjuster(cap=41796.0)],
        trace=[],
        floor=4.4,
        ceiling=9059.8,
    )


@dataclass
class ScheduleSegmentView:
    """How screens and exports show a schedule segment."""

    code: str
    name: str
    expires_at: str
    unit: str
    rate: str
    row_count: str
    approved_text: str
    priority: str
    contact_email_text: str
    cost_text: str
    currency: str
    status_label: str


def to_schedule_segment_view(item: ScheduleSegment) -> ScheduleSegmentView:
    return ScheduleSegmentView(
        code=item.code,
        name=item.name,
        expires_at=str(item.expires_at),
        unit=item.unit,
        rate=format(item.rate, ".2f"),
        row_count=str(item.row_count),
        approved_text=f"{item.approved}",
        priority=str(item.priority),
        contact_email_text=truncate(item.contact_email, 64),
        cost_text=format(item.cost, ".2f"),
        currency=truncate(item.currency, 80),
        status_label=f"{item.status}".upper(),
    )


def to_schedule_segment_views(items: list[ScheduleSegment]) -> list[ScheduleSegmentView]:
    views: list[ScheduleSegmentView] = []
    for item in items:
        views.append(to_schedule_segment_view(item))
    return views


def sum_schedule_segment_view(view: ScheduleSegmentView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_rate = float(view.rate)
    parsed_row_count = int(view.row_count)
    return float(parsed_expires_at) + parsed_rate + float(parsed_row_count)


@dataclass
class ScheduleSegmentReport:
    """Totals of schedule segments by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_schedule_segment_report(title: str, items: list[ScheduleSegment], clock: Clock) -> ScheduleSegmentReport:
    groups: dict[str, list[ScheduleSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduleSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return ScheduleSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def schedule_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def merge_schedule_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def schedule_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
