"""Regional glossary term reviews: the record, its validation rules, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.preference.certification_assignment import (
    normalize_certification_assignment_code,
)
from acme_data.domains.catalogops.certification.preference.primary_certification_policy import (
    PrimaryCertificationPolicy,
)
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalGlossaryTermReviewStatus(StrEnum):
    """Where a regional glossary term review is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalGlossaryTermReview:
    """A regional glossary term review. Its code is unique within a tenant."""

    code: str
    label: str
    drift: float
    region: str
    ends_at: int
    attempts: int
    starts_at: int
    watermark: int
    contact_email: str
    status: RegionalGlossaryTermReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalGlossaryTermReviewStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalGlossaryTermReviewStatus) -> bool:
        match self.status:
            case RegionalGlossaryTermReviewStatus.NEW:
                match next_:
                    case RegionalGlossaryTermReviewStatus.QUEUED | RegionalGlossaryTermReviewStatus.DONE:
                        return True
                return False
            case RegionalGlossaryTermReviewStatus.QUEUED:
                return next_ == RegionalGlossaryTermReviewStatus.DONE or next_ == RegionalGlossaryTermReviewStatus.FAILED
            case RegionalGlossaryTermReviewStatus.RUNNING:
                return next_ == RegionalGlossaryTermReviewStatus.DONE or next_ == RegionalGlossaryTermReviewStatus.FAILED
            case RegionalGlossaryTermReviewStatus.DONE:
                return next_ == RegionalGlossaryTermReviewStatus.FAILED
        return False

    def move_to(self, next_: RegionalGlossaryTermReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional glossary term review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_value(self) -> float:
        return round(float(self.watermark) + float(self.attempts), 2)

    def copy(self) -> RegionalGlossaryTermReview:
        return RegionalGlossaryTermReview(
            code=self.code,
            label=self.label,
            drift=self.drift,
            region=self.region,
            ends_at=self.ends_at,
            attempts=self.attempts,
            starts_at=self.starts_at,
            watermark=self.watermark,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_glossary_term_review(code: str, label: str) -> RegionalGlossaryTermReview:
    """Starts a regional glossary term review in status new."""
    return RegionalGlossaryTermReview(
        code=code,
        label=label,
        drift=0.0,
        region="",
        ends_at=0,
        attempts=0,
        starts_at=0,
        watermark=0,
        contact_email="",
        status=RegionalGlossaryTermReviewStatus.NEW,
    )


class RegionalGlossaryTermReviewRule(Protocol):
    """A rule a regional glossary term review must pass. Check returns its problems, or none."""

    def check(self, item: RegionalGlossaryTermReview) -> list[str]: ...


@dataclass
class RegionalGlossaryTermReviewRequiredCodeRule:
    message: str

    def check(self, item: RegionalGlossaryTermReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalGlossaryTermReviewAllowedRegionRule:
    allowed: list[str]

    def check(self, item: RegionalGlossaryTermReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is stale"]
        return []


@dataclass
class RegionalGlossaryTermReviewCodeLengthRule:
    max_length: int

    def check(self, item: RegionalGlossaryTermReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalGlossaryTermReviewAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RegionalGlossaryTermReview) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class RegionalGlossaryTermReviewValidator:
    """Runs every rule of a regional glossary term review."""

    rules: list[RegionalGlossaryTermReviewRule]

    def validate(self, item: RegionalGlossaryTermReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalGlossaryTermReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalGlossaryTermReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_glossary_term_review_validator() -> RegionalGlossaryTermReviewValidator:
    return RegionalGlossaryTermReviewValidator(
        rules=[RegionalGlossaryTermReviewRequiredCodeRule(message="regional glossary term review needs a value"), RegionalGlossaryTermReviewAllowedRegionRule(allowed=["adaptive", "seasonal"]), RegionalGlossaryTermReviewCodeLengthRule(max_length=64), RegionalGlossaryTermReviewAttemptsRangeRule(min=32, max=120)],
    )


def classify_regional_glossary_term_review(score: float) -> str:
    """Names the band a regional glossary term review score falls in."""
    if score < 43.9:
        return "watch"
    if score < 51.5:
        return "medium"
    if score < 74.1:
        return "low"
    return "high"


def probe_regional_glossary_term_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-glossary-term-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_certification_policies_for_review(
    items: list[PrimaryCertificationPolicy],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_regional_glossary_term_reviews_from_policy(
    items: list[PrimaryCertificationPolicy],
) -> list[RegionalGlossaryTermReview]:
    out: list[RegionalGlossaryTermReview] = []
    for item in items:
        derived = new_regional_glossary_term_review(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_regional_glossary_term_review(item: RegionalGlossaryTermReview) -> str:
    return normalize_certification_assignment_code(item.code)
