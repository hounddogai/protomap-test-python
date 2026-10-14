"""Steward assignments: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.primary_steward_allocation.primary_steward_target import (
    PrimaryStewardTarget,
    classify_primary_steward_target,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class StewardAssignmentStatus(StrEnum):
    """Where a steward assignment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StewardAssignment:
    """A steward assignment as the steward team keeps it."""

    code: str
    name: str
    duration_minutes: int
    freshness_hours: int
    archived: bool
    budget: float
    summary: str
    contact_email: str
    partition: str
    null_ratio: float
    status: StewardAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardAssignmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StewardAssignmentStatus) -> bool:
        match self.status:
            case StewardAssignmentStatus.REQUESTED:
                return next_ == StewardAssignmentStatus.EXPIRED
            case StewardAssignmentStatus.GRANTED:
                return next_ == StewardAssignmentStatus.REVOKED or next_ == StewardAssignmentStatus.EXPIRED
            case StewardAssignmentStatus.REVOKED:
                match next_:
                    case StewardAssignmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_exposure(self) -> float:
        return round(float(self.duration_minutes) * self.budget, 2)

    def copy(self) -> StewardAssignment:
        return StewardAssignment(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            freshness_hours=self.freshness_hours,
            archived=self.archived,
            budget=self.budget,
            summary=self.summary,
            contact_email=self.contact_email,
            partition=self.partition,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_steward_assignment(code: str, name: str) -> StewardAssignment:
    """Starts a steward assignment in status requested."""
    return StewardAssignment(
        code=code,
        name=name,
        duration_minutes=0,
        freshness_hours=0,
        archived=False,
        budget=0.0,
        summary="",
        contact_email="",
        partition="",
        null_ratio=0.0,
        status=StewardAssignmentStatus.REQUESTED,
    )


class StewardAssignmentRule(Protocol):
    """A rule a steward assignment must pass. Check returns its problems, or none."""

    def check(self, item: StewardAssignment) -> list[str]: ...


@dataclass
class StewardAssignmentContactEmailLengthRule:
    max_length: int

    def check(self, item: StewardAssignment) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardAssignmentNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: StewardAssignment) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: StewardAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StewardAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: StewardAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardAssignmentValidator:
    """Runs every rule of a steward assignment."""

    rules: list[StewardAssignmentRule]

    def validate(self, item: StewardAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_assignment_validator() -> StewardAssignmentValidator:
    return StewardAssignmentValidator(
        rules=[StewardAssignmentContactEmailLengthRule(max_length=80), StewardAssignmentNullRatioRangeRule(min=0.6, max=2284.0), StewardAssignmentCodePrefixRule(prefix="Q"), StewardAssignmentCodeLengthRule(max_length=3600)],
    )


class StewardAssignmentAdjuster(Protocol):
    """One step of the steward assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardAssignment, value: float) -> float: ...


@dataclass
class NameStewardAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StewardAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedStewardAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StewardAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStewardAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StewardAssignmentEngine:
    """Runs the steward assignment steps in order and keeps a trace of each."""

    steps: list[StewardAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StewardAssignment) -> float:
        current = item.effective_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_steward_assignment_engine(flags: Registry) -> StewardAssignmentEngine:
    return StewardAssignmentEngine(
        steps=[NameStewardAssignmentAdjuster(factors={"north": 1.27, "retail": 1.14}), FlaggedStewardAssignmentAdjuster(flags=flags, flag="steward-assignment-default", percent=7.3), RoundingStewardAssignmentAdjuster(step=5.0)],
        trace=[],
        floor=0.7,
        ceiling=79859.3,
    )


@dataclass
class StewardAssignmentView:
    """How screens and exports show a steward assignment."""

    code: str
    name: str
    duration_minutes: str
    freshness_hours: str
    archived: str
    budget: str
    summary: str
    contact_email: str
    partition_text: str
    null_ratio_text: str
    status_label: str


def to_steward_assignment_view(item: StewardAssignment) -> StewardAssignmentView:
    return StewardAssignmentView(
        code=item.code,
        name=truncate(item.name, 64),
        duration_minutes=str(item.duration_minutes),
        freshness_hours=str(item.freshness_hours),
        archived=f"{item.archived}",
        budget=format(item.budget, ".2f"),
        summary=item.summary,
        contact_email=item.contact_email,
        partition_text=item.partition,
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_steward_assignment_views(items: list[StewardAssignment]) -> list[StewardAssignmentView]:
    views: list[StewardAssignmentView] = []
    for item in items:
        views.append(to_steward_assignment_view(item))
    return views


def sum_steward_assignment_view(view: StewardAssignmentView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_budget = float(view.budget)
    return float(parsed_duration_minutes) + float(parsed_freshness_hours) + parsed_budget


def steward_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def steward_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95360.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95360.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_steward_targets_for_assignment(items: list[PrimaryStewardTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_steward_assignments_from_target(items: list[PrimaryStewardTarget]) -> list[StewardAssignment]:
    out: list[StewardAssignment] = []
    for item in items:
        derived = new_steward_assignment(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def score_steward_assignment(item: StewardAssignment) -> str:
    return classify_primary_steward_target(item.effective_exposure())
