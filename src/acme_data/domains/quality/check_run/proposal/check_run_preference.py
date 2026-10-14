"""Check run preferences: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize


class CheckRunPreferenceStatus(StrEnum):
    """Where a check run preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CheckRunPreference:
    """A check run preference as the check run team keeps it."""

    code: str
    label: str
    starts_at: int
    country: str
    version: int
    null_ratio: float
    drift: float
    freshness_hours: int
    status: CheckRunPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CheckRunPreferenceStatus) -> bool:
        match self.status:
            case CheckRunPreferenceStatus.DRAFT:
                match next_:
                    case CheckRunPreferenceStatus.CLOSED:
                        return True
                return False
            case CheckRunPreferenceStatus.PENDING:
                match next_:
                    case CheckRunPreferenceStatus.ACTIVE | CheckRunPreferenceStatus.CLOSED:
                        return True
                return False
            case CheckRunPreferenceStatus.ACTIVE:
                match next_:
                    case CheckRunPreferenceStatus.SUSPENDED | CheckRunPreferenceStatus.CLOSED:
                        return True
                return False
            case CheckRunPreferenceStatus.SUSPENDED:
                match next_:
                    case CheckRunPreferenceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_volume(self) -> float:
        return round(float(self.freshness_hours) + self.null_ratio, 2)

    def copy(self) -> CheckRunPreference:
        return CheckRunPreference(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            country=self.country,
            version=self.version,
            null_ratio=self.null_ratio,
            drift=self.drift,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_check_run_preference(code: str, label: str) -> CheckRunPreference:
    """Starts a check run preference in status draft."""
    return CheckRunPreference(
        code=code,
        label=label,
        starts_at=0,
        country="",
        version=0,
        null_ratio=0.0,
        drift=0.0,
        freshness_hours=0,
        status=CheckRunPreferenceStatus.DRAFT,
    )


class CheckRunPreferenceRule(Protocol):
    """A rule a check run preference must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunPreference) -> list[str]: ...


@dataclass
class CheckRunPreferenceAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CheckRunPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is stale"]
        return []


@dataclass
class CheckRunPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: CheckRunPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CheckRunPreferenceNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: CheckRunPreference) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class CheckRunPreferenceRequiredCodeRule:
    message: str

    def check(self, item: CheckRunPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunPreferenceValidator:
    """Runs every rule of a check run preference."""

    rules: list[CheckRunPreferenceRule]

    def validate(self, item: CheckRunPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_preference_validator() -> CheckRunPreferenceValidator:
    return CheckRunPreferenceValidator(
        rules=[CheckRunPreferenceAllowedLabelRule(allowed=["seasonal", "seasonal"]), CheckRunPreferenceCodeLengthRule(max_length=3600), CheckRunPreferenceCodePrefixRule(prefix="OPS"), CheckRunPreferenceNullRatioRangeRule(min=3.9, max=3443.5), CheckRunPreferenceRequiredCodeRule(message="check run preference needs this field")],
    )


class CheckRunPreferenceStep(Protocol):
    """One step of the check run preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunPreference, value: float) -> float: ...


@dataclass
class TieredCheckRunPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CheckRunPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCheckRunPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CheckRunPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCheckRunPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CheckRunPreferenceStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: CheckRunPreference, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class CheckRunPreferenceEngine:
    """Runs the check run preference steps in order and keeps a trace of each."""

    steps: list[CheckRunPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CheckRunPreference) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[CheckRunPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_check_run_preference_engine() -> CheckRunPreferenceEngine:
    return CheckRunPreferenceEngine(
        steps=[TieredCheckRunPreferenceAdjuster(bounds=[1697.0, 9354.0, 9386.0], rates=[1.11, 1.02, 1.12]), PercentCheckRunPreferenceAdjuster(percent=10.0), MinimumCheckRunPreferenceAdjuster(minimum=45.0), CheckRunPreferenceStartsAtOffsetAdjuster(weight=0.58)],
        trace=[],
        floor=4.2,
        ceiling=56408.9,
    )


def check_run_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47156.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47156.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_check_run_preference_code(code: str) -> str:
    """Puts a check run preference code in its canonical CRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRP-"):
        return clean
    return f"CRP-{clean.replace(' ', '-')}"
