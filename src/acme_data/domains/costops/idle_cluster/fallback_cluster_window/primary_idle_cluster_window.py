"""Primary idle cluster windows: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PrimaryIdleClusterWindowStatus(StrEnum):
    """Where a primary idle cluster window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryIdleClusterWindow:
    """The record of a primary idle cluster window and its current status."""

    code: str
    label: str
    approved: bool
    reviewer: str
    tags: list[str]
    duration_minutes: int
    status: PrimaryIdleClusterWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryIdleClusterWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryIdleClusterWindowStatus) -> bool:
        match self.status:
            case PrimaryIdleClusterWindowStatus.PROPOSED:
                match next_:
                    case PrimaryIdleClusterWindowStatus.REJECTED:
                        return True
                return False
            case PrimaryIdleClusterWindowStatus.APPROVED:
                match next_:
                    case PrimaryIdleClusterWindowStatus.REJECTED | PrimaryIdleClusterWindowStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryIdleClusterWindowStatus.REJECTED:
                match next_:
                    case PrimaryIdleClusterWindowStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryIdleClusterWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary idle cluster window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> PrimaryIdleClusterWindow:
        return PrimaryIdleClusterWindow(
            code=self.code,
            label=self.label,
            approved=self.approved,
            reviewer=self.reviewer,
            tags=self.tags,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_idle_cluster_window(code: str, label: str) -> PrimaryIdleClusterWindow:
    """Starts a primary idle cluster window in status proposed."""
    return PrimaryIdleClusterWindow(
        code=code,
        label=label,
        approved=False,
        reviewer="",
        tags=[],
        duration_minutes=0,
        status=PrimaryIdleClusterWindowStatus.PROPOSED,
    )


class PrimaryIdleClusterWindowRule(Protocol):
    """A rule a primary idle cluster window must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryIdleClusterWindow) -> list[str]: ...


@dataclass
class PrimaryIdleClusterWindowReviewerLengthRule:
    max_length: int

    def check(self, item: PrimaryIdleClusterWindow) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryIdleClusterWindowLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryIdleClusterWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryIdleClusterWindowRequiredCodeRule:
    message: str

    def check(self, item: PrimaryIdleClusterWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryIdleClusterWindowValidator:
    """Runs every rule of a primary idle cluster window."""

    rules: list[PrimaryIdleClusterWindowRule]

    def validate(self, item: PrimaryIdleClusterWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryIdleClusterWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryIdleClusterWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_idle_cluster_window_validator() -> PrimaryIdleClusterWindowValidator:
    return PrimaryIdleClusterWindowValidator(
        rules=[PrimaryIdleClusterWindowReviewerLengthRule(max_length=64), PrimaryIdleClusterWindowLabelLengthRule(max_length=16), PrimaryIdleClusterWindowRequiredCodeRule(message="primary idle cluster window needs an entry")],
    )


def primary_idle_cluster_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76190.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76190.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_idle_cluster_window_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def primary_idle_cluster_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_primary_idle_cluster_window(score: float) -> str:
    """Names the band a primary idle cluster window score falls in."""
    if score < 59.5:
        return "watch"
    if score < 68.4:
        return "elevated"
    return "minimal"
