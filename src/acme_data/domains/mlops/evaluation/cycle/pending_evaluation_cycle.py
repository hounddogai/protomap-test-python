"""Pending evaluation cycles: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PendingEvaluationCycleStatus(StrEnum):
    """Where a pending evaluation cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingEvaluationCycle:
    """One pending evaluation cycle, with what the planners need to act on it."""

    code: str
    label: str
    locale: str
    capacity: int
    reviewer: str
    status: PendingEvaluationCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingEvaluationCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingEvaluationCycleStatus) -> bool:
        match self.status:
            case PendingEvaluationCycleStatus.IDLE:
                match next_:
                    case PendingEvaluationCycleStatus.DRAINING | PendingEvaluationCycleStatus.STOPPED:
                        return True
                return False
            case PendingEvaluationCycleStatus.WARMING:
                match next_:
                    case PendingEvaluationCycleStatus.STOPPED:
                        return True
                return False
            case PendingEvaluationCycleStatus.READY:
                match next_:
                    case PendingEvaluationCycleStatus.DRAINING | PendingEvaluationCycleStatus.STOPPED:
                        return True
                return False
            case PendingEvaluationCycleStatus.DRAINING:
                match next_:
                    case PendingEvaluationCycleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingEvaluationCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending evaluation cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending evaluation cycle'} {self.code}"

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> PendingEvaluationCycle:
        return PendingEvaluationCycle(
            code=self.code,
            label=self.label,
            locale=self.locale,
            capacity=self.capacity,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_pending_evaluation_cycle(code: str, label: str) -> PendingEvaluationCycle:
    """Starts a pending evaluation cycle in status idle."""
    return PendingEvaluationCycle(
        code=code,
        label=label,
        locale="",
        capacity=0,
        reviewer="",
        status=PendingEvaluationCycleStatus.IDLE,
    )


class PendingEvaluationCycleRule(Protocol):
    """A rule a pending evaluation cycle must pass. Check returns its problems, or none."""

    def check(self, item: PendingEvaluationCycle) -> list[str]: ...


@dataclass
class PendingEvaluationCycleRequiredReviewerRule:
    message: str

    def check(self, item: PendingEvaluationCycle) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingEvaluationCycleCodeLengthRule:
    max_length: int

    def check(self, item: PendingEvaluationCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingEvaluationCycleRequiredLocaleRule:
    message: str

    def check(self, item: PendingEvaluationCycle) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingEvaluationCycleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PendingEvaluationCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class PendingEvaluationCycleLabelLengthRule:
    max_length: int

    def check(self, item: PendingEvaluationCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingEvaluationCycleCodePrefixRule:
    prefix: str

    def check(self, item: PendingEvaluationCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingEvaluationCycleValidator:
    """Runs every rule of a pending evaluation cycle."""

    rules: list[PendingEvaluationCycleRule]

    def validate(self, item: PendingEvaluationCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingEvaluationCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingEvaluationCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_evaluation_cycle_validator() -> PendingEvaluationCycleValidator:
    return PendingEvaluationCycleValidator(
        rules=[PendingEvaluationCycleRequiredReviewerRule(message="pending evaluation cycle needs an entry"), PendingEvaluationCycleCodeLengthRule(max_length=120), PendingEvaluationCycleRequiredLocaleRule(message="pending evaluation cycle needs this field"), PendingEvaluationCycleAllowedCodeRule(allowed=["weighted"]), PendingEvaluationCycleLabelLengthRule(max_length=80), PendingEvaluationCycleCodePrefixRule(prefix="ACM")],
    )


@dataclass
class PendingEvaluationCycleView:
    """How screens and exports show a pending evaluation cycle."""

    code_text: str
    label: str
    locale_text: str
    capacity: str
    reviewer: str
    status_label: str


def to_pending_evaluation_cycle_view(item: PendingEvaluationCycle) -> PendingEvaluationCycleView:
    return PendingEvaluationCycleView(
        code_text=item.code,
        label=item.label,
        locale_text=truncate(item.locale, 40),
        capacity=str(item.capacity),
        reviewer=truncate(item.reviewer, 40),
        status_label=f"{item.status}".upper(),
    )


def to_pending_evaluation_cycle_views(items: list[PendingEvaluationCycle]) -> list[PendingEvaluationCycleView]:
    views: list[PendingEvaluationCycleView] = []
    for item in items:
        views.append(to_pending_evaluation_cycle_view(item))
    return views


def sum_pending_evaluation_cycle_view(view: PendingEvaluationCycleView) -> float:
    parsed_capacity = int(view.capacity)
    return float(parsed_capacity)


def pending_evaluation_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 741.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 741.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_evaluation_cycle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def pending_evaluation_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
