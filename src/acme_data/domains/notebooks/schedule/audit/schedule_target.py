"""Schedule targets: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduleTargetStatus(StrEnum):
    """Where a schedule target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduleTarget:
    """A schedule target as the schedule team keeps it."""

    code: str
    title: str
    unit: str
    archived: bool
    starts_at: int
    attempts: int
    version: int
    cost: float
    label: str
    checksum: str
    status: ScheduleTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduleTargetStatus) -> bool:
        match self.status:
            case ScheduleTargetStatus.OPEN:
                match next_:
                    case ScheduleTargetStatus.IN_REVIEW:
                        return True
                return False
            case ScheduleTargetStatus.IN_REVIEW:
                return next_ == ScheduleTargetStatus.RESOLVED or next_ == ScheduleTargetStatus.ARCHIVED
            case ScheduleTargetStatus.RESOLVED:
                match next_:
                    case ScheduleTargetStatus.ARCHIVED:
                        return True
                return False
            case ScheduleTargetStatus.REOPENED:
                match next_:
                    case ScheduleTargetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_exposure(self) -> float:
        return round(float(self.version) * self.cost, 2)

    def copy(self) -> ScheduleTarget:
        return ScheduleTarget(
            code=self.code,
            title=self.title,
            unit=self.unit,
            archived=self.archived,
            starts_at=self.starts_at,
            attempts=self.attempts,
            version=self.version,
            cost=self.cost,
            label=self.label,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_schedule_target(code: str, title: str) -> ScheduleTarget:
    """Starts a schedule target in status open."""
    return ScheduleTarget(
        code=code,
        title=title,
        unit="",
        archived=False,
        starts_at=0,
        attempts=0,
        version=0,
        cost=0.0,
        label="",
        checksum="",
        status=ScheduleTargetStatus.OPEN,
    )


class ScheduleTargetRule(Protocol):
    """A rule a schedule target must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleTarget) -> list[str]: ...


@dataclass
class ScheduleTargetRequiredCodeRule:
    message: str

    def check(self, item: ScheduleTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleTargetVersionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduleTarget) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduleTargetRequiredUnitRule:
    message: str

    def check(self, item: ScheduleTarget) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleTargetAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ScheduleTarget) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class ScheduleTargetValidator:
    """Runs every rule of a schedule target."""

    rules: list[ScheduleTargetRule]

    def validate(self, item: ScheduleTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduleTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_target_validator() -> ScheduleTargetValidator:
    return ScheduleTargetValidator(
        rules=[ScheduleTargetRequiredCodeRule(message="schedule target needs a value"), ScheduleTargetVersionRangeRule(min=32, max=3600), ScheduleTargetRequiredUnitRule(message="schedule target needs this field"), ScheduleTargetAttemptsRangeRule(min=64, max=86400)],
    )


@dataclass
class ScheduleTargetView:
    """How screens and exports show a schedule target."""

    code: str
    title: str
    unit: str
    archived: str
    starts_at: str
    attempts: str
    version: str
    cost: str
    label: str
    checksum_text: str
    status_label: str


def to_schedule_target_view(item: ScheduleTarget) -> ScheduleTargetView:
    return ScheduleTargetView(
        code=item.code,
        title=item.title,
        unit=truncate(item.unit, 64),
        archived=f"{item.archived}",
        starts_at=str(item.starts_at),
        attempts=str(item.attempts),
        version=str(item.version),
        cost=format(item.cost, ".2f"),
        label=item.label,
        checksum_text=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_schedule_target_views(items: list[ScheduleTarget]) -> list[ScheduleTargetView]:
    views: list[ScheduleTargetView] = []
    for item in items:
        views.append(to_schedule_target_view(item))
    return views


def sum_schedule_target_view(view: ScheduleTargetView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_attempts = int(view.attempts)
    parsed_version = int(view.version)
    return float(parsed_starts_at) + float(parsed_attempts) + float(parsed_version)


@dataclass
class ScheduleTargetReport:
    """Totals of schedule targets by unit."""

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


def build_schedule_target_report(title: str, items: list[ScheduleTarget], clock: Clock) -> ScheduleTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ScheduleTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def schedule_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def schedule_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80130.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80130.0:
            break
        spent += amount
        accepted += 1
    return accepted


def schedule_target_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
