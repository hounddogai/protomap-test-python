"""Default tag policy snapshots: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DefaultTagPolicySnapshotStatus(StrEnum):
    """Where a default tag policy snapshot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultTagPolicySnapshot:
    """A default tag policy snapshot. Its code is unique within a tenant."""

    code: str
    name: str
    retries: int
    locale: str
    phone: str
    maximum: float
    attempts: int
    status: DefaultTagPolicySnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultTagPolicySnapshotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultTagPolicySnapshotStatus) -> bool:
        match self.status:
            case DefaultTagPolicySnapshotStatus.DRAFT:
                match next_:
                    case DefaultTagPolicySnapshotStatus.CLOSED:
                        return True
                return False
            case DefaultTagPolicySnapshotStatus.PENDING:
                match next_:
                    case DefaultTagPolicySnapshotStatus.SUSPENDED | DefaultTagPolicySnapshotStatus.CLOSED:
                        return True
                return False
            case DefaultTagPolicySnapshotStatus.ACTIVE:
                return next_ == DefaultTagPolicySnapshotStatus.CLOSED
            case DefaultTagPolicySnapshotStatus.SUSPENDED:
                return next_ == DefaultTagPolicySnapshotStatus.CLOSED
        return False

    def move_to(self, next_: DefaultTagPolicySnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default tag policy snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_load(self) -> float:
        return round(self.maximum * float(self.retries), 2)

    def copy(self) -> DefaultTagPolicySnapshot:
        return DefaultTagPolicySnapshot(
            code=self.code,
            name=self.name,
            retries=self.retries,
            locale=self.locale,
            phone=self.phone,
            maximum=self.maximum,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_default_tag_policy_snapshot(code: str, name: str) -> DefaultTagPolicySnapshot:
    """Starts a default tag policy snapshot in status draft."""
    return DefaultTagPolicySnapshot(
        code=code,
        name=name,
        retries=0,
        locale="",
        phone="",
        maximum=0.0,
        attempts=0,
        status=DefaultTagPolicySnapshotStatus.DRAFT,
    )


class DefaultTagPolicySnapshotRule(Protocol):
    """A rule a default tag policy snapshot must pass. Check returns its problems, or none."""

    def check(self, item: DefaultTagPolicySnapshot) -> list[str]: ...


@dataclass
class DefaultTagPolicySnapshotAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: DefaultTagPolicySnapshot) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class DefaultTagPolicySnapshotNameLengthRule:
    max_length: int

    def check(self, item: DefaultTagPolicySnapshot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTagPolicySnapshotRequiredLocaleRule:
    message: str

    def check(self, item: DefaultTagPolicySnapshot) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTagPolicySnapshotCodeLengthRule:
    max_length: int

    def check(self, item: DefaultTagPolicySnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTagPolicySnapshotValidator:
    """Runs every rule of a default tag policy snapshot."""

    rules: list[DefaultTagPolicySnapshotRule]

    def validate(self, item: DefaultTagPolicySnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultTagPolicySnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultTagPolicySnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_tag_policy_snapshot_validator() -> DefaultTagPolicySnapshotValidator:
    return DefaultTagPolicySnapshotValidator(
        rules=[DefaultTagPolicySnapshotAttemptsRangeRule(min=16, max=80), DefaultTagPolicySnapshotNameLengthRule(max_length=3600), DefaultTagPolicySnapshotRequiredLocaleRule(message="default tag policy snapshot needs a value"), DefaultTagPolicySnapshotCodeLengthRule(max_length=64)],
    )


class DefaultTagPolicySnapshotStep(Protocol):
    """One step of the default tag policy snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultTagPolicySnapshot, value: float) -> float: ...


@dataclass
class LocaleDefaultTagPolicySnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: DefaultTagPolicySnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDefaultTagPolicySnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultTagPolicySnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultTagPolicySnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultTagPolicySnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDefaultTagPolicySnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultTagPolicySnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultTagPolicySnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultTagPolicySnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultTagPolicySnapshotRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: DefaultTagPolicySnapshot, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class DefaultTagPolicySnapshotEngine:
    """Runs the default tag policy snapshot steps in order and keeps a trace of each."""

    steps: list[DefaultTagPolicySnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultTagPolicySnapshot) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[DefaultTagPolicySnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_tag_policy_snapshot_engine(flags: Registry) -> DefaultTagPolicySnapshotEngine:
    return DefaultTagPolicySnapshotEngine(
        steps=[LocaleDefaultTagPolicySnapshotAdjuster(factors={"retail": 1.04, "online": 1.24}), FlaggedDefaultTagPolicySnapshotAdjuster(flags=flags, flag="default-tag-policy-snapshot-strict", percent=6.3), CapDefaultTagPolicySnapshotAdjuster(cap=43849.0), MinimumDefaultTagPolicySnapshotAdjuster(minimum=25.3), PercentDefaultTagPolicySnapshotAdjuster(percent=-24.9), DefaultTagPolicySnapshotRetriesOffsetAdjuster(weight=1.25)],
        trace=[],
        floor=3.3,
        ceiling=90043.4,
    )


def classify_default_tag_policy_snapshot(score: float) -> str:
    """Names the band a default tag policy snapshot score falls in."""
    if score < 1.2:
        return "elevated"
    if score < 4.2:
        return "watch"
    if score < 14.1:
        return "critical"
    if score < 16.0:
        return "high"
    return "medium"


def default_tag_policy_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def default_tag_policy_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
