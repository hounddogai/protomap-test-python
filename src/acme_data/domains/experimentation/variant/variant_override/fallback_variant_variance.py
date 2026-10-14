"""Fallback variant variances: the record, its validation rules, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.segment.experiment_quota import (
    ExperimentQuota,
    experiment_quota_bucket,
)
from acme_data.kit.text import normalize


class FallbackVariantVarianceStatus(StrEnum):
    """Where a fallback variant variance is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackVariantVariance:
    """A fallback variant variance. Its code is unique within a tenant."""

    code: str
    label: str
    region: str
    capacity: int
    currency: str
    updated_at: int
    revision: int
    score: float
    attempts: int
    status: FallbackVariantVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackVariantVarianceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackVariantVarianceStatus) -> bool:
        match self.status:
            case FallbackVariantVarianceStatus.NEW:
                return next_ == FallbackVariantVarianceStatus.QUEUED or next_ == FallbackVariantVarianceStatus.DONE
            case FallbackVariantVarianceStatus.QUEUED:
                return next_ == FallbackVariantVarianceStatus.RUNNING or next_ == FallbackVariantVarianceStatus.DONE
            case FallbackVariantVarianceStatus.RUNNING:
                return next_ == FallbackVariantVarianceStatus.DONE or next_ == FallbackVariantVarianceStatus.FAILED
            case FallbackVariantVarianceStatus.DONE:
                match next_:
                    case FallbackVariantVarianceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackVariantVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback variant variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'fallback variant variance'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.capacity) - float(self.updated_at), 2)

    def copy(self) -> FallbackVariantVariance:
        return FallbackVariantVariance(
            code=self.code,
            label=self.label,
            region=self.region,
            capacity=self.capacity,
            currency=self.currency,
            updated_at=self.updated_at,
            revision=self.revision,
            score=self.score,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_fallback_variant_variance(code: str, label: str) -> FallbackVariantVariance:
    """Starts a fallback variant variance in status new."""
    return FallbackVariantVariance(
        code=code,
        label=label,
        region="",
        capacity=0,
        currency="",
        updated_at=0,
        revision=0,
        score=0.0,
        attempts=0,
        status=FallbackVariantVarianceStatus.NEW,
    )


class FallbackVariantVarianceRule(Protocol):
    """A rule a fallback variant variance must pass. Check returns its problems, or none."""

    def check(self, item: FallbackVariantVariance) -> list[str]: ...


@dataclass
class FallbackVariantVarianceCodeLengthRule:
    max_length: int

    def check(self, item: FallbackVariantVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackVariantVarianceLabelLengthRule:
    max_length: int

    def check(self, item: FallbackVariantVariance) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackVariantVarianceRequiredCodeRule:
    message: str

    def check(self, item: FallbackVariantVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackVariantVarianceCapacityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackVariantVariance) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackVariantVarianceCodePrefixRule:
    prefix: str

    def check(self, item: FallbackVariantVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackVariantVarianceValidator:
    """Runs every rule of a fallback variant variance."""

    rules: list[FallbackVariantVarianceRule]

    def validate(self, item: FallbackVariantVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackVariantVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackVariantVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_variant_variance_validator() -> FallbackVariantVarianceValidator:
    return FallbackVariantVarianceValidator(
        rules=[FallbackVariantVarianceCodeLengthRule(max_length=86400), FallbackVariantVarianceLabelLengthRule(max_length=255), FallbackVariantVarianceRequiredCodeRule(message="fallback variant variance needs a value"), FallbackVariantVarianceCapacityRangeRule(min=64, max=120), FallbackVariantVarianceCodePrefixRule(prefix="ACM")],
    )


def classify_fallback_variant_variance(score: float) -> str:
    """Names the band a fallback variant variance score falls in."""
    if score < 52.1:
        return "high"
    if score < 56.9:
        return "watch"
    if score < 63.4:
        return "ok"
    return "minimal"


def fallback_variant_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def summarize_experiment_quotas_for_variance(items: list[ExperimentQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_fallback_variant_variances_from_quota(items: list[ExperimentQuota]) -> list[FallbackVariantVariance]:
    out: list[FallbackVariantVariance] = []
    for item in items:
        derived = new_fallback_variant_variance(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def classify_fallback_variant_variance_extra(item: FallbackVariantVariance) -> str:
    return experiment_quota_bucket(item.projected_exposure())
