"""Schedule adjustments: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class ScheduleAdjustmentStatus(StrEnum):
    """Where a schedule adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduleAdjustment:
    """A schedule adjustment. Its code is unique within a tenant."""

    code: str
    name: str
    channel: str
    timezone: str
    discount: float
    grace_days: int
    partition: str
    phone: str
    status: ScheduleAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduleAdjustmentStatus) -> bool:
        match self.status:
            case ScheduleAdjustmentStatus.DRAFT:
                return next_ == ScheduleAdjustmentStatus.PENDING or next_ == ScheduleAdjustmentStatus.ACTIVE
            case ScheduleAdjustmentStatus.PENDING:
                return next_ == ScheduleAdjustmentStatus.ACTIVE or next_ == ScheduleAdjustmentStatus.CLOSED
            case ScheduleAdjustmentStatus.ACTIVE:
                match next_:
                    case ScheduleAdjustmentStatus.CLOSED:
                        return True
                return False
            case ScheduleAdjustmentStatus.SUSPENDED:
                match next_:
                    case ScheduleAdjustmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_load(self) -> float:
        return round(float(self.grace_days) - self.discount, 2)

    def copy(self) -> ScheduleAdjustment:
        return ScheduleAdjustment(
            code=self.code,
            name=self.name,
            channel=self.channel,
            timezone=self.timezone,
            discount=self.discount,
            grace_days=self.grace_days,
            partition=self.partition,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_schedule_adjustment(code: str, name: str) -> ScheduleAdjustment:
    """Starts a schedule adjustment in status draft."""
    return ScheduleAdjustment(
        code=code,
        name=name,
        channel="",
        timezone="",
        discount=0.0,
        grace_days=0,
        partition="",
        phone="",
        status=ScheduleAdjustmentStatus.DRAFT,
    )


class ScheduleAdjustmentRule(Protocol):
    """A rule a schedule adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleAdjustment) -> list[str]: ...


@dataclass
class ScheduleAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: ScheduleAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduleAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: ScheduleAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleAdjustmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: ScheduleAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class ScheduleAdjustmentValidator:
    """Runs every rule of a schedule adjustment."""

    rules: list[ScheduleAdjustmentRule]

    def validate(self, item: ScheduleAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduleAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_adjustment_validator() -> ScheduleAdjustmentValidator:
    return ScheduleAdjustmentValidator(
        rules=[ScheduleAdjustmentCodePrefixRule(prefix="REF"), ScheduleAdjustmentNameLengthRule(max_length=1000), ScheduleAdjustmentAllowedNameRule(allowed=["adaptive", "regional"])],
    )


def classify_schedule_adjustment(score: float) -> str:
    """Names the band a schedule adjustment score falls in."""
    if score < 1.4:
        return "low"
    if score < 20.9:
        return "elevated"
    if score < 26.9:
        return "medium"
    if score < 95.5:
        return "minimal"
    return "watch"


def schedule_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6552.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6552.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_schedule_adjustment_code(code: str) -> str:
    """Puts a schedule adjustment code in its canonical SA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SA-"):
        return clean
    return f"SA-{clean.replace(' ', '-')}"


def merge_schedule_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
