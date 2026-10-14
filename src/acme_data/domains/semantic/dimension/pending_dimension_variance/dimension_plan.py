"""Dimension plans: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class DimensionPlanStatus(StrEnum):
    """Where a dimension plan is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DimensionPlan:
    """One dimension plan, with what the planners need to act on it."""

    code: str
    title: str
    budget: float
    visible: bool
    maximum: float
    owner_team: str
    revision: int
    watermark: int
    status: DimensionPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionPlanStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DimensionPlanStatus) -> bool:
        match self.status:
            case DimensionPlanStatus.IDLE:
                match next_:
                    case DimensionPlanStatus.DRAINING:
                        return True
                return False
            case DimensionPlanStatus.WARMING:
                match next_:
                    case DimensionPlanStatus.READY | DimensionPlanStatus.STOPPED:
                        return True
                return False
            case DimensionPlanStatus.READY:
                return next_ == DimensionPlanStatus.DRAINING or next_ == DimensionPlanStatus.STOPPED
            case DimensionPlanStatus.DRAINING:
                return next_ == DimensionPlanStatus.STOPPED
        return False

    def move_to(self, next_: DimensionPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_volume(self) -> float:
        return round(self.budget + float(self.watermark), 2)

    def copy(self) -> DimensionPlan:
        return DimensionPlan(
            code=self.code,
            title=self.title,
            budget=self.budget,
            visible=self.visible,
            maximum=self.maximum,
            owner_team=self.owner_team,
            revision=self.revision,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_dimension_plan(code: str, title: str) -> DimensionPlan:
    """Starts a dimension plan in status idle."""
    return DimensionPlan(
        code=code,
        title=title,
        budget=0.0,
        visible=False,
        maximum=0.0,
        owner_team="",
        revision=0,
        watermark=0,
        status=DimensionPlanStatus.IDLE,
    )


class DimensionPlanRule(Protocol):
    """A rule a dimension plan must pass. Check returns its problems, or none."""

    def check(self, item: DimensionPlan) -> list[str]: ...


@dataclass
class DimensionPlanTitleLengthRule:
    max_length: int

    def check(self, item: DimensionPlan) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionPlanOwnerTeamLengthRule:
    max_length: int

    def check(self, item: DimensionPlan) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionPlanRequiredTitleRule:
    message: str

    def check(self, item: DimensionPlan) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionPlanValidator:
    """Runs every rule of a dimension plan."""

    rules: list[DimensionPlanRule]

    def validate(self, item: DimensionPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_plan_validator() -> DimensionPlanValidator:
    return DimensionPlanValidator(
        rules=[DimensionPlanTitleLengthRule(max_length=80), DimensionPlanOwnerTeamLengthRule(max_length=32), DimensionPlanRequiredTitleRule(message="dimension plan needs this field")],
    )


def merge_dimension_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def dimension_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67199.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67199.0:
            break
        spent += amount
        accepted += 1
    return accepted


def dimension_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
