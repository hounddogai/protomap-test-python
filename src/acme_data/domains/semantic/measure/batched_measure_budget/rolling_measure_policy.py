"""Rolling measure policies: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class RollingMeasurePolicyStatus(StrEnum):
    """Where a rolling measure policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingMeasurePolicy:
    """A rolling measure policy. Its code is unique within a tenant."""

    code: str
    title: str
    ceiling: float
    channel: str
    batch_size: int
    floor_value: float
    job_id: str
    watermark: int
    contact_email: str
    tags: list[str]
    active: bool
    status: RollingMeasurePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMeasurePolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingMeasurePolicyStatus) -> bool:
        match self.status:
            case RollingMeasurePolicyStatus.REQUESTED:
                return next_ == RollingMeasurePolicyStatus.EXPIRED
            case RollingMeasurePolicyStatus.GRANTED:
                match next_:
                    case RollingMeasurePolicyStatus.EXPIRED:
                        return True
                return False
            case RollingMeasurePolicyStatus.REVOKED:
                return next_ == RollingMeasurePolicyStatus.EXPIRED
        return False

    def move_to(self, next_: RollingMeasurePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling measure policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(self.floor_value - self.ceiling, 2)

    def copy(self) -> RollingMeasurePolicy:
        return RollingMeasurePolicy(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            channel=self.channel,
            batch_size=self.batch_size,
            floor_value=self.floor_value,
            job_id=self.job_id,
            watermark=self.watermark,
            contact_email=self.contact_email,
            tags=self.tags,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_measure_policy(code: str, title: str) -> RollingMeasurePolicy:
    """Starts a rolling measure policy in status requested."""
    return RollingMeasurePolicy(
        code=code,
        title=title,
        ceiling=0.0,
        channel="",
        batch_size=0,
        floor_value=0.0,
        job_id="",
        watermark=0,
        contact_email="",
        tags=[],
        active=False,
        status=RollingMeasurePolicyStatus.REQUESTED,
    )


class RollingMeasurePolicyRule(Protocol):
    """A rule a rolling measure policy must pass. Check returns its problems, or none."""

    def check(self, item: RollingMeasurePolicy) -> list[str]: ...


@dataclass
class RollingMeasurePolicyRequiredJobIdRule:
    message: str

    def check(self, item: RollingMeasurePolicy) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingMeasurePolicyFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: RollingMeasurePolicy) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingMeasurePolicyJobIdLengthRule:
    max_length: int

    def check(self, item: RollingMeasurePolicy) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMeasurePolicyValidator:
    """Runs every rule of a rolling measure policy."""

    rules: list[RollingMeasurePolicyRule]

    def validate(self, item: RollingMeasurePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingMeasurePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingMeasurePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_measure_policy_validator() -> RollingMeasurePolicyValidator:
    return RollingMeasurePolicyValidator(
        rules=[RollingMeasurePolicyRequiredJobIdRule(message="rolling measure policy needs a value"), RollingMeasurePolicyFloorValueRangeRule(min=3.3, max=3266.1), RollingMeasurePolicyJobIdLengthRule(max_length=32)],
    )


def normalize_rolling_measure_policy_code(code: str) -> str:
    """Puts a rolling measure policy code in its canonical RMP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RMP-"):
        return clean
    return f"RMP-{clean.replace(' ', '-')}"


def merge_rolling_measure_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_rolling_measure_policy(score: float) -> str:
    """Names the band a rolling measure policy score falls in."""
    if score < 13.8:
        return "ok"
    if score < 19.8:
        return "minimal"
    if score < 51.3:
        return "watch"
    if score < 75.6:
        return "high"
    return "medium"


def rolling_measure_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57488.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57488.0:
            break
        spent += amount
        accepted += 1
    return accepted
