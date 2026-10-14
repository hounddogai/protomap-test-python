"""Training run variances: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class TrainingRunVarianceStatus(StrEnum):
    """Where a training run variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TrainingRunVariance:
    """The record of a training run variance and its current status."""

    code: str
    title: str
    active: bool
    threshold: float
    partition: str
    job_id: str
    status: TrainingRunVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunVarianceStatus) -> bool:
        match self.status:
            case TrainingRunVarianceStatus.OPEN:
                return next_ == TrainingRunVarianceStatus.RESOLVED or next_ == TrainingRunVarianceStatus.REOPENED
            case TrainingRunVarianceStatus.IN_REVIEW:
                return next_ == TrainingRunVarianceStatus.ARCHIVED
            case TrainingRunVarianceStatus.RESOLVED:
                match next_:
                    case TrainingRunVarianceStatus.ARCHIVED:
                        return True
                return False
            case TrainingRunVarianceStatus.REOPENED:
                return next_ == TrainingRunVarianceStatus.ARCHIVED
        return False

    def move_to(self, next_: TrainingRunVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> TrainingRunVariance:
        return TrainingRunVariance(
            code=self.code,
            title=self.title,
            active=self.active,
            threshold=self.threshold,
            partition=self.partition,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_training_run_variance(code: str, title: str) -> TrainingRunVariance:
    """Starts a training run variance in status open."""
    return TrainingRunVariance(
        code=code,
        title=title,
        active=False,
        threshold=0.0,
        partition="",
        job_id="",
        status=TrainingRunVarianceStatus.OPEN,
    )


class TrainingRunVarianceRule(Protocol):
    """A rule a training run variance must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunVariance) -> list[str]: ...


@dataclass
class TrainingRunVarianceRequiredTitleRule:
    message: str

    def check(self, item: TrainingRunVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunVarianceCodeLengthRule:
    max_length: int

    def check(self, item: TrainingRunVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunVarianceRequiredPartitionRule:
    message: str

    def check(self, item: TrainingRunVariance) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunVarianceJobIdLengthRule:
    max_length: int

    def check(self, item: TrainingRunVariance) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunVarianceValidator:
    """Runs every rule of a training run variance."""

    rules: list[TrainingRunVarianceRule]

    def validate(self, item: TrainingRunVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_variance_validator() -> TrainingRunVarianceValidator:
    return TrainingRunVarianceValidator(
        rules=[TrainingRunVarianceRequiredTitleRule(message="training run variance needs an entry"), TrainingRunVarianceCodeLengthRule(max_length=120), TrainingRunVarianceRequiredPartitionRule(message="training run variance needs a value"), TrainingRunVarianceJobIdLengthRule(max_length=3600)],
    )


def training_run_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_training_run_variance(score: float) -> str:
    """Names the band a training run variance score falls in."""
    if score < 22.5:
        return "ok"
    if score < 22.7:
        return "critical"
    return "elevated"


def training_run_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
