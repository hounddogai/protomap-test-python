"""Default steward reviews: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.template.fallback_classification_notice import (
    normalize_fallback_classification_notice_code,
)
from acme_data.domains.catalogops.classification.template.seasonal_classification_quota import (
    SeasonalClassificationQuota,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class DefaultStewardReviewStatus(StrEnum):
    """Where a default steward review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultStewardReview:
    """A default steward review as the steward team keeps it."""

    code: str
    label: str
    attempts: int
    tags: list[str]
    minimum: float
    owner_id: str
    sequence: int
    revision: int
    status: DefaultStewardReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultStewardReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultStewardReviewStatus) -> bool:
        match self.status:
            case DefaultStewardReviewStatus.IDLE:
                return next_ == DefaultStewardReviewStatus.DRAINING or next_ == DefaultStewardReviewStatus.STOPPED
            case DefaultStewardReviewStatus.WARMING:
                return next_ == DefaultStewardReviewStatus.DRAINING
            case DefaultStewardReviewStatus.READY:
                return next_ == DefaultStewardReviewStatus.DRAINING or next_ == DefaultStewardReviewStatus.STOPPED
            case DefaultStewardReviewStatus.DRAINING:
                match next_:
                    case DefaultStewardReviewStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultStewardReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default steward review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'default steward review'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_load(self) -> float:
        return round(float(self.sequence) - float(self.revision), 2)

    def copy(self) -> DefaultStewardReview:
        return DefaultStewardReview(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            tags=self.tags,
            minimum=self.minimum,
            owner_id=self.owner_id,
            sequence=self.sequence,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_steward_review(code: str, label: str) -> DefaultStewardReview:
    """Starts a default steward review in status idle."""
    return DefaultStewardReview(
        code=code,
        label=label,
        attempts=0,
        tags=[],
        minimum=0.0,
        owner_id="",
        sequence=0,
        revision=0,
        status=DefaultStewardReviewStatus.IDLE,
    )


class DefaultStewardReviewRule(Protocol):
    """A rule a default steward review must pass. Check returns its problems, or none."""

    def check(self, item: DefaultStewardReview) -> list[str]: ...


@dataclass
class DefaultStewardReviewAllowedLabelRule:
    allowed: list[str]

    def check(self, item: DefaultStewardReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is blocked"]
        return []


@dataclass
class DefaultStewardReviewRevisionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultStewardReview) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class DefaultStewardReviewAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: DefaultStewardReview) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultStewardReviewCodePrefixRule:
    prefix: str

    def check(self, item: DefaultStewardReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultStewardReviewCodeLengthRule:
    max_length: int

    def check(self, item: DefaultStewardReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultStewardReviewValidator:
    """Runs every rule of a default steward review."""

    rules: list[DefaultStewardReviewRule]

    def validate(self, item: DefaultStewardReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultStewardReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultStewardReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_steward_review_validator() -> DefaultStewardReviewValidator:
    return DefaultStewardReviewValidator(
        rules=[DefaultStewardReviewAllowedLabelRule(allowed=["batched"]), DefaultStewardReviewRevisionRangeRule(min=80, max=3600), DefaultStewardReviewAttemptsRangeRule(min=1000, max=1000), DefaultStewardReviewCodePrefixRule(prefix="Q"), DefaultStewardReviewCodeLengthRule(max_length=3600)],
    )


def classify_default_steward_review(score: float) -> str:
    """Names the band a default steward review score falls in."""
    if score < 1.6:
        return "high"
    if score < 11.4:
        return "ok"
    return "minimal"


def merge_default_steward_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_seasonal_classification_quotas_for_review(
    items: list[SeasonalClassificationQuota],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_default_steward_reviews_from_quota(
    items: list[SeasonalClassificationQuota],
) -> list[DefaultStewardReview]:
    out: list[DefaultStewardReview] = []
    for item in items:
        derived = new_default_steward_review(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_default_steward_review(item: DefaultStewardReview) -> str:
    return normalize_fallback_classification_notice_code(item.code)
