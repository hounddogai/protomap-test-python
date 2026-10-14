"""Chargeback preferences: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ChargebackPreferenceStatus(StrEnum):
    """Where a chargeback preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ChargebackPreference:
    """A chargeback preference as the chargeback team keeps it."""

    code: str
    title: str
    partition: str
    label: str
    amount: float
    segment: str
    margin: float
    ends_at: int
    version: int
    status: ChargebackPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ChargebackPreferenceStatus) -> bool:
        match self.status:
            case ChargebackPreferenceStatus.DRAFT:
                return next_ == ChargebackPreferenceStatus.PENDING
            case ChargebackPreferenceStatus.PENDING:
                match next_:
                    case ChargebackPreferenceStatus.ACTIVE | ChargebackPreferenceStatus.SUSPENDED:
                        return True
                return False
            case ChargebackPreferenceStatus.ACTIVE:
                match next_:
                    case ChargebackPreferenceStatus.SUSPENDED | ChargebackPreferenceStatus.CLOSED:
                        return True
                return False
            case ChargebackPreferenceStatus.SUSPENDED:
                match next_:
                    case ChargebackPreferenceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_exposure(self) -> float:
        return round(self.amount + self.margin, 2)

    def copy(self) -> ChargebackPreference:
        return ChargebackPreference(
            code=self.code,
            title=self.title,
            partition=self.partition,
            label=self.label,
            amount=self.amount,
            segment=self.segment,
            margin=self.margin,
            ends_at=self.ends_at,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_chargeback_preference(code: str, title: str) -> ChargebackPreference:
    """Starts a chargeback preference in status draft."""
    return ChargebackPreference(
        code=code,
        title=title,
        partition="",
        label="",
        amount=0.0,
        segment="",
        margin=0.0,
        ends_at=0,
        version=0,
        status=ChargebackPreferenceStatus.DRAFT,
    )


class ChargebackPreferenceRule(Protocol):
    """A rule a chargeback preference must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackPreference) -> list[str]: ...


@dataclass
class ChargebackPreferenceMarginRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackPreference) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackPreferenceRequiredCodeRule:
    message: str

    def check(self, item: ChargebackPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackPreferenceAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: ChargebackPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is too long"]
        return []


@dataclass
class ChargebackPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: ChargebackPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackPreferenceEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ChargebackPreference) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: ChargebackPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackPreferenceValidator:
    """Runs every rule of a chargeback preference."""

    rules: list[ChargebackPreferenceRule]

    def validate(self, item: ChargebackPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_preference_validator() -> ChargebackPreferenceValidator:
    return ChargebackPreferenceValidator(
        rules=[ChargebackPreferenceMarginRangeRule(min=0.1, max=3954.4), ChargebackPreferenceRequiredCodeRule(message="chargeback preference needs this field"), ChargebackPreferenceAllowedSegmentRule(allowed=[]), ChargebackPreferenceTitleLengthRule(max_length=32), ChargebackPreferenceEndsAtRangeRule(min=120, max=3600), ChargebackPreferenceCodeLengthRule(max_length=80)],
    )


class ChargebackPreferenceAdjuster(Protocol):
    """One step of the chargeback preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackPreference, value: float) -> float: ...


@dataclass
class MinimumChargebackPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentChargebackPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedChargebackPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingChargebackPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ChargebackPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChargebackPreferenceEngine:
    """Runs the chargeback preference steps in order and keeps a trace of each."""

    steps: list[ChargebackPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ChargebackPreference) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[ChargebackPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_chargeback_preference_engine(flags: Registry) -> ChargebackPreferenceEngine:
    return ChargebackPreferenceEngine(
        steps=[MinimumChargebackPreferenceAdjuster(minimum=41.3), PercentChargebackPreferenceAdjuster(percent=6.0), FlaggedChargebackPreferenceAdjuster(flags=flags, flag="chargeback-preference-default", percent=7.4), RoundingChargebackPreferenceAdjuster(step=1.0)],
        trace=[],
        floor=2.3,
        ceiling=85967.7,
    )


def merge_chargeback_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_chargeback_preference_code(code: str) -> str:
    """Puts a chargeback preference code in its canonical CP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CP-"):
        return clean
    return f"CP-{clean.replace(' ', '-')}"
