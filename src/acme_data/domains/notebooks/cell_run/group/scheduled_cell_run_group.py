"""Scheduled cell run groups: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledCellRunGroupStatus(StrEnum):
    """Where a scheduled cell run group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledCellRunGroup:
    """A scheduled cell run group. Its code is unique within a tenant."""

    code: str
    title: str
    accuracy: float
    score: float
    phone: str
    threshold: float
    batch_size: int
    status: ScheduledCellRunGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCellRunGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCellRunGroupStatus) -> bool:
        match self.status:
            case ScheduledCellRunGroupStatus.REQUESTED:
                match next_:
                    case ScheduledCellRunGroupStatus.GRANTED:
                        return True
                return False
            case ScheduledCellRunGroupStatus.GRANTED:
                match next_:
                    case ScheduledCellRunGroupStatus.REVOKED | ScheduledCellRunGroupStatus.EXPIRED:
                        return True
                return False
            case ScheduledCellRunGroupStatus.REVOKED:
                return next_ == ScheduledCellRunGroupStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledCellRunGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled cell run group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled cell run group'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.batch_size) - self.threshold, 2)

    def copy(self) -> ScheduledCellRunGroup:
        return ScheduledCellRunGroup(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            score=self.score,
            phone=self.phone,
            threshold=self.threshold,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_cell_run_group(code: str, title: str) -> ScheduledCellRunGroup:
    """Starts a scheduled cell run group in status requested."""
    return ScheduledCellRunGroup(
        code=code,
        title=title,
        accuracy=0.0,
        score=0.0,
        phone="",
        threshold=0.0,
        batch_size=0,
        status=ScheduledCellRunGroupStatus.REQUESTED,
    )


class ScheduledCellRunGroupRule(Protocol):
    """A rule a scheduled cell run group must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCellRunGroup) -> list[str]: ...


@dataclass
class ScheduledCellRunGroupThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledCellRunGroup) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledCellRunGroupTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledCellRunGroup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCellRunGroupAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledCellRunGroup) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledCellRunGroupAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: ScheduledCellRunGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is expired"]
        return []


@dataclass
class ScheduledCellRunGroupCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledCellRunGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledCellRunGroupValidator:
    """Runs every rule of a scheduled cell run group."""

    rules: list[ScheduledCellRunGroupRule]

    def validate(self, item: ScheduledCellRunGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledCellRunGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCellRunGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_cell_run_group_validator() -> ScheduledCellRunGroupValidator:
    return ScheduledCellRunGroupValidator(
        rules=[ScheduledCellRunGroupThresholdRangeRule(min=8.5, max=2348.3), ScheduledCellRunGroupTitleLengthRule(max_length=80), ScheduledCellRunGroupAccuracyRangeRule(min=1.4, max=3776.6), ScheduledCellRunGroupAllowedPhoneRule(allowed=[]), ScheduledCellRunGroupCodePrefixRule(prefix="REF")],
    )


def scheduled_cell_run_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_scheduled_cell_run_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-cell-run-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
