"""Exposure scores: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExposureScoreStatus(StrEnum):
    """Where a exposure score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExposureScore:
    """The record of a exposure score and its current status."""

    code: str
    label: str
    grace_days: int
    created_at: int
    category: str
    unit: str
    version: int
    ratio: float
    partition: str
    drift: float
    status: ExposureScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExposureScoreStatus) -> bool:
        match self.status:
            case ExposureScoreStatus.DRAFT:
                match next_:
                    case ExposureScoreStatus.PENDING | ExposureScoreStatus.CLOSED:
                        return True
                return False
            case ExposureScoreStatus.PENDING:
                return next_ == ExposureScoreStatus.SUSPENDED
            case ExposureScoreStatus.ACTIVE:
                match next_:
                    case ExposureScoreStatus.SUSPENDED | ExposureScoreStatus.CLOSED:
                        return True
                return False
            case ExposureScoreStatus.SUSPENDED:
                return next_ == ExposureScoreStatus.CLOSED
        return False

    def move_to(self, next_: ExposureScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_volume(self) -> float:
        return round(float(self.version) - float(self.created_at), 2)

    def copy(self) -> ExposureScore:
        return ExposureScore(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            created_at=self.created_at,
            category=self.category,
            unit=self.unit,
            version=self.version,
            ratio=self.ratio,
            partition=self.partition,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_exposure_score(code: str, label: str) -> ExposureScore:
    """Starts a exposure score in status draft."""
    return ExposureScore(
        code=code,
        label=label,
        grace_days=0,
        created_at=0,
        category="",
        unit="",
        version=0,
        ratio=0.0,
        partition="",
        drift=0.0,
        status=ExposureScoreStatus.DRAFT,
    )


class ExposureScoreRule(Protocol):
    """A rule a exposure score must pass. Check returns its problems, or none."""

    def check(self, item: ExposureScore) -> list[str]: ...


@dataclass
class ExposureScoreCodeLengthRule:
    max_length: int

    def check(self, item: ExposureScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureScoreLabelLengthRule:
    max_length: int

    def check(self, item: ExposureScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureScoreCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ExposureScore) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureScoreUnitLengthRule:
    max_length: int

    def check(self, item: ExposureScore) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureScoreRequiredUnitRule:
    message: str

    def check(self, item: ExposureScore) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureScoreValidator:
    """Runs every rule of a exposure score."""

    rules: list[ExposureScoreRule]

    def validate(self, item: ExposureScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposureScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_score_validator() -> ExposureScoreValidator:
    return ExposureScoreValidator(
        rules=[ExposureScoreCodeLengthRule(max_length=32), ExposureScoreLabelLengthRule(max_length=80), ExposureScoreCreatedAtRangeRule(min=32, max=3600), ExposureScoreUnitLengthRule(max_length=120), ExposureScoreRequiredUnitRule(message="exposure score needs this field")],
    )


@dataclass
class ExposureScoreView:
    """How screens and exports show a exposure score."""

    code: str
    label: str
    grace_days: str
    created_at_text: str
    category_text: str
    unit_text: str
    version: str
    ratio: str
    partition: str
    drift_text: str
    status_label: str


def to_exposure_score_view(item: ExposureScore) -> ExposureScoreView:
    return ExposureScoreView(
        code=truncate(item.code, 80),
        label=item.label,
        grace_days=str(item.grace_days),
        created_at_text=str(item.created_at),
        category_text=item.category,
        unit_text=item.unit,
        version=str(item.version),
        ratio=format(item.ratio, ".2f"),
        partition=item.partition,
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_score_views(items: list[ExposureScore]) -> list[ExposureScoreView]:
    views: list[ExposureScoreView] = []
    for item in items:
        views.append(to_exposure_score_view(item))
    return views


def sum_exposure_score_view(view: ExposureScoreView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_created_at = int(view.created_at_text)
    parsed_version = int(view.version)
    return float(parsed_grace_days) + float(parsed_created_at) + float(parsed_version)


def exposure_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def exposure_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_exposure_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("exposure-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def exposure_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11406.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11406.0:
            break
        spent += amount
        accepted += 1
    return accepted
