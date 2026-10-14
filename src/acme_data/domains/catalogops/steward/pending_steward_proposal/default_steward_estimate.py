"""Default steward estimates: the record, its validation rules, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultStewardEstimateStatus(StrEnum):
    """Where a default steward estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultStewardEstimate:
    """The record of a default steward estimate and its current status."""

    code: str
    name: str
    column: str
    ceiling: float
    owner_team: str
    owner_id: str
    attempts: int
    contact_email: str
    expires_at: int
    maximum: float
    status: DefaultStewardEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultStewardEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultStewardEstimateStatus) -> bool:
        match self.status:
            case DefaultStewardEstimateStatus.REQUESTED:
                return next_ == DefaultStewardEstimateStatus.REVOKED
            case DefaultStewardEstimateStatus.GRANTED:
                match next_:
                    case DefaultStewardEstimateStatus.REVOKED | DefaultStewardEstimateStatus.EXPIRED:
                        return True
                return False
            case DefaultStewardEstimateStatus.REVOKED:
                return next_ == DefaultStewardEstimateStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultStewardEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default steward estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'default steward estimate'} {self.code}"

    def net_total(self) -> float:
        return round(self.maximum + self.ceiling, 2)

    def copy(self) -> DefaultStewardEstimate:
        return DefaultStewardEstimate(
            code=self.code,
            name=self.name,
            column=self.column,
            ceiling=self.ceiling,
            owner_team=self.owner_team,
            owner_id=self.owner_id,
            attempts=self.attempts,
            contact_email=self.contact_email,
            expires_at=self.expires_at,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_default_steward_estimate(code: str, name: str) -> DefaultStewardEstimate:
    """Starts a default steward estimate in status requested."""
    return DefaultStewardEstimate(
        code=code,
        name=name,
        column="",
        ceiling=0.0,
        owner_team="",
        owner_id="",
        attempts=0,
        contact_email="",
        expires_at=0,
        maximum=0.0,
        status=DefaultStewardEstimateStatus.REQUESTED,
    )


class DefaultStewardEstimateRule(Protocol):
    """A rule a default steward estimate must pass. Check returns its problems, or none."""

    def check(self, item: DefaultStewardEstimate) -> list[str]: ...


@dataclass
class DefaultStewardEstimateNameLengthRule:
    max_length: int

    def check(self, item: DefaultStewardEstimate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultStewardEstimateMaximumRangeRule:
    min: float
    max: float

    def check(self, item: DefaultStewardEstimate) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultStewardEstimateCodeLengthRule:
    max_length: int

    def check(self, item: DefaultStewardEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultStewardEstimateValidator:
    """Runs every rule of a default steward estimate."""

    rules: list[DefaultStewardEstimateRule]

    def validate(self, item: DefaultStewardEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultStewardEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultStewardEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_steward_estimate_validator() -> DefaultStewardEstimateValidator:
    return DefaultStewardEstimateValidator(
        rules=[DefaultStewardEstimateNameLengthRule(max_length=80), DefaultStewardEstimateMaximumRangeRule(min=5.1, max=4580.6), DefaultStewardEstimateCodeLengthRule(max_length=3600)],
    )


def probe_default_steward_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-steward-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_default_steward_estimate(score: float) -> str:
    """Names the band a default steward estimate score falls in."""
    if score < 21.0:
        return "low"
    if score < 25.9:
        return "watch"
    if score < 48.8:
        return "elevated"
    if score < 91.2:
        return "ok"
    return "medium"


def default_steward_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def default_steward_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
