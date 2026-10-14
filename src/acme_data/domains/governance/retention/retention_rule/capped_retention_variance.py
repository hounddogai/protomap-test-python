"""Capped retention variances: the record, its validation rules, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.purpose_schedule.batched_purpose_schedule import (
    normalize_batched_purpose_schedule_code,
)
from acme_data.domains.governance.purpose.purpose_schedule.seasonal_purpose_schedule import SeasonalPurposeSchedule
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CappedRetentionVarianceStatus(StrEnum):
    """Where a capped retention variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedRetentionVariance:
    """One capped retention variance, with what the planners need to act on it."""

    code: str
    label: str
    archived: bool
    sequence: int
    drift: float
    model_id: str
    starts_at: int
    currency: str
    retries: int
    status: CappedRetentionVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedRetentionVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedRetentionVarianceStatus) -> bool:
        match self.status:
            case CappedRetentionVarianceStatus.CREATED:
                match next_:
                    case CappedRetentionVarianceStatus.RETIRED:
                        return True
                return False
            case CappedRetentionVarianceStatus.VALIDATED:
                match next_:
                    case CappedRetentionVarianceStatus.PUBLISHED | CappedRetentionVarianceStatus.RETIRED:
                        return True
                return False
            case CappedRetentionVarianceStatus.PUBLISHED:
                return next_ == CappedRetentionVarianceStatus.RETIRED
        return False

    def move_to(self, next_: CappedRetentionVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped retention variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_total(self) -> float:
        return round(float(self.retries) - float(self.sequence), 2)

    def copy(self) -> CappedRetentionVariance:
        return CappedRetentionVariance(
            code=self.code,
            label=self.label,
            archived=self.archived,
            sequence=self.sequence,
            drift=self.drift,
            model_id=self.model_id,
            starts_at=self.starts_at,
            currency=self.currency,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_retention_variance(code: str, label: str) -> CappedRetentionVariance:
    """Starts a capped retention variance in status created."""
    return CappedRetentionVariance(
        code=code,
        label=label,
        archived=False,
        sequence=0,
        drift=0.0,
        model_id="",
        starts_at=0,
        currency="",
        retries=0,
        status=CappedRetentionVarianceStatus.CREATED,
    )


class CappedRetentionVarianceRule(Protocol):
    """A rule a capped retention variance must pass. Check returns its problems, or none."""

    def check(self, item: CappedRetentionVariance) -> list[str]: ...


@dataclass
class CappedRetentionVarianceDriftRangeRule:
    min: float
    max: float

    def check(self, item: CappedRetentionVariance) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedRetentionVarianceCodePrefixRule:
    prefix: str

    def check(self, item: CappedRetentionVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedRetentionVarianceRequiredCurrencyRule:
    message: str

    def check(self, item: CappedRetentionVariance) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedRetentionVarianceCurrencyLengthRule:
    max_length: int

    def check(self, item: CappedRetentionVariance) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRetentionVarianceCodeLengthRule:
    max_length: int

    def check(self, item: CappedRetentionVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRetentionVarianceValidator:
    """Runs every rule of a capped retention variance."""

    rules: list[CappedRetentionVarianceRule]

    def validate(self, item: CappedRetentionVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedRetentionVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedRetentionVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_retention_variance_validator() -> CappedRetentionVarianceValidator:
    return CappedRetentionVarianceValidator(
        rules=[CappedRetentionVarianceDriftRangeRule(min=8.4, max=1912.3), CappedRetentionVarianceCodePrefixRule(prefix="X"), CappedRetentionVarianceRequiredCurrencyRule(message="capped retention variance needs a value"), CappedRetentionVarianceCurrencyLengthRule(max_length=86400), CappedRetentionVarianceCodeLengthRule(max_length=120)],
    )


def classify_capped_retention_variance(score: float) -> str:
    """Names the band a capped retention variance score falls in."""
    if score < 9.0:
        return "ok"
    if score < 31.6:
        return "medium"
    if score < 75.8:
        return "minimal"
    return "low"


def capped_retention_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def capped_retention_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63597.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63597.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_retention_variance_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_seasonal_purpose_schedules_for_variance(items: list[SeasonalPurposeSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_capped_retention_variances_from_schedule(
    items: list[SeasonalPurposeSchedule],
) -> list[CappedRetentionVariance]:
    out: list[CappedRetentionVariance] = []
    for item in items:
        derived = new_capped_retention_variance(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_capped_retention_variance_extra(item: CappedRetentionVariance) -> str:
    return normalize_batched_purpose_schedule_code(item.code)
