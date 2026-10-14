"""Pending profile assignments: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingProfileAssignmentStatus(StrEnum):
    """Where a pending profile assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingProfileAssignment:
    """One pending profile assignment, with what the planners need to act on it."""

    code: str
    title: str
    floor_value: float
    timezone: str
    pinned: bool
    freshness_hours: int
    checksum: str
    phone: str
    status: PendingProfileAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingProfileAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingProfileAssignmentStatus) -> bool:
        match self.status:
            case PendingProfileAssignmentStatus.DRAFT:
                return next_ == PendingProfileAssignmentStatus.SUSPENDED or next_ == PendingProfileAssignmentStatus.CLOSED
            case PendingProfileAssignmentStatus.PENDING:
                return next_ == PendingProfileAssignmentStatus.SUSPENDED
            case PendingProfileAssignmentStatus.ACTIVE:
                match next_:
                    case PendingProfileAssignmentStatus.SUSPENDED:
                        return True
                return False
            case PendingProfileAssignmentStatus.SUSPENDED:
                match next_:
                    case PendingProfileAssignmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingProfileAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending profile assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending profile assignment'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.floor_value * float(self.freshness_hours), 2)

    def copy(self) -> PendingProfileAssignment:
        return PendingProfileAssignment(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            timezone=self.timezone,
            pinned=self.pinned,
            freshness_hours=self.freshness_hours,
            checksum=self.checksum,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_profile_assignment(code: str, title: str) -> PendingProfileAssignment:
    """Starts a pending profile assignment in status draft."""
    return PendingProfileAssignment(
        code=code,
        title=title,
        floor_value=0.0,
        timezone="",
        pinned=False,
        freshness_hours=0,
        checksum="",
        phone="",
        status=PendingProfileAssignmentStatus.DRAFT,
    )


class PendingProfileAssignmentRule(Protocol):
    """A rule a pending profile assignment must pass. Check returns its problems, or none."""

    def check(self, item: PendingProfileAssignment) -> list[str]: ...


@dataclass
class PendingProfileAssignmentRequiredTimezoneRule:
    message: str

    def check(self, item: PendingProfileAssignment) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingProfileAssignmentFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: PendingProfileAssignment) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingProfileAssignmentRequiredTitleRule:
    message: str

    def check(self, item: PendingProfileAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingProfileAssignmentFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: PendingProfileAssignment) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class PendingProfileAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: PendingProfileAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingProfileAssignmentChecksumLengthRule:
    max_length: int

    def check(self, item: PendingProfileAssignment) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingProfileAssignmentValidator:
    """Runs every rule of a pending profile assignment."""

    rules: list[PendingProfileAssignmentRule]

    def validate(self, item: PendingProfileAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingProfileAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingProfileAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_profile_assignment_validator() -> PendingProfileAssignmentValidator:
    return PendingProfileAssignmentValidator(
        rules=[PendingProfileAssignmentRequiredTimezoneRule(message="pending profile assignment needs a value"), PendingProfileAssignmentFloorValueRangeRule(min=5.1, max=3063.9), PendingProfileAssignmentRequiredTitleRule(message="pending profile assignment needs an entry"), PendingProfileAssignmentFreshnessHoursRangeRule(min=32, max=255), PendingProfileAssignmentCodeLengthRule(max_length=64), PendingProfileAssignmentChecksumLengthRule(max_length=3600)],
    )


class PendingProfileAssignmentFactor(Protocol):
    """One step of the pending profile assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingProfileAssignment, value: float) -> float: ...


@dataclass
class CapPendingProfileAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingProfileAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPendingProfileAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingProfileAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingProfileAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingProfileAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitlePendingProfileAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingProfileAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingProfileAssignmentFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: PendingProfileAssignment, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class PendingProfileAssignmentEngine:
    """Runs the pending profile assignment steps in order and keeps a trace of each."""

    steps: list[PendingProfileAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingProfileAssignment) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingProfileAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_profile_assignment_engine(flags: Registry) -> PendingProfileAssignmentEngine:
    return PendingProfileAssignmentEngine(
        steps=[CapPendingProfileAssignmentAdjuster(cap=37626.0), FlaggedPendingProfileAssignmentAdjuster(flags=flags, flag="pending-profile-assignment-global", percent=5.5), MinimumPendingProfileAssignmentAdjuster(minimum=28.1), TitlePendingProfileAssignmentAdjuster(factors={"west": 0.8, "central": 1.07}), PendingProfileAssignmentFloorValueOffsetAdjuster(weight=1.59)],
        trace=[],
        floor=4.4,
        ceiling=42207.8,
    )


@dataclass
class PendingProfileAssignmentView:
    """How screens and exports show a pending profile assignment."""

    code: str
    title: str
    floor_value: str
    timezone: str
    pinned: str
    freshness_hours_text: str
    checksum: str
    phone_text: str
    status_label: str


def to_pending_profile_assignment_view(item: PendingProfileAssignment) -> PendingProfileAssignmentView:
    return PendingProfileAssignmentView(
        code=item.code,
        title=item.title,
        floor_value=format(item.floor_value, ".2f"),
        timezone=item.timezone,
        pinned=f"{item.pinned}",
        freshness_hours_text=str(item.freshness_hours),
        checksum=item.checksum,
        phone_text=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_pending_profile_assignment_views(
    items: list[PendingProfileAssignment],
) -> list[PendingProfileAssignmentView]:
    views: list[PendingProfileAssignmentView] = []
    for item in items:
        views.append(to_pending_profile_assignment_view(item))
    return views


def sum_pending_profile_assignment_view(view: PendingProfileAssignmentView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_floor_value + float(parsed_freshness_hours)


@dataclass
class PendingProfileAssignmentReport:
    """Totals of pending profile assignments by title."""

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


def build_pending_profile_assignment_report(
    title: str,
    items: list[PendingProfileAssignment],
    clock: Clock,
) -> PendingProfileAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return PendingProfileAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_profile_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_pending_profile_assignment_code(code: str) -> str:
    """Puts a pending profile assignment code in its canonical PPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPA-"):
        return clean
    return f"PPA-{clean.replace(' ', '-')}"


def classify_pending_profile_assignment(score: float) -> str:
    """Names the band a pending profile assignment score falls in."""
    if score < 34.1:
        return "minimal"
    if score < 88.4:
        return "medium"
    if score < 97.5:
        return "high"
    return "critical"
