"""Scheduled measure agreements: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledMeasureAgreementStatus(StrEnum):
    """Where a scheduled measure agreement is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledMeasureAgreement:
    """A scheduled measure agreement. Its code is unique within a tenant."""

    code: str
    title: str
    threshold: float
    notes: str
    reviewer: str
    watermark: int
    floor_value: float
    retries: int
    limit: int
    status: ScheduledMeasureAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMeasureAgreementStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMeasureAgreementStatus) -> bool:
        match self.status:
            case ScheduledMeasureAgreementStatus.IDLE:
                return next_ == ScheduledMeasureAgreementStatus.DRAINING
            case ScheduledMeasureAgreementStatus.WARMING:
                return next_ == ScheduledMeasureAgreementStatus.READY or next_ == ScheduledMeasureAgreementStatus.DRAINING
            case ScheduledMeasureAgreementStatus.READY:
                return next_ == ScheduledMeasureAgreementStatus.DRAINING or next_ == ScheduledMeasureAgreementStatus.STOPPED
            case ScheduledMeasureAgreementStatus.DRAINING:
                return next_ == ScheduledMeasureAgreementStatus.STOPPED
        return False

    def move_to(self, next_: ScheduledMeasureAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled measure agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_volume(self) -> float:
        return round(self.floor_value + float(self.limit), 2)

    def copy(self) -> ScheduledMeasureAgreement:
        return ScheduledMeasureAgreement(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            notes=self.notes,
            reviewer=self.reviewer,
            watermark=self.watermark,
            floor_value=self.floor_value,
            retries=self.retries,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_measure_agreement(code: str, title: str) -> ScheduledMeasureAgreement:
    """Starts a scheduled measure agreement in status idle."""
    return ScheduledMeasureAgreement(
        code=code,
        title=title,
        threshold=0.0,
        notes="",
        reviewer="",
        watermark=0,
        floor_value=0.0,
        retries=0,
        limit=0,
        status=ScheduledMeasureAgreementStatus.IDLE,
    )


class ScheduledMeasureAgreementRule(Protocol):
    """A rule a scheduled measure agreement must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMeasureAgreement) -> list[str]: ...


@dataclass
class ScheduledMeasureAgreementCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledMeasureAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledMeasureAgreementRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledMeasureAgreement) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class ScheduledMeasureAgreementWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledMeasureAgreement) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class ScheduledMeasureAgreementNotesLengthRule:
    max_length: int

    def check(self, item: ScheduledMeasureAgreement) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMeasureAgreementRequiredReviewerRule:
    message: str

    def check(self, item: ScheduledMeasureAgreement) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMeasureAgreementReviewerLengthRule:
    max_length: int

    def check(self, item: ScheduledMeasureAgreement) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMeasureAgreementValidator:
    """Runs every rule of a scheduled measure agreement."""

    rules: list[ScheduledMeasureAgreementRule]

    def validate(self, item: ScheduledMeasureAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledMeasureAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMeasureAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_measure_agreement_validator() -> ScheduledMeasureAgreementValidator:
    return ScheduledMeasureAgreementValidator(
        rules=[ScheduledMeasureAgreementCodePrefixRule(prefix="Q"), ScheduledMeasureAgreementRetriesRangeRule(min=3600, max=86400), ScheduledMeasureAgreementWatermarkRangeRule(min=16, max=64), ScheduledMeasureAgreementNotesLengthRule(max_length=120), ScheduledMeasureAgreementRequiredReviewerRule(message="scheduled measure agreement needs a value"), ScheduledMeasureAgreementReviewerLengthRule(max_length=3600)],
    )


@dataclass
class ScheduledMeasureAgreementView:
    """How screens and exports show a scheduled measure agreement."""

    code: str
    title_text: str
    threshold: str
    notes: str
    reviewer_text: str
    watermark: str
    floor_value: str
    retries: str
    limit_text: str
    status_label: str


def to_scheduled_measure_agreement_view(item: ScheduledMeasureAgreement) -> ScheduledMeasureAgreementView:
    return ScheduledMeasureAgreementView(
        code=item.code,
        title_text=item.title,
        threshold=format(item.threshold, ".2f"),
        notes=item.notes,
        reviewer_text=item.reviewer,
        watermark=str(item.watermark),
        floor_value=format(item.floor_value, ".2f"),
        retries=str(item.retries),
        limit_text=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_measure_agreement_views(
    items: list[ScheduledMeasureAgreement],
) -> list[ScheduledMeasureAgreementView]:
    views: list[ScheduledMeasureAgreementView] = []
    for item in items:
        views.append(to_scheduled_measure_agreement_view(item))
    return views


def sum_scheduled_measure_agreement_view(view: ScheduledMeasureAgreementView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_watermark = int(view.watermark)
    parsed_floor_value = float(view.floor_value)
    return parsed_threshold + float(parsed_watermark) + parsed_floor_value


def classify_scheduled_measure_agreement(score: float) -> str:
    """Names the band a scheduled measure agreement score falls in."""
    if score < 36.1:
        return "critical"
    if score < 42.2:
        return "low"
    if score < 47.8:
        return "minimal"
    if score < 69.9:
        return "elevated"
    return "high"


def scheduled_measure_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84928.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84928.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_scheduled_measure_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-measure-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
