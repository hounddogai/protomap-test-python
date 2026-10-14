"""Adaptive access request groups: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveAccessRequestGroupStatus(StrEnum):
    """Where a adaptive access request group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveAccessRequestGroup:
    """One adaptive access request group, with what the planners need to act on it."""

    code: str
    label: str
    unit: str
    external_ref: str
    ceiling: float
    timezone: str
    status: AdaptiveAccessRequestGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveAccessRequestGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveAccessRequestGroupStatus) -> bool:
        match self.status:
            case AdaptiveAccessRequestGroupStatus.PLANNED:
                match next_:
                    case AdaptiveAccessRequestGroupStatus.COMPLETED:
                        return True
                return False
            case AdaptiveAccessRequestGroupStatus.SCHEDULED:
                match next_:
                    case AdaptiveAccessRequestGroupStatus.COMPLETED:
                        return True
                return False
            case AdaptiveAccessRequestGroupStatus.IN_PROGRESS:
                match next_:
                    case AdaptiveAccessRequestGroupStatus.COMPLETED | AdaptiveAccessRequestGroupStatus.CANCELLED:
                        return True
                return False
            case AdaptiveAccessRequestGroupStatus.COMPLETED:
                return next_ == AdaptiveAccessRequestGroupStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveAccessRequestGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive access request group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'adaptive access request group'} {self.code}"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> AdaptiveAccessRequestGroup:
        return AdaptiveAccessRequestGroup(
            code=self.code,
            label=self.label,
            unit=self.unit,
            external_ref=self.external_ref,
            ceiling=self.ceiling,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_adaptive_access_request_group(code: str, label: str) -> AdaptiveAccessRequestGroup:
    """Starts a adaptive access request group in status planned."""
    return AdaptiveAccessRequestGroup(
        code=code,
        label=label,
        unit="",
        external_ref="",
        ceiling=0.0,
        timezone="",
        status=AdaptiveAccessRequestGroupStatus.PLANNED,
    )


class AdaptiveAccessRequestGroupRule(Protocol):
    """A rule a adaptive access request group must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveAccessRequestGroup) -> list[str]: ...


@dataclass
class AdaptiveAccessRequestGroupRequiredUnitRule:
    message: str

    def check(self, item: AdaptiveAccessRequestGroup) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveAccessRequestGroupRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveAccessRequestGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveAccessRequestGroupAllowedLabelRule:
    allowed: list[str]

    def check(self, item: AdaptiveAccessRequestGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is inconsistent"]
        return []


@dataclass
class AdaptiveAccessRequestGroupCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveAccessRequestGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveAccessRequestGroupCeilingRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveAccessRequestGroup) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveAccessRequestGroupValidator:
    """Runs every rule of a adaptive access request group."""

    rules: list[AdaptiveAccessRequestGroupRule]

    def validate(self, item: AdaptiveAccessRequestGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveAccessRequestGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveAccessRequestGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_access_request_group_validator() -> AdaptiveAccessRequestGroupValidator:
    return AdaptiveAccessRequestGroupValidator(
        rules=[AdaptiveAccessRequestGroupRequiredUnitRule(message="adaptive access request group needs an entry"), AdaptiveAccessRequestGroupRequiredLabelRule(message="adaptive access request group needs this field"), AdaptiveAccessRequestGroupAllowedLabelRule(allowed=["tiered", "seasonal"]), AdaptiveAccessRequestGroupCodeLengthRule(max_length=16), AdaptiveAccessRequestGroupCeilingRangeRule(min=6.4, max=1250.4)],
    )


def probe_adaptive_access_request_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-access-request-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_adaptive_access_request_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
