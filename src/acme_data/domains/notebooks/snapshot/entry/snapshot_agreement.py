"""Snapshot agreements: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SnapshotAgreementStatus(StrEnum):
    """Where a snapshot agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SnapshotAgreement:
    """A snapshot agreement as the snapshot team keeps it."""

    code: str
    title: str
    capacity: int
    reviewer: str
    phone: str
    column: str
    expires_at: int
    unit: str
    status: SnapshotAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SnapshotAgreementStatus) -> bool:
        match self.status:
            case SnapshotAgreementStatus.OPEN:
                match next_:
                    case SnapshotAgreementStatus.ARCHIVED:
                        return True
                return False
            case SnapshotAgreementStatus.IN_REVIEW:
                match next_:
                    case SnapshotAgreementStatus.REOPENED | SnapshotAgreementStatus.ARCHIVED:
                        return True
                return False
            case SnapshotAgreementStatus.RESOLVED:
                match next_:
                    case SnapshotAgreementStatus.REOPENED:
                        return True
                return False
            case SnapshotAgreementStatus.REOPENED:
                match next_:
                    case SnapshotAgreementStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_load(self) -> float:
        return round(float(self.expires_at) - float(self.capacity), 2)

    def copy(self) -> SnapshotAgreement:
        return SnapshotAgreement(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            reviewer=self.reviewer,
            phone=self.phone,
            column=self.column,
            expires_at=self.expires_at,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_snapshot_agreement(code: str, title: str) -> SnapshotAgreement:
    """Starts a snapshot agreement in status open."""
    return SnapshotAgreement(
        code=code,
        title=title,
        capacity=0,
        reviewer="",
        phone="",
        column="",
        expires_at=0,
        unit="",
        status=SnapshotAgreementStatus.OPEN,
    )


class SnapshotAgreementRule(Protocol):
    """A rule a snapshot agreement must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotAgreement) -> list[str]: ...


@dataclass
class SnapshotAgreementCodePrefixRule:
    prefix: str

    def check(self, item: SnapshotAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SnapshotAgreementCapacityRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotAgreement) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class SnapshotAgreementExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotAgreement) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class SnapshotAgreementAllowedColumnRule:
    allowed: list[str]

    def check(self, item: SnapshotAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is duplicated"]
        return []


@dataclass
class SnapshotAgreementReviewerLengthRule:
    max_length: int

    def check(self, item: SnapshotAgreement) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotAgreementValidator:
    """Runs every rule of a snapshot agreement."""

    rules: list[SnapshotAgreementRule]

    def validate(self, item: SnapshotAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SnapshotAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_agreement_validator() -> SnapshotAgreementValidator:
    return SnapshotAgreementValidator(
        rules=[SnapshotAgreementCodePrefixRule(prefix="OPS"), SnapshotAgreementCapacityRangeRule(min=1000, max=86400), SnapshotAgreementExpiresAtRangeRule(min=64, max=3600), SnapshotAgreementAllowedColumnRule(allowed=["weighted", "adaptive"]), SnapshotAgreementReviewerLengthRule(max_length=16)],
    )


class SnapshotAgreementModifier(Protocol):
    """One step of the snapshot agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotAgreement, value: float) -> float: ...


@dataclass
class SnapshotAgreementExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: SnapshotAgreement, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class CapSnapshotAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SnapshotAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumSnapshotAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class UnitSnapshotAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: SnapshotAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSnapshotAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SnapshotAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSnapshotAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SnapshotAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SnapshotAgreementEngine:
    """Runs the snapshot agreement steps in order and keeps a trace of each."""

    steps: list[SnapshotAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SnapshotAgreement) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_snapshot_agreement_engine(flags: Registry) -> SnapshotAgreementEngine:
    return SnapshotAgreementEngine(
        steps=[SnapshotAgreementExpiresAtOffsetAdjuster(weight=0.17), CapSnapshotAgreementAdjuster(cap=19089.0), MinimumSnapshotAgreementAdjuster(minimum=20.8), UnitSnapshotAgreementAdjuster(factors={"retail": 0.91, "online": 0.94}), TieredSnapshotAgreementAdjuster(bounds=[713.0, 7964.0], rates=[1.06, 1.08]), FlaggedSnapshotAgreementAdjuster(flags=flags, flag="snapshot-agreement-fallback", percent=-8.0)],
        trace=[],
        floor=3.7,
        ceiling=97277.4,
    )


def snapshot_agreement_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def snapshot_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47096.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47096.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_snapshot_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("snapshot-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
