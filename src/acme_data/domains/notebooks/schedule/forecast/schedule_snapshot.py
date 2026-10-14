"""Schedule snapshots: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduleSnapshotStatus(StrEnum):
    """Where a schedule snapshot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduleSnapshot:
    """A schedule snapshot. Its code is unique within a tenant."""

    code: str
    title: str
    sequence: int
    bytes_scanned: int
    amount: float
    limit: int
    country: str
    ratio: float
    status: ScheduleSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleSnapshotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduleSnapshotStatus) -> bool:
        match self.status:
            case ScheduleSnapshotStatus.OPEN:
                return next_ == ScheduleSnapshotStatus.RESOLVED
            case ScheduleSnapshotStatus.IN_REVIEW:
                match next_:
                    case ScheduleSnapshotStatus.ARCHIVED:
                        return True
                return False
            case ScheduleSnapshotStatus.RESOLVED:
                match next_:
                    case ScheduleSnapshotStatus.ARCHIVED:
                        return True
                return False
            case ScheduleSnapshotStatus.REOPENED:
                return next_ == ScheduleSnapshotStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduleSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_load(self) -> float:
        return round(float(self.sequence) + float(self.limit), 2)

    def copy(self) -> ScheduleSnapshot:
        return ScheduleSnapshot(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            bytes_scanned=self.bytes_scanned,
            amount=self.amount,
            limit=self.limit,
            country=self.country,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_schedule_snapshot(code: str, title: str) -> ScheduleSnapshot:
    """Starts a schedule snapshot in status open."""
    return ScheduleSnapshot(
        code=code,
        title=title,
        sequence=0,
        bytes_scanned=0,
        amount=0.0,
        limit=0,
        country="",
        ratio=0.0,
        status=ScheduleSnapshotStatus.OPEN,
    )


class ScheduleSnapshotRule(Protocol):
    """A rule a schedule snapshot must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleSnapshot) -> list[str]: ...


@dataclass
class ScheduleSnapshotAmountRangeRule:
    min: float
    max: float

    def check(self, item: ScheduleSnapshot) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class ScheduleSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleSnapshotRequiredTitleRule:
    message: str

    def check(self, item: ScheduleSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleSnapshotValidator:
    """Runs every rule of a schedule snapshot."""

    rules: list[ScheduleSnapshotRule]

    def validate(self, item: ScheduleSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduleSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_snapshot_validator() -> ScheduleSnapshotValidator:
    return ScheduleSnapshotValidator(
        rules=[ScheduleSnapshotAmountRangeRule(min=0.8, max=3147.7), ScheduleSnapshotCodeLengthRule(max_length=64), ScheduleSnapshotRequiredTitleRule(message="schedule snapshot needs a value")],
    )


def probe_schedule_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schedule-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def schedule_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def schedule_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
