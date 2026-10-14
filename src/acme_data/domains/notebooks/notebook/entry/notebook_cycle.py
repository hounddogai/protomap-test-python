"""Notebook cycles: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class NotebookCycleStatus(StrEnum):
    """Where a notebook cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class NotebookCycle:
    """One notebook cycle, with what the planners need to act on it."""

    code: str
    name: str
    freshness_hours: int
    approved: bool
    created_at: int
    duration_minutes: int
    status: NotebookCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: NotebookCycleStatus) -> bool:
        match self.status:
            case NotebookCycleStatus.IDLE:
                return next_ == NotebookCycleStatus.WARMING
            case NotebookCycleStatus.WARMING:
                return next_ == NotebookCycleStatus.DRAINING or next_ == NotebookCycleStatus.STOPPED
            case NotebookCycleStatus.READY:
                return next_ == NotebookCycleStatus.DRAINING or next_ == NotebookCycleStatus.STOPPED
            case NotebookCycleStatus.DRAINING:
                match next_:
                    case NotebookCycleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_exposure(self) -> float:
        return round(float(self.freshness_hours) + float(self.duration_minutes), 2)

    def copy(self) -> NotebookCycle:
        return NotebookCycle(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            approved=self.approved,
            created_at=self.created_at,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_notebook_cycle(code: str, name: str) -> NotebookCycle:
    """Starts a notebook cycle in status idle."""
    return NotebookCycle(
        code=code,
        name=name,
        freshness_hours=0,
        approved=False,
        created_at=0,
        duration_minutes=0,
        status=NotebookCycleStatus.IDLE,
    )


class NotebookCycleRule(Protocol):
    """A rule a notebook cycle must pass. Check returns its problems, or none."""

    def check(self, item: NotebookCycle) -> list[str]: ...


@dataclass
class NotebookCycleCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: NotebookCycle) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class NotebookCycleDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: NotebookCycle) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class NotebookCycleCodeLengthRule:
    max_length: int

    def check(self, item: NotebookCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookCycleNameLengthRule:
    max_length: int

    def check(self, item: NotebookCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookCycleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: NotebookCycle) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class NotebookCycleAllowedNameRule:
    allowed: list[str]

    def check(self, item: NotebookCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class NotebookCycleValidator:
    """Runs every rule of a notebook cycle."""

    rules: list[NotebookCycleRule]

    def validate(self, item: NotebookCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_cycle_validator() -> NotebookCycleValidator:
    return NotebookCycleValidator(
        rules=[NotebookCycleCreatedAtRangeRule(min=64, max=255), NotebookCycleDurationMinutesRangeRule(min=16, max=16), NotebookCycleCodeLengthRule(max_length=3600), NotebookCycleNameLengthRule(max_length=255), NotebookCycleFreshnessHoursRangeRule(min=64, max=120), NotebookCycleAllowedNameRule(allowed=[])],
    )


@dataclass
class NotebookCycleReport:
    """Totals of notebook cycles by name."""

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


def build_notebook_cycle_report(title: str, items: list[NotebookCycle], clock: Clock) -> NotebookCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return NotebookCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def notebook_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def notebook_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_notebook_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_notebook_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
