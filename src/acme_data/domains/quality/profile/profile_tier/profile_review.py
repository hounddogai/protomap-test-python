"""Profile reviews: the record, its validation rules, views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.expectation_record.seasonal_expectation_manifest import (
    SeasonalExpectationManifest,
)
from acme_data.domains.quality.expectation.expectation_record.tiered_expectation_record import (
    tiered_expectation_record_bucket,
)
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ProfileReviewStatus(StrEnum):
    """Where a profile review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ProfileReview:
    """A profile review. Its code is unique within a tenant."""

    code: str
    label: str
    starts_at: int
    threshold: float
    score: float
    margin: float
    pinned: bool
    checksum: str
    status: ProfileReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ProfileReviewStatus) -> bool:
        match self.status:
            case ProfileReviewStatus.IDLE:
                return next_ == ProfileReviewStatus.WARMING or next_ == ProfileReviewStatus.DRAINING
            case ProfileReviewStatus.WARMING:
                return next_ == ProfileReviewStatus.DRAINING or next_ == ProfileReviewStatus.STOPPED
            case ProfileReviewStatus.READY:
                match next_:
                    case ProfileReviewStatus.DRAINING | ProfileReviewStatus.STOPPED:
                        return True
                return False
            case ProfileReviewStatus.DRAINING:
                match next_:
                    case ProfileReviewStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ProfileReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'profile review'} {self.code}"

    def net_total(self) -> float:
        return round(self.threshold - float(self.starts_at), 2)

    def copy(self) -> ProfileReview:
        return ProfileReview(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            threshold=self.threshold,
            score=self.score,
            margin=self.margin,
            pinned=self.pinned,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_profile_review(code: str, label: str) -> ProfileReview:
    """Starts a profile review in status idle."""
    return ProfileReview(
        code=code,
        label=label,
        starts_at=0,
        threshold=0.0,
        score=0.0,
        margin=0.0,
        pinned=False,
        checksum="",
        status=ProfileReviewStatus.IDLE,
    )


class ProfileReviewRule(Protocol):
    """A rule a profile review must pass. Check returns its problems, or none."""

    def check(self, item: ProfileReview) -> list[str]: ...


@dataclass
class ProfileReviewPinnedGuardRule:
    limit: int

    def check(self, item: ProfileReview) -> list[str]:
        if item.pinned and item.starts_at > self.limit:
            return [f"starts at {item.starts_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ProfileReviewCodePrefixRule:
    prefix: str

    def check(self, item: ProfileReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ProfileReviewLabelLengthRule:
    max_length: int

    def check(self, item: ProfileReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileReviewStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ProfileReview) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class ProfileReviewValidator:
    """Runs every rule of a profile review."""

    rules: list[ProfileReviewRule]

    def validate(self, item: ProfileReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_review_validator() -> ProfileReviewValidator:
    return ProfileReviewValidator(
        rules=[ProfileReviewPinnedGuardRule(limit=86400), ProfileReviewCodePrefixRule(prefix="OPS"), ProfileReviewLabelLengthRule(max_length=1000), ProfileReviewStartsAtRangeRule(min=16, max=255)],
    )


@dataclass
class ProfileReviewView:
    """How screens and exports show a profile review."""

    code_text: str
    label: str
    starts_at: str
    threshold_text: str
    score: str
    margin: str
    pinned_text: str
    checksum: str
    status_label: str


def to_profile_review_view(item: ProfileReview) -> ProfileReviewView:
    return ProfileReviewView(
        code_text=truncate(item.code, 64),
        label=item.label,
        starts_at=str(item.starts_at),
        threshold_text=format(item.threshold, ".2f"),
        score=format(item.score, ".2f"),
        margin=format(item.margin, ".2f"),
        pinned_text=f"{item.pinned}",
        checksum=truncate(item.checksum, 40),
        status_label=f"{item.status}".upper(),
    )


def to_profile_review_views(items: list[ProfileReview]) -> list[ProfileReviewView]:
    views: list[ProfileReviewView] = []
    for item in items:
        views.append(to_profile_review_view(item))
    return views


def sum_profile_review_view(view: ProfileReviewView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_threshold = float(view.threshold_text)
    parsed_score = float(view.score)
    return float(parsed_starts_at) + parsed_threshold + parsed_score


def profile_review_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_profile_review(score: float) -> str:
    """Names the band a profile review score falls in."""
    if score < 29.2:
        return "medium"
    if score < 69.9:
        return "low"
    if score < 97.5:
        return "minimal"
    return "critical"


def probe_profile_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_seasonal_expectation_manifests_for_review(
    items: list[SeasonalExpectationManifest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_profile_reviews_from_manifest(items: list[SeasonalExpectationManifest]) -> list[ProfileReview]:
    out: list[ProfileReview] = []
    for item in items:
        derived = new_profile_review(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_profile_review(item: ProfileReview) -> str:
    return tiered_expectation_record_bucket(item.net_total())
