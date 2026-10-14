"""Schedule estimates: the record, its validation rules, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduleEstimateStatus(StrEnum):
    """Where a schedule estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduleEstimate:
    """A schedule estimate. Its code is unique within a tenant."""

    code: str
    name: str
    margin: float
    active: bool
    cost: float
    channel: str
    starts_at: int
    external_ref: str
    null_ratio: float
    owner_team: str
    status: ScheduleEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduleEstimateStatus) -> bool:
        match self.status:
            case ScheduleEstimateStatus.OPEN:
                match next_:
                    case ScheduleEstimateStatus.REOPENED:
                        return True
                return False
            case ScheduleEstimateStatus.IN_REVIEW:
                return next_ == ScheduleEstimateStatus.ARCHIVED
            case ScheduleEstimateStatus.RESOLVED:
                return next_ == ScheduleEstimateStatus.REOPENED or next_ == ScheduleEstimateStatus.ARCHIVED
            case ScheduleEstimateStatus.REOPENED:
                match next_:
                    case ScheduleEstimateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'schedule estimate'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.cost + self.margin, 2)

    def copy(self) -> ScheduleEstimate:
        return ScheduleEstimate(
            code=self.code,
            name=self.name,
            margin=self.margin,
            active=self.active,
            cost=self.cost,
            channel=self.channel,
            starts_at=self.starts_at,
            external_ref=self.external_ref,
            null_ratio=self.null_ratio,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_schedule_estimate(code: str, name: str) -> ScheduleEstimate:
    """Starts a schedule estimate in status open."""
    return ScheduleEstimate(
        code=code,
        name=name,
        margin=0.0,
        active=False,
        cost=0.0,
        channel="",
        starts_at=0,
        external_ref="",
        null_ratio=0.0,
        owner_team="",
        status=ScheduleEstimateStatus.OPEN,
    )


class ScheduleEstimateRule(Protocol):
    """A rule a schedule estimate must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleEstimate) -> list[str]: ...


@dataclass
class ScheduleEstimateMarginRangeRule:
    min: float
    max: float

    def check(self, item: ScheduleEstimate) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class ScheduleEstimateRequiredCodeRule:
    message: str

    def check(self, item: ScheduleEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleEstimateCodePrefixRule:
    prefix: str

    def check(self, item: ScheduleEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduleEstimateValidator:
    """Runs every rule of a schedule estimate."""

    rules: list[ScheduleEstimateRule]

    def validate(self, item: ScheduleEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_estimate_validator() -> ScheduleEstimateValidator:
    return ScheduleEstimateValidator(
        rules=[ScheduleEstimateMarginRangeRule(min=1.9, max=1209.2), ScheduleEstimateRequiredCodeRule(message="schedule estimate needs an entry"), ScheduleEstimateCodePrefixRule(prefix="OPS")],
    )


def classify_schedule_estimate(score: float) -> str:
    """Names the band a schedule estimate score falls in."""
    if score < 55.4:
        return "critical"
    if score < 92.4:
        return "low"
    return "high"


def schedule_estimate_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_schedule_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schedule-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
