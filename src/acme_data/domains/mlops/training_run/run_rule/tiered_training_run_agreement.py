"""Tiered training run agreements: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredTrainingRunAgreementStatus(StrEnum):
    """Where a tiered training run agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredTrainingRunAgreement:
    """One tiered training run agreement, with what the planners need to act on it."""

    code: str
    title: str
    expires_at: int
    floor_value: float
    attempts: int
    job_id: str
    status: TieredTrainingRunAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredTrainingRunAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredTrainingRunAgreementStatus) -> bool:
        match self.status:
            case TieredTrainingRunAgreementStatus.OPEN:
                return next_ == TieredTrainingRunAgreementStatus.REOPENED or next_ == TieredTrainingRunAgreementStatus.ARCHIVED
            case TieredTrainingRunAgreementStatus.IN_REVIEW:
                match next_:
                    case TieredTrainingRunAgreementStatus.RESOLVED | TieredTrainingRunAgreementStatus.REOPENED:
                        return True
                return False
            case TieredTrainingRunAgreementStatus.RESOLVED:
                return next_ == TieredTrainingRunAgreementStatus.REOPENED or next_ == TieredTrainingRunAgreementStatus.ARCHIVED
            case TieredTrainingRunAgreementStatus.REOPENED:
                return next_ == TieredTrainingRunAgreementStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredTrainingRunAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered training run agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_total(self) -> float:
        return round(float(self.expires_at) * float(self.attempts), 2)

    def copy(self) -> TieredTrainingRunAgreement:
        return TieredTrainingRunAgreement(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            floor_value=self.floor_value,
            attempts=self.attempts,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_training_run_agreement(code: str, title: str) -> TieredTrainingRunAgreement:
    """Starts a tiered training run agreement in status open."""
    return TieredTrainingRunAgreement(
        code=code,
        title=title,
        expires_at=0,
        floor_value=0.0,
        attempts=0,
        job_id="",
        status=TieredTrainingRunAgreementStatus.OPEN,
    )


class TieredTrainingRunAgreementRule(Protocol):
    """A rule a tiered training run agreement must pass. Check returns its problems, or none."""

    def check(self, item: TieredTrainingRunAgreement) -> list[str]: ...


@dataclass
class TieredTrainingRunAgreementJobIdLengthRule:
    max_length: int

    def check(self, item: TieredTrainingRunAgreement) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredTrainingRunAgreementAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: TieredTrainingRunAgreement) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredTrainingRunAgreementFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: TieredTrainingRunAgreement) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredTrainingRunAgreementValidator:
    """Runs every rule of a tiered training run agreement."""

    rules: list[TieredTrainingRunAgreementRule]

    def validate(self, item: TieredTrainingRunAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredTrainingRunAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredTrainingRunAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_training_run_agreement_validator() -> TieredTrainingRunAgreementValidator:
    return TieredTrainingRunAgreementValidator(
        rules=[TieredTrainingRunAgreementJobIdLengthRule(max_length=80), TieredTrainingRunAgreementAttemptsRangeRule(min=64, max=80), TieredTrainingRunAgreementFloorValueRangeRule(min=6.0, max=2915.4)],
    )


@dataclass
class TieredTrainingRunAgreementView:
    """How screens and exports show a tiered training run agreement."""

    code: str
    title_text: str
    expires_at: str
    floor_value_text: str
    attempts: str
    job_id: str
    status_label: str


def to_tiered_training_run_agreement_view(item: TieredTrainingRunAgreement) -> TieredTrainingRunAgreementView:
    return TieredTrainingRunAgreementView(
        code=item.code,
        title_text=item.title,
        expires_at=str(item.expires_at),
        floor_value_text=format(item.floor_value, ".2f"),
        attempts=str(item.attempts),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_training_run_agreement_views(
    items: list[TieredTrainingRunAgreement],
) -> list[TieredTrainingRunAgreementView]:
    views: list[TieredTrainingRunAgreementView] = []
    for item in items:
        views.append(to_tiered_training_run_agreement_view(item))
    return views


def sum_tiered_training_run_agreement_view(view: TieredTrainingRunAgreementView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_floor_value = float(view.floor_value_text)
    parsed_attempts = int(view.attempts)
    return float(parsed_expires_at) + parsed_floor_value + float(parsed_attempts)


def normalize_tiered_training_run_agreement_code(code: str) -> str:
    """Puts a tiered training run agreement code in its canonical TTRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TTRA-"):
        return clean
    return f"TTRA-{clean.replace(' ', '-')}"


def tiered_training_run_agreement_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_tiered_training_run_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-training-run-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
