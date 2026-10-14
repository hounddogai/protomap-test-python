"""Scheduled quarantine cycles: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class ScheduledQuarantineCycleStatus(StrEnum):
    """Where a scheduled quarantine cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledQuarantineCycle:
    """The record of a scheduled quarantine cycle and its current status."""

    code: str
    label: str
    ceiling: float
    priority: int
    margin: float
    name: str
    status: ScheduledQuarantineCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQuarantineCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledQuarantineCycleStatus) -> bool:
        match self.status:
            case ScheduledQuarantineCycleStatus.PROPOSED:
                return next_ == ScheduledQuarantineCycleStatus.APPROVED or next_ == ScheduledQuarantineCycleStatus.WITHDRAWN
            case ScheduledQuarantineCycleStatus.APPROVED:
                return next_ == ScheduledQuarantineCycleStatus.REJECTED or next_ == ScheduledQuarantineCycleStatus.WITHDRAWN
            case ScheduledQuarantineCycleStatus.REJECTED:
                return next_ == ScheduledQuarantineCycleStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledQuarantineCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled quarantine cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_total(self) -> float:
        return round(self.margin - self.ceiling, 2)

    def copy(self) -> ScheduledQuarantineCycle:
        return ScheduledQuarantineCycle(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            priority=self.priority,
            margin=self.margin,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_quarantine_cycle(code: str, label: str) -> ScheduledQuarantineCycle:
    """Starts a scheduled quarantine cycle in status proposed."""
    return ScheduledQuarantineCycle(
        code=code,
        label=label,
        ceiling=0.0,
        priority=0,
        margin=0.0,
        name="",
        status=ScheduledQuarantineCycleStatus.PROPOSED,
    )


class ScheduledQuarantineCycleRule(Protocol):
    """A rule a scheduled quarantine cycle must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledQuarantineCycle) -> list[str]: ...


@dataclass
class ScheduledQuarantineCycleCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledQuarantineCycle) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledQuarantineCycleLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledQuarantineCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledQuarantineCycleCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledQuarantineCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledQuarantineCycleNameLengthRule:
    max_length: int

    def check(self, item: ScheduledQuarantineCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledQuarantineCycleValidator:
    """Runs every rule of a scheduled quarantine cycle."""

    rules: list[ScheduledQuarantineCycleRule]

    def validate(self, item: ScheduledQuarantineCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledQuarantineCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledQuarantineCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_quarantine_cycle_validator() -> ScheduledQuarantineCycleValidator:
    return ScheduledQuarantineCycleValidator(
        rules=[ScheduledQuarantineCycleCeilingRangeRule(min=7.4, max=2116.2), ScheduledQuarantineCycleLabelLengthRule(max_length=80), ScheduledQuarantineCycleCodePrefixRule(prefix="OPS"), ScheduledQuarantineCycleNameLengthRule(max_length=86400)],
    )


def scheduled_quarantine_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31194.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31194.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_scheduled_quarantine_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_scheduled_quarantine_cycle(score: float) -> str:
    """Names the band a scheduled quarantine cycle score falls in."""
    if score < 18.2:
        return "low"
    if score < 93.5:
        return "elevated"
    return "medium"


def scheduled_quarantine_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
