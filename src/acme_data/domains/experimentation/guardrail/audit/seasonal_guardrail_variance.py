"""Seasonal guardrail variances: the record, its validation rules, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.variance.legacy_guardrail_adjustment import (
    LegacyGuardrailAdjustment,
)
from acme_data.domains.experimentation.guardrail.variance.tiered_guardrail_estimate import (
    normalize_tiered_guardrail_estimate_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class SeasonalGuardrailVarianceStatus(StrEnum):
    """Where a seasonal guardrail variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalGuardrailVariance:
    """The record of a seasonal guardrail variance and its current status."""

    code: str
    name: str
    expires_at: int
    category: str
    title: str
    grace_days: int
    active: bool
    attributes: dict[str, str]
    job_id: str
    version: int
    sequence: int
    status: SeasonalGuardrailVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalGuardrailVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalGuardrailVarianceStatus) -> bool:
        match self.status:
            case SeasonalGuardrailVarianceStatus.REQUESTED:
                return next_ == SeasonalGuardrailVarianceStatus.REVOKED or next_ == SeasonalGuardrailVarianceStatus.EXPIRED
            case SeasonalGuardrailVarianceStatus.GRANTED:
                match next_:
                    case SeasonalGuardrailVarianceStatus.REVOKED | SeasonalGuardrailVarianceStatus.EXPIRED:
                        return True
                return False
            case SeasonalGuardrailVarianceStatus.REVOKED:
                return next_ == SeasonalGuardrailVarianceStatus.EXPIRED
        return False

    def move_to(self, next_: SeasonalGuardrailVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal guardrail variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(float(self.grace_days) * float(self.version), 2)

    def copy(self) -> SeasonalGuardrailVariance:
        return SeasonalGuardrailVariance(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            category=self.category,
            title=self.title,
            grace_days=self.grace_days,
            active=self.active,
            attributes=self.attributes,
            job_id=self.job_id,
            version=self.version,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_seasonal_guardrail_variance(code: str, name: str) -> SeasonalGuardrailVariance:
    """Starts a seasonal guardrail variance in status requested."""
    return SeasonalGuardrailVariance(
        code=code,
        name=name,
        expires_at=0,
        category="",
        title="",
        grace_days=0,
        active=False,
        attributes={},
        job_id="",
        version=0,
        sequence=0,
        status=SeasonalGuardrailVarianceStatus.REQUESTED,
    )


class SeasonalGuardrailVarianceRule(Protocol):
    """A rule a seasonal guardrail variance must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalGuardrailVariance) -> list[str]: ...


@dataclass
class SeasonalGuardrailVarianceActiveGuardRule:
    limit: int

    def check(self, item: SeasonalGuardrailVariance) -> list[str]:
        if item.active and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while active"]
        return []


@dataclass
class SeasonalGuardrailVarianceCategoryLengthRule:
    max_length: int

    def check(self, item: SeasonalGuardrailVariance) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalGuardrailVarianceSequenceRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalGuardrailVariance) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class SeasonalGuardrailVarianceCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalGuardrailVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalGuardrailVarianceGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalGuardrailVariance) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class SeasonalGuardrailVarianceValidator:
    """Runs every rule of a seasonal guardrail variance."""

    rules: list[SeasonalGuardrailVarianceRule]

    def validate(self, item: SeasonalGuardrailVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalGuardrailVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalGuardrailVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_guardrail_variance_validator() -> SeasonalGuardrailVarianceValidator:
    return SeasonalGuardrailVarianceValidator(
        rules=[SeasonalGuardrailVarianceActiveGuardRule(limit=80), SeasonalGuardrailVarianceCategoryLengthRule(max_length=255), SeasonalGuardrailVarianceSequenceRangeRule(min=16, max=32), SeasonalGuardrailVarianceCodePrefixRule(prefix="ACM"), SeasonalGuardrailVarianceGraceDaysRangeRule(min=16, max=255)],
    )


def seasonal_guardrail_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59500.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59500.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_seasonal_guardrail_variance(score: float) -> str:
    """Names the band a seasonal guardrail variance score falls in."""
    if score < 16.9:
        return "high"
    if score < 27.3:
        return "critical"
    return "watch"


def merge_seasonal_guardrail_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_legacy_guardrail_adjustments_for_variance(items: list[LegacyGuardrailAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_seasonal_guardrail_variances_from_adjustment(
    items: list[LegacyGuardrailAdjustment],
) -> list[SeasonalGuardrailVariance]:
    out: list[SeasonalGuardrailVariance] = []
    for item in items:
        derived = new_seasonal_guardrail_variance(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_seasonal_guardrail_variance(item: SeasonalGuardrailVariance) -> str:
    return normalize_tiered_guardrail_estimate_code(item.code)
