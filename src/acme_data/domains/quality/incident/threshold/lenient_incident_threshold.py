"""Lenient incident thresholds: the record, its validation rules, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize


class LenientIncidentThresholdStatus(StrEnum):
    """Where a lenient incident threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientIncidentThreshold:
    """A lenient incident threshold. Its code is unique within a tenant."""

    code: str
    label: str
    grace_days: int
    amount: float
    description: str
    expires_at: int
    sequence: int
    threshold: float
    ratio: float
    weight: float
    margin: float
    status: LenientIncidentThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientIncidentThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientIncidentThresholdStatus) -> bool:
        match self.status:
            case LenientIncidentThresholdStatus.NEW:
                return next_ == LenientIncidentThresholdStatus.DONE
            case LenientIncidentThresholdStatus.QUEUED:
                return next_ == LenientIncidentThresholdStatus.RUNNING
            case LenientIncidentThresholdStatus.RUNNING:
                match next_:
                    case LenientIncidentThresholdStatus.DONE | LenientIncidentThresholdStatus.FAILED:
                        return True
                return False
            case LenientIncidentThresholdStatus.DONE:
                match next_:
                    case LenientIncidentThresholdStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientIncidentThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient incident threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_volume(self) -> float:
        return round(self.margin * float(self.sequence), 2)

    def copy(self) -> LenientIncidentThreshold:
        return LenientIncidentThreshold(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            amount=self.amount,
            description=self.description,
            expires_at=self.expires_at,
            sequence=self.sequence,
            threshold=self.threshold,
            ratio=self.ratio,
            weight=self.weight,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_incident_threshold(code: str, label: str) -> LenientIncidentThreshold:
    """Starts a lenient incident threshold in status new."""
    return LenientIncidentThreshold(
        code=code,
        label=label,
        grace_days=0,
        amount=0.0,
        description="",
        expires_at=0,
        sequence=0,
        threshold=0.0,
        ratio=0.0,
        weight=0.0,
        margin=0.0,
        status=LenientIncidentThresholdStatus.NEW,
    )


class LenientIncidentThresholdRule(Protocol):
    """A rule a lenient incident threshold must pass. Check returns its problems, or none."""

    def check(self, item: LenientIncidentThreshold) -> list[str]: ...


@dataclass
class LenientIncidentThresholdRequiredCodeRule:
    message: str

    def check(self, item: LenientIncidentThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientIncidentThresholdAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientIncidentThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class LenientIncidentThresholdAmountRangeRule:
    min: float
    max: float

    def check(self, item: LenientIncidentThreshold) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class LenientIncidentThresholdSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LenientIncidentThreshold) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientIncidentThresholdRequiredDescriptionRule:
    message: str

    def check(self, item: LenientIncidentThreshold) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientIncidentThresholdCodeLengthRule:
    max_length: int

    def check(self, item: LenientIncidentThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientIncidentThresholdValidator:
    """Runs every rule of a lenient incident threshold."""

    rules: list[LenientIncidentThresholdRule]

    def validate(self, item: LenientIncidentThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientIncidentThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientIncidentThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_incident_threshold_validator() -> LenientIncidentThresholdValidator:
    return LenientIncidentThresholdValidator(
        rules=[LenientIncidentThresholdRequiredCodeRule(message="lenient incident threshold needs a value"), LenientIncidentThresholdAllowedCodeRule(allowed=["pending", "batched"]), LenientIncidentThresholdAmountRangeRule(min=10.0, max=3138.6), LenientIncidentThresholdSequenceRangeRule(min=16, max=86400), LenientIncidentThresholdRequiredDescriptionRule(message="lenient incident threshold needs a value"), LenientIncidentThresholdCodeLengthRule(max_length=80)],
    )


def lenient_incident_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89770.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89770.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_lenient_incident_threshold(score: float) -> str:
    """Names the band a lenient incident threshold score falls in."""
    if score < 8.1:
        return "watch"
    if score < 46.4:
        return "medium"
    if score < 49.2:
        return "ok"
    if score < 56.8:
        return "low"
    return "critical"


def normalize_lenient_incident_threshold_code(code: str) -> str:
    """Puts a lenient incident threshold code in its canonical LIT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LIT-"):
        return clean
    return f"LIT-{clean.replace(' ', '-')}"
