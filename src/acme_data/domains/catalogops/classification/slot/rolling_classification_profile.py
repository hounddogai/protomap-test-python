"""Rolling classification profiles: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RollingClassificationProfileStatus(StrEnum):
    """Where a rolling classification profile is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingClassificationProfile:
    """The record of a rolling classification profile and its current status."""

    code: str
    title: str
    phone: str
    partition: str
    contact_email: str
    attempts: int
    pinned: bool
    channel: str
    external_ref: str
    active: bool
    status: RollingClassificationProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingClassificationProfileStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingClassificationProfileStatus) -> bool:
        match self.status:
            case RollingClassificationProfileStatus.CREATED:
                match next_:
                    case RollingClassificationProfileStatus.PUBLISHED | RollingClassificationProfileStatus.RETIRED:
                        return True
                return False
            case RollingClassificationProfileStatus.VALIDATED:
                return next_ == RollingClassificationProfileStatus.PUBLISHED
            case RollingClassificationProfileStatus.PUBLISHED:
                match next_:
                    case RollingClassificationProfileStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingClassificationProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling classification profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> RollingClassificationProfile:
        return RollingClassificationProfile(
            code=self.code,
            title=self.title,
            phone=self.phone,
            partition=self.partition,
            contact_email=self.contact_email,
            attempts=self.attempts,
            pinned=self.pinned,
            channel=self.channel,
            external_ref=self.external_ref,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_classification_profile(code: str, title: str) -> RollingClassificationProfile:
    """Starts a rolling classification profile in status created."""
    return RollingClassificationProfile(
        code=code,
        title=title,
        phone="",
        partition="",
        contact_email="",
        attempts=0,
        pinned=False,
        channel="",
        external_ref="",
        active=False,
        status=RollingClassificationProfileStatus.CREATED,
    )


class RollingClassificationProfileRule(Protocol):
    """A rule a rolling classification profile must pass. Check returns its problems, or none."""

    def check(self, item: RollingClassificationProfile) -> list[str]: ...


@dataclass
class RollingClassificationProfileRequiredTitleRule:
    message: str

    def check(self, item: RollingClassificationProfile) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingClassificationProfileRequiredPartitionRule:
    message: str

    def check(self, item: RollingClassificationProfile) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingClassificationProfileTitleLengthRule:
    max_length: int

    def check(self, item: RollingClassificationProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingClassificationProfileAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollingClassificationProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class RollingClassificationProfilePartitionLengthRule:
    max_length: int

    def check(self, item: RollingClassificationProfile) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingClassificationProfileValidator:
    """Runs every rule of a rolling classification profile."""

    rules: list[RollingClassificationProfileRule]

    def validate(self, item: RollingClassificationProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingClassificationProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingClassificationProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_classification_profile_validator() -> RollingClassificationProfileValidator:
    return RollingClassificationProfileValidator(
        rules=[RollingClassificationProfileRequiredTitleRule(message="rolling classification profile needs a value"), RollingClassificationProfileRequiredPartitionRule(message="rolling classification profile needs this field"), RollingClassificationProfileTitleLengthRule(max_length=86400), RollingClassificationProfileAllowedCodeRule(allowed=["global"]), RollingClassificationProfilePartitionLengthRule(max_length=255)],
    )


class RollingClassificationProfileFactor(Protocol):
    """One step of the rolling classification profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingClassificationProfile, value: float) -> float: ...


@dataclass
class CapRollingClassificationProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingClassificationProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingClassificationProfileAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: RollingClassificationProfile, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class FlaggedRollingClassificationProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingClassificationProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollingClassificationProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingClassificationProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRollingClassificationProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingClassificationProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRollingClassificationProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingClassificationProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingClassificationProfileEngine:
    """Runs the rolling classification profile steps in order and keeps a trace of each."""

    steps: list[RollingClassificationProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingClassificationProfile) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[RollingClassificationProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_classification_profile_engine(flags: Registry) -> RollingClassificationProfileEngine:
    return RollingClassificationProfileEngine(
        steps=[CapRollingClassificationProfileAdjuster(cap=38924.0), RollingClassificationProfileAttemptsOffsetAdjuster(weight=0.09), FlaggedRollingClassificationProfileAdjuster(flags=flags, flag="rolling-classification-profile-legacy", percent=-4.8), MinimumRollingClassificationProfileAdjuster(minimum=4.8), RoundingRollingClassificationProfileAdjuster(step=5.0), PercentRollingClassificationProfileAdjuster(percent=4.3)],
        trace=[],
        floor=0.1,
        ceiling=61481.1,
    )


def normalize_rolling_classification_profile_code(code: str) -> str:
    """Puts a rolling classification profile code in its canonical RCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCP-"):
        return clean
    return f"RCP-{clean.replace(' ', '-')}"


def rolling_classification_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96493.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96493.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_classification_profile_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
