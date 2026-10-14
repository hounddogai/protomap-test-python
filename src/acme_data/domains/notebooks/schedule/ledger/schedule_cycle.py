"""Schedule cycles: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduleCycleStatus(StrEnum):
    """Where a schedule cycle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduleCycle:
    """The record of a schedule cycle and its current status."""

    code: str
    label: str
    active: bool
    minimum: float
    amount: float
    maximum: float
    starts_at: int
    duration_minutes: int
    expires_at: int
    bytes_scanned: int
    status: ScheduleCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleCycleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduleCycleStatus) -> bool:
        match self.status:
            case ScheduleCycleStatus.DRAFT:
                match next_:
                    case ScheduleCycleStatus.PENDING | ScheduleCycleStatus.SUSPENDED:
                        return True
                return False
            case ScheduleCycleStatus.PENDING:
                match next_:
                    case ScheduleCycleStatus.ACTIVE:
                        return True
                return False
            case ScheduleCycleStatus.ACTIVE:
                match next_:
                    case ScheduleCycleStatus.SUSPENDED:
                        return True
                return False
            case ScheduleCycleStatus.SUSPENDED:
                return next_ == ScheduleCycleStatus.CLOSED
        return False

    def move_to(self, next_: ScheduleCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'schedule cycle'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.bytes_scanned) - self.maximum, 2)

    def copy(self) -> ScheduleCycle:
        return ScheduleCycle(
            code=self.code,
            label=self.label,
            active=self.active,
            minimum=self.minimum,
            amount=self.amount,
            maximum=self.maximum,
            starts_at=self.starts_at,
            duration_minutes=self.duration_minutes,
            expires_at=self.expires_at,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_schedule_cycle(code: str, label: str) -> ScheduleCycle:
    """Starts a schedule cycle in status draft."""
    return ScheduleCycle(
        code=code,
        label=label,
        active=False,
        minimum=0.0,
        amount=0.0,
        maximum=0.0,
        starts_at=0,
        duration_minutes=0,
        expires_at=0,
        bytes_scanned=0,
        status=ScheduleCycleStatus.DRAFT,
    )


class ScheduleCycleRule(Protocol):
    """A rule a schedule cycle must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleCycle) -> list[str]: ...


@dataclass
class ScheduleCycleActiveGuardRule:
    limit: float

    def check(self, item: ScheduleCycle) -> list[str]:
        if item.active and item.minimum > self.limit:
            return [f"minimum {item.minimum} exceeds {self.limit} while active"]
        return []


@dataclass
class ScheduleCycleRequiredLabelRule:
    message: str

    def check(self, item: ScheduleCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleCycleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ScheduleCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is inconsistent"]
        return []


@dataclass
class ScheduleCycleMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ScheduleCycle) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class ScheduleCycleMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ScheduleCycle) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class ScheduleCycleValidator:
    """Runs every rule of a schedule cycle."""

    rules: list[ScheduleCycleRule]

    def validate(self, item: ScheduleCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduleCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_cycle_validator() -> ScheduleCycleValidator:
    return ScheduleCycleValidator(
        rules=[ScheduleCycleActiveGuardRule(limit=4.0), ScheduleCycleRequiredLabelRule(message="schedule cycle needs this field"), ScheduleCycleAllowedLabelRule(allowed=[]), ScheduleCycleMinimumRangeRule(min=3.7, max=4422.8), ScheduleCycleMaximumRangeRule(min=7.0, max=4421.9)],
    )


@dataclass
class ScheduleCycleView:
    """How screens and exports show a schedule cycle."""

    code: str
    label_text: str
    active: str
    minimum_text: str
    amount: str
    maximum: str
    starts_at: str
    duration_minutes: str
    expires_at: str
    bytes_scanned_text: str
    status_label: str


def to_schedule_cycle_view(item: ScheduleCycle) -> ScheduleCycleView:
    return ScheduleCycleView(
        code=item.code,
        label_text=item.label,
        active=f"{item.active}",
        minimum_text=format(item.minimum, ".2f"),
        amount=format(item.amount, ".2f"),
        maximum=format(item.maximum, ".2f"),
        starts_at=str(item.starts_at),
        duration_minutes=str(item.duration_minutes),
        expires_at=str(item.expires_at),
        bytes_scanned_text=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_schedule_cycle_views(items: list[ScheduleCycle]) -> list[ScheduleCycleView]:
    views: list[ScheduleCycleView] = []
    for item in items:
        views.append(to_schedule_cycle_view(item))
    return views


def sum_schedule_cycle_view(view: ScheduleCycleView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_amount = float(view.amount)
    parsed_maximum = float(view.maximum)
    return parsed_minimum + parsed_amount + parsed_maximum


@dataclass
class ScheduleCycleReport:
    """Totals of schedule cycles by label."""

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


def build_schedule_cycle_report(title: str, items: list[ScheduleCycle], clock: Clock) -> ScheduleCycleReport:
    groups: dict[str, list[ScheduleCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduleCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return ScheduleCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def schedule_cycle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_schedule_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schedule-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
